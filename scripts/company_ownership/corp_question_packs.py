#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""corp_question_packs.py - חבילות "שאלות פתוחות" לסוכן CORPQ: לכל תוצאת CORP עם verified=false - הדיווחים הקשורים
של אותה חברה במאיה (דוח הצעת מדף / תשקיף / מצבת הון / דוח מיידי על העסקה / תיקון), כדי להכריע את השאלה ממקור נוסף.

קלט: ar/corp-results/{capital,offerings}/<rid>.json (ענף agent-results), wp/corp/{capital/<rid>.json, offerings/<rid>/}
(work-packs), revach/data/corp_events/{t087-index,t020-pdf-index}.json, הקוד של Revach (corp_events, t077_core).
פלט: wp/corp/questions/<kind>-<rid>/related.json + r<id>.txt (טקסט הדיווח) + r<id>.pdf.txt (טקסט ה-PDF המצורף, אם יש).
N = כמה פריטים בריצה (ברירת מחדל 120); פריטים שכבר נבנו מדולגים."""
import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone

import requests

sys.path.insert(0, "revach/scripts/company_ownership")
import corp_events as CE      # noqa: E402
import t077_core as C         # noqa: E402

D = "revach/data/corp_events/"
OUT = "wp/corp/questions"
ASM = re.compile(r"(?<!\d)(?:19|20)\d\d-0[1-2]-\d{6}(?!\d)")
REL = {
    "offerings": re.compile(r"הצעת\s*מדף|תשקיף|מצבת|שינויים|הנפק|מכרז|תיקון|מתקן|הקצא|ניירות\s*ערך|אג\"?ח|זכויות|הודעה\s*משלימה"),
    "capital": re.compile(r"הצעה\s*פרטית|עסק|מיזוג|הקצא|מצבת|שינויים|שליטה|הסכם|בעלי\s*עניין|החזק|תיקון|מתקן|אסיפה|זימון"),
}
MAXC = int(os.environ.get("MAXC") or 16)


def pdf_url(rid):
    n = int(rid)
    b = (n - 1) // 1000 * 1000 + 1
    return f"https://mayafiles.tase.co.il/rpdf/{b}-{b + 999}/P{n}-00.pdf"


def nospace(s):
    return re.sub(r"\s", "", s or "")


def item_source(kind, rid, t087, t020):
    """(companyId, date, text) של הדיווח שעליו השאלה."""
    if kind == "capital":
        p = json.load(open(f"wp/corp/capital/{rid}.json", encoding="utf-8"))
        cid = (t087.get(rid) or {}).get("meta", {}).get("companyId")
        return cid, p.get("publish_date") or p.get("date"), "\n".join(p.get("text") or [])
    m = json.load(open(f"wp/corp/offerings/{rid}/meta.json", encoding="utf-8"))
    cid = m.get("companyId") or (t020.get(rid) or {}).get("meta", {}).get("companyId")
    try:
        txt = subprocess.run(["git", "-C", "wp", "show", f"HEAD:corp/offerings/{rid}/text.txt"],
                             capture_output=True, text=True, timeout=120).stdout
    except Exception:
        txt = ""
    return cid, m.get("publish_date"), txt


def company_reports(s, cid, d):
    """דיווחי החברה מ-150 יום לפני עד 45 יום אחרי, בחלונות של 15 יום (חלון רחב / limit גדול -> 400 מהפיד)."""
    day = datetime.fromisoformat(d[:10]).replace(tzinfo=timezone.utc)
    out, seen = [], set()
    a = day - timedelta(days=150)
    while a < day + timedelta(days=45):
        b = a + timedelta(days=15)
        for off in range(0, 200, 20):
            page, err = None, None
            for t in range(3):          # הפיד מחזיר לפעמים FeedBadRequest רגעי - עוד שני ניסיונות
                try:
                    page, s = C.fetch_feed_page(s, CE.iso(a), CE.iso(b), off, 20, form_id=None, company_id=int(cid))
                    err = None
                    break
                except Exception as e:
                    err = e
                    time.sleep(4 * (t + 1))
            if err is not None:
                print(f"   feed {cid} {CE.iso(a)[:10]}: {type(err).__name__}"[:120])
                break
            for x in page or []:
                m = C.report_meta(x)
                if m.get("id") not in seen:
                    seen.add(m.get("id"))
                    out.append(m)
            if not page or len(page) < 20:
                break
            time.sleep(0.4)
        a = b
        time.sleep(0.3)
    return out, s


def fetch_rec(s, h, dd, m):
    """דיווח קשור -> r<id>.txt (HTML) + r<id>.pdf.txt לתוך תיקיית החבילה. מחזיר (רשומה ל-related.json, תחילת הטקסט בלי רווחים)."""
    mid = str(m["id"])
    rec = {"id": mid, "title": (m.get("title") or "")[:200], "date": (m.get("publishDate") or "")[:10],
           "form": m.get("formId"), "maya_url": f"https://maya.tase.co.il/reports/details/{mid}",
           "files": [], "refs_matched": []}
    body = ""
    try:
        if m.get("url"):           # בלי url (דיווח PDF בלבד) - רק ה-PDF
            raw = C.fetch_report_html(s, m["url"])
            lines = CE.visible_lines(raw, limit=100000)
            open(os.path.join(dd, f"r{mid}.txt"), "w", encoding="utf-8").write("\n".join(lines))
            rec["files"].append(f"r{mid}.txt")
            body = nospace("\n".join(lines[:80]))
    except Exception:
        body = ""
    try:
        r = h.get(pdf_url(mid), timeout=60)
        if r.ok and r.content.startswith(b"%PDF"):
            pp = os.path.join(dd, f"r{mid}.pdf")
            open(pp, "wb").write(r.content)
            subprocess.run(["pdftotext", "-layout", pp, os.path.join(dd, f"r{mid}.pdf.txt")], check=False)
            os.remove(pp)
            if os.path.exists(os.path.join(dd, f"r{mid}.pdf.txt")):
                rec["files"].append(f"r{mid}.pdf.txt")
                body += nospace(open(os.path.join(dd, f"r{mid}.pdf.txt"), encoding="utf-8", errors="ignore").read()[:4000])
    except Exception:
        pass
    return rec, body


def add_related(keys, title_re, max_add=6):
    """ADD="<kind>-<rid>,..." + ADDRE=<regex על הכותרת> - דיווחים קשורים נוספים (שלא נכנסו בגלל MAXC) לתוך חבילה קיימת,
    מדיווחי החברה בחלון הרגיל (150 יום לפני עד 45 אחרי), הקרובים בתאריך קודם. מדפיס את כל הכותרות בחלון, לבדיקה."""
    rx = re.compile(title_re)
    s = C.new_session()
    h = requests.Session()
    h.headers["User-Agent"] = "Mozilla/5.0 (compatible; revach-packs)"
    for spec in [k.strip() for k in keys.split(",") if k.strip()]:
        key, _, ids = spec.partition(":")      # "<kind>-<rid>:<id>+<id>" = מספרי דיווח מפורשים (PDF), בלי חיפוש בפיד
        dd = os.path.join(OUT, key)
        rp = os.path.join(dd, "related.json")
        if not os.path.exists(rp):
            print(f"QADD {key}: אין חבילה")
            continue
        meta = json.load(open(rp, encoding="utf-8"))
        have = {str(x["id"]) for x in meta["related"]} | {str(meta["report_id"])}
        if ids:
            for mid in [i for i in ids.split("+") if i and i not in have]:
                rec, _ = fetch_rec(s, h, dd, {"id": mid, "title": "(נוסף ידנית - המפקח)"})
                rec["added"] = "supervisor"
                if rec["files"]:
                    meta["related"].append(rec)
                print(f"QADD {key}: + {mid} ({len(rec['files'])} קבצים)")
            json.dump(meta, open(rp, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
            continue
        metas, s = company_reports(s, meta["companyId"], meta["date"])
        day = datetime.fromisoformat(meta["date"][:10])

        def dist(m):
            try:
                return abs((datetime.fromisoformat((m.get("publishDate") or "")[:10]) - day).days)
            except Exception:
                return 9999
        metas.sort(key=dist)
        for m in metas:
            print(f"QADDLIST {key}: {m.get('id')} {(m.get('publishDate') or '')[:10]} {'+' if str(m.get('id')) in have else ' '} {(m.get('title') or '')[:110]}")
        add = [m for m in metas if str(m.get("id")) not in have and rx.search(m.get("title") or "")][:max_add]
        for m in add:
            rec, _ = fetch_rec(s, h, dd, m)
            rec["added"] = "supervisor"
            if not rec["files"]:
                print(f"QADD {key}: {rec['id']} - אין טקסט (לא HTML ולא PDF)")
                continue
            meta["related"].append(rec)
            print(f"QADD {key}: + {rec['id']} {rec['date']} {rec['title'][:90]} ({len(rec['files'])} קבצים)")
            time.sleep(0.4)
        json.dump(meta, open(rp, "w", encoding="utf-8"), ensure_ascii=False, indent=1)


def add_images(spec):
    """IMG="<kind>-<rid>:<relid>[+<relid>],..." - תמונות עמודים (עד 8) של דיווח קשור שהטקסט שלו חסר / משובש, לתוך חבילה קיימת."""
    h = requests.Session()
    h.headers["User-Agent"] = "Mozilla/5.0 (compatible; revach-packs)"
    for part in [x for x in spec.split(",") if x.strip()]:
        key, rels = part.strip().split(":")
        dd = os.path.join(OUT, key)
        rp = os.path.join(dd, "related.json")
        if not os.path.exists(rp):
            print(f"QIMG {key}: אין חבילה")
            continue
        meta = json.load(open(rp, encoding="utf-8"))
        for rel in rels.split("+"):
            r = h.get(pdf_url(rel), timeout=60)
            if not (r.ok and r.content.startswith(b"%PDF")):
                print(f"QIMG {key}: {rel} - אין PDF")
                continue
            pp = os.path.join(dd, f"r{rel}.pdf")
            open(pp, "wb").write(r.content)
            subprocess.run(["pdftoppm", "-r", "110", "-png", "-f", "1", "-l", "8", pp, os.path.join(dd, f"r{rel}_p")], check=False)
            os.remove(pp)
            imgs = sorted(f for f in os.listdir(dd) if f.startswith(f"r{rel}_p") and f.endswith(".png"))
            rec = next((x for x in meta["related"] if str(x["id"]) == rel), None)
            if rec is None:
                rec = {"id": rel, "title": "(נוסף ידנית)", "maya_url": f"https://maya.tase.co.il/reports/details/{rel}", "files": [], "refs_matched": []}
                meta["related"].append(rec)
            rec["files"] = list(dict.fromkeys(rec["files"] + imgs))
            print(f"QIMG {key}: {rel} - {len(imgs)} עמודים")
        json.dump(meta, open(rp, "w", encoding="utf-8"), ensure_ascii=False, indent=1)


def main():
    if os.environ.get("IMG"):
        return add_images(os.environ["IMG"])
    if os.environ.get("ADD"):
        return add_related(os.environ["ADD"], os.environ.get("ADDRE") or REL["offerings"].pattern)
    t087 = json.load(open(D + "t087-index.json", encoding="utf-8"))
    t087 = t087.get("reports", t087)
    t020 = json.load(open(D + "t020-pdf-index.json", encoding="utf-8")).get("reports", {})
    done = set()
    for x in os.listdir(OUT) if os.path.isdir(OUT) else []:
        try:
            if json.load(open(os.path.join(OUT, x, "related.json"), encoding="utf-8")).get("related"):
                done.add(x)
        except Exception:
            pass
    items = []
    for kind in ("capital", "offerings"):
        base = f"ar/corp-results/{kind}"
        for f in sorted(os.listdir(base)) if os.path.isdir(base) else []:
            r = json.load(open(os.path.join(base, f), encoding="utf-8"))
            rid = str(r.get("report_id") or f[:-5])
            if r.get("verified") is False and f"{kind}-{rid}" not in done:
                items.append((kind, rid, r))
    items = items[:int(os.environ.get("N") or 120)]
    print(f"QPACKS: {len(items)} items")
    s = C.new_session()
    h = requests.Session()
    h.headers["User-Agent"] = "Mozilla/5.0 (compatible; revach-packs)"
    built = 0
    for kind, rid, res in items:
        try:
            cid, d, text = item_source(kind, rid, t087, t020)
        except Exception as e:
            print(f"QPACK {kind}-{rid}: נכשל מקור {type(e).__name__}"[:160])
            continue
        if not cid or not d:
            print(f"QPACK {kind}-{rid}: נכשל - אין companyId / תאריך")
            continue
        refs = sorted(set(ASM.findall(nospace(text))))
        metas, s = company_reports(s, cid, d)
        day = datetime.fromisoformat(d[:10])
        cands = [m for m in metas if str(m.get("id")) != rid and m.get("url")]

        def dist(m):
            try:
                return abs((datetime.fromisoformat((m.get("publishDate") or "")[:10]) - day).days)
            except Exception:
                return 9999
        rel = [m for m in cands if REL[kind].search(m.get("title") or "")]
        rel.sort(key=dist)
        pick = rel[:MAXC]
        # דיווחים שהטקסט מפנה אליהם (לפי אסמכתא) - ממשיכים לחפש גם מעבר ל-MAXC עד שנמצאו כולם
        rest = [m for m in sorted(cands, key=dist) if m not in pick]
        dd = os.path.join(OUT, f"{kind}-{rid}")
        os.makedirs(dd, exist_ok=True)
        found, out = set(), []

        def grab(m):
            rec, body = fetch_rec(s, h, dd, m)
            # אסמכתא של הדיווח עצמו מופיעה בראשו (80 השורות הראשונות / תחילת ה-PDF); התאמה = הדיווח שאליו הטקסט מפנה
            rec["refs_matched"] = [a for a in refs if a in body]
            found.update(rec["refs_matched"])
            out.append(rec)
            time.sleep(0.4)

        for m in pick:
            grab(m)
        extra = 0
        while refs and set(refs) - found and rest and extra < 6:
            grab(rest.pop(0))
            extra += 1
        meta = {"kind": kind, "report_id": rid, "companyId": cid, "date": d[:10],
                "maya_url": f"https://maya.tase.co.il/reports/details/{rid}",
                "questions": res.get("questions") or [], "refs_in_text": refs,
                "refs_not_found": sorted(set(refs) - found), "related": out}
        json.dump(meta, open(os.path.join(dd, "related.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        built += 1
        print(f"QPACK {kind}-{rid}: {len(out)} דיווחים קשורים, אסמכתאות {len(found)}/{len(refs)}")
    print(f"CORP-QPACKS: נבנו {built} מתוך {len(items)}")


if __name__ == "__main__":
    main()
