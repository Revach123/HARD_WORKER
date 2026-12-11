# -*- coding: utf-8 -*-
"""
edgar_to_packs.py - מסמכי EDGAR לחבילות של חברות דואליות (manifest.sec_dual), אוטומטית (בקשת הבעלים 29/11).

לכל חבילה עם sec_dual ובלי edgar_checked:
  1. CIK: חיפוש טקסט מלא ב-EDGAR (efts) לפי כתובת האתר של החברה (maya_companies_full: site) בדוחות 20-F / 10-K / 40-F;
     ה-CIK עם הכי הרבה הגשות. בלי אתר / בלי תוצאה - לפי שם אנגלי מתוך שם החברה בתוצאת הסוכן (בסוגריים).
  2. data.sec.gov/submissions: הדוח השנתי האחרון (20-F / 10-K / 40-F) שפורסם עד 400 יום לפני היום.
  3. מתיקיית ההגשה: המסמך הראשי + Exhibit 21 / 8 / 8.1 (רשימת חברות הבת) -> packs/<id>/edgar/ (HTML + .txt נקי).
  manifest: edgar_files (כמו edgar-to-pack.yml) + edgar_checked {at, found, cik, name, form, filed, note}.
  found: false = החברה לא נמצאה ב-EDGAR (כנראה לא מדווחת ל-SEC) - הסוכן לא צריך לחפש.
"""
import argparse
import shutil
import html
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request
from collections import Counter
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser

UA = "Revach holdings research bot (research@revach.pages.dev)"
FORMS = ("20-F", "10-K", "40-F", "20-F/A", "10-K/A")


def get(url, raw=False, tries=3):
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Encoding": "identity"})
            with urllib.request.urlopen(req, timeout=60) as r:
                b = r.read()
            time.sleep(0.25)                       # SEC: עד 10 בקשות בשנייה
            return b if raw else json.loads(b)
        except Exception as e:                     # noqa: BLE001
            if i == tries - 1:
                print(f"  GET {url}: {e}")
                return None
            time.sleep(2 * (i + 1))


class _T(HTMLParser):
    BLOCK = {"p", "div", "br", "tr", "li", "h1", "h2", "h3", "h4", "h5", "h6", "table", "section"}

    def __init__(s):
        super().__init__(convert_charrefs=True)
        s.o, s.skip = [], 0

    def handle_starttag(s, t, a):
        if t in ("script", "style"):
            s.skip += 1
        elif t in s.BLOCK:
            s.o.append("\n")
        elif t in ("td", "th"):
            s.o.append(" | ")

    def handle_endtag(s, t):
        if t in ("script", "style"):
            s.skip = max(0, s.skip - 1)
        elif t in s.BLOCK:
            s.o.append("\n")

    def handle_data(s, x):
        if not s.skip:
            s.o.append(x)


def to_text(b):
    t = _T()
    t.feed(b.decode("utf-8", errors="replace"))
    txt = re.sub(r"[ \t\xa0]+", " ", "".join(t.o))
    return re.sub(r"\n\s*\n+", "\n\n", txt).strip() + "\n"


# דומיינים שמופיעים בהגשות של כל החברות הדואליות - לא מזהים חברה
GENERIC = ("tase.co.il", "isa.gov.il", "gov.il", "sec.gov", "nasdaq.com", "nyse.com")


def domain(site):
    s = str(site or "").strip().lower()
    s = re.sub(r"^https?://", "", s).split("/")[0]
    s = re.sub(r"^www\.", "", s)
    return s if re.fullmatch(r"[a-z0-9.-]+\.[a-z]{2,}", s) else ""


def cik_by_query(q):
    url = "https://efts.sec.gov/LATEST/search-index?q=" + urllib.parse.quote(q) + "&forms=" + ",".join(FORMS[:3])
    d = get(url)
    hits = ((d or {}).get("hits") or {}).get("hits") or []
    c = Counter()
    names = {}
    for h in hits:
        src = h.get("_source") or {}
        for cik, nm in zip(src.get("ciks") or [], src.get("display_names") or []):
            c[cik] += 1
            names[cik] = nm
    if not c:
        return None, None, 0
    cik, n = c.most_common(1)[0]
    return cik, names.get(cik), n


STOP = {"ltd", "limited", "inc", "corp", "corporation", "company", "co", "the", "group", "holdings", "holding", "plc", "n.v", "nv",
        "s.a", "sa", "technologies", "technology", "industries", "israel", "international", "global", "and", "of"}


def _toks(s):
    return {t for t in re.findall(r"[a-z0-9]+", str(s or "").lower()) if len(t) >= 3 and t not in STOP}


def plausible(filer, en, dom):
    """התאמה לפי אתר רק אם שם המגיש ב-SEC דומה לחברה: מילה משותפת עם השם באנגלית, או שם הדומיין בתוך שם המגיש.
    (issue 1736414: האתר bladeranger.com הופיע בהגשה של PRF Technologies, שקנתה ממנה פעילות)"""
    ft = _toks(filer)
    if ft & _toks(en):
        return True
    stem = re.sub(r"[^a-z0-9]", "", (dom or "").split(".")[0].lower())
    flat = re.sub(r"[^a-z0-9]", "", str(filer or "").lower())
    return bool(stem) and len(stem) >= 4 and (stem in flat or any(len(t) >= 4 and t in stem for t in ft))


def english_name(company):
    m = re.search(r"\(([A-Za-z][^()]*(?:Ltd|Limited|Inc|Corp|N\.V|plc|PLC|S\.A)[^()]*)\)", company or "") or \
        re.search(r"([A-Za-z][A-Za-z0-9 .,&'-]*(?:Ltd|Limited|Inc|Corp|N\.V|plc|PLC)\.?)", company or "")
    return m.group(1).strip() if m else ""


def latest_annual(cik):
    d = get(f"https://data.sec.gov/submissions/CIK{int(cik):010d}.json")
    if not d:
        return None, None
    r = (d.get("filings") or {}).get("recent") or {}
    cutoff = (datetime.now(timezone.utc) - timedelta(days=400)).strftime("%Y-%m-%d")
    for i, form in enumerate(r.get("form") or []):
        if form in FORMS and not form.endswith("/A") and r["filingDate"][i] >= cutoff:
            return d, {"form": form, "filed": r["filingDate"][i], "acc": r["accessionNumber"][i],
                       "primary": r["primaryDocument"][i]}
    return d, None


def prev_annual(sub, acc):
    """ההגשה השנתית הקודמת (לפני acc) - Exhibit 8.1 / 21 משולב לעתים בדרך הפניה מהשנה הקודמת (issue 1732552, AudioCodes)."""
    r = ((sub or {}).get("filings") or {}).get("recent") or {}
    seen = False
    for i, form in enumerate(r.get("form") or []):
        if r["accessionNumber"][i] == acc:
            seen = True
            continue
        if seen and form in FORMS and not form.endswith("/A"):
            return {"form": form, "filed": r["filingDate"][i], "acc": r["accessionNumber"][i]}
    return None


EX = re.compile(r"(?:ex|exh|exhibit)[-_ ]?(?:21|8)(?:[-_.]?0?1)?(?![0-9])", re.I)   # ex21 / ora-...xex21 / exhibit_8-1 / ex81


def exhibit_docs(cik, acc):
    folder = f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{acc.replace('-', '')}/"
    d = get(folder + "index.json")
    items = ((d or {}).get("directory") or {}).get("item") or []
    out = [folder + it["name"] for it in items
           if re.search(r"\.(htm|html|txt)$", it.get("name", ""), re.I) and EX.search(it["name"])
           and not re.search(r"descr", it["name"], re.I)]   # "exhibit21-...description" = Exhibit 2.1 (issue 1728505)
    return folder, out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--packs", required=True)
    ap.add_argument("--maya", required=True)
    ap.add_argument("--results", default="")
    ap.add_argument("--limit", type=int, default=100)
    ap.add_argument("--only", default="", help="report_id מסוימים (פסיק)")
    ap.add_argument("--recheck-notfound", action="store_true", help="לבדוק שוב חבילות שסומנו found: false")
    a = ap.parse_args()
    maya = json.load(open(a.maya, encoding="utf-8"))
    maya = maya if isinstance(maya, list) else maya.get("companies") or []
    by_cid = {str(c.get("companyId")): c for c in maya}
    by_hp = {str(c.get("corporateNo") or "").lstrip("0"): c for c in maya}
    only = {x.strip() for x in a.only.split(",") if x.strip()}
    done = 0
    for rid in sorted(os.listdir(a.packs)):
        mp = os.path.join(a.packs, rid, "manifest.json")
        if not os.path.exists(mp) or (only and rid not in only):
            continue
        m = json.load(open(mp, encoding="utf-8"))
        ck = m.get("edgar_checked") or {}
        generic_hit = any(g in str(ck.get("how") or "") for g in GENERIC)   # התאמה לפי tase.co.il (בורסה -> טבע, issue 1726162)
        # התאמות ישנות לפי אתר - נבדקות שוב פעם אחת עם בדיקת השם (issue 1736414)
        generic_hit = generic_hit or (str(ck.get("how") or "").startswith("site") and not ck.get("site_verified"))
        # התאמה קיימת בלי Exhibit של חברות בת - לבדוק פעם אחת את ההגשה השנתית הקודמת (issue 1732552)
        generic_hit = generic_hit or (ck.get("found") and ck.get("form") and not ck.get("prior_checked")
                                      and not any(x.get("role") == "subsidiaries_exhibit" for x in m.get("edgar_files") or []))
        if not m.get("sec_dual") or (ck and not only and not generic_hit and not (a.recheck_notfound and not ck.get("found"))):
            continue
        if done >= a.limit:
            break
        done += 1
        co = by_cid.get(str(m.get("company_id"))) or by_hp.get(str(m.get("hp") or "").lstrip("0")) or {}
        res_co = ""
        rp = os.path.join(a.results, rid + ".json") if a.results else ""
        if rp and os.path.exists(rp):
            try:
                res_co = json.load(open(rp, encoding="utf-8")).get("company") or ""
            except ValueError:
                pass
        dom = domain(co.get("site"))
        en = english_name(res_co) or english_name(m.get("company") or "")
        print(f"{rid} {m.get('company')}: site={dom or '-'} en={en or '-'}")
        cik = name = None
        how = ""
        for q in ([f'"www.{dom}"', f'"{dom}"'] if dom and dom not in GENERIC else []):     # בהגשות האתר לרוב עם www. (טוקן אחד בחיפוש)
            cik, name, n = cik_by_query(q)
            if cik and not plausible(name, en, dom):
                print(f"  site hit {name} (CIK {cik}) - השם לא תואם לחברה, לא נלקח")
                cik = name = None
            if cik:
                how = f"site {q} ({n} hits)"
                break
        if not cik and en:
            cik, name, n = cik_by_query(f'"{en}"')
            how = f"name {en} ({n} hits)" if cik else ""
        chk = {"at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%MZ"), "found": False, "site_verified": True}
        if ck.get("cik") and str(ck.get("cik")) != str(int(cik) if cik else ""):    # התאמה קודמת שגויה - למחוק את קבצי ה-EDGAR שלה
            shutil.rmtree(os.path.join(a.packs, rid, "edgar"), ignore_errors=True)
            m.pop("edgar_files", None)
            print(f"  הוסרה התאמה קודמת: CIK {ck.get('cik')} {ck.get('name')}")
        if not cik:
            chk["note"] = ("לא נמצאה ב-EDGAR (לפי אתר החברה ושם באנגלית) - כנראה לא מדווחת ל-SEC, ואזכורי SEC בדוח הם של צדדים"
                           " שלישיים (רוכשת / בעל שליטה / חברת פורטפוליו). אם הדוח עצמו הוא 20-F / 10-K או מציין CIK / Commission File"
                           " Number של החברה - זו החמצה של החיפוש: לדווח ב-issues (kind other) עם ה-CIK")
        else:
            sub, ann = latest_annual(cik)
            chk.update({"found": True, "cik": str(int(cik)), "name": (sub or {}).get("name") or name, "how": how})
            if not ann:
                chk["note"] = "נמצאה ב-EDGAR, אבל אין דוח שנתי (20-F / 10-K / 40-F) בשנה האחרונה"
            else:
                chk.update({"form": ann["form"], "filed": ann["filed"], "accession": ann["acc"]})
                folder, exs = exhibit_docs(cik, ann["acc"])
                urls = [folder + ann["primary"]] + [u for u in exs if not u.endswith(ann["primary"])]
                ed = os.path.join(a.packs, rid, "edgar")
                os.makedirs(ed, exist_ok=True)
                files = []
                for u in urls[:4]:
                    b = get(u, raw=True)
                    if not b:
                        continue
                    fn = os.path.basename(u)
                    open(os.path.join(ed, fn), "wb").write(b)
                    txt = to_text(b)
                    open(os.path.join(ed, fn + ".txt"), "w", encoding="utf-8").write(txt)
                    files.append({"file": "edgar/" + fn, "text": "edgar/" + fn + ".txt", "url": u, "chars": len(txt),
                                  "role": "annual" if u.endswith(ann["primary"]) else "subsidiaries_exhibit"})
                old = {x["url"]: x for x in m.get("edgar_files") or []}
                for x in files:
                    old[x["url"]] = x
                m["edgar_files"] = list(old.values())
                if not any(x["role"] == "subsidiaries_exhibit" for x in files):
                    pa = prev_annual(sub, ann["acc"])
                    pexs = exhibit_docs(cik, pa["acc"])[1] if pa else []
                    for u in pexs[:2]:
                        b = get(u, raw=True)
                        if not b:
                            continue
                        fn = "prev_" + os.path.basename(u)
                        open(os.path.join(ed, fn), "wb").write(b)
                        txt = to_text(b)
                        open(os.path.join(ed, fn + ".txt"), "w", encoding="utf-8").write(txt)
                        x = {"file": "edgar/" + fn, "text": "edgar/" + fn + ".txt", "url": u, "chars": len(txt),
                             "role": "subsidiaries_exhibit_prior", "filed": pa["filed"]}
                        old[u] = x
                        files.append(x)
                    m["edgar_files"] = list(old.values())
                    if pexs:
                        chk["note"] = (f"אין Exhibit 21 / 8 בהגשה האחרונה - צורף Exhibit מההגשה השנתית הקודמת ({pa['form']} {pa['filed']}),"
                                       " שהדוח האחרון משלב לרוב בדרך הפניה. לבדוק מול הדוח האחרון (חברות שנוספו / נמכרו מאז)")
                    else:
                        chk["note"] = "אין Exhibit 21 / 8 נפרד בהגשה ובהגשה הקודמת - רשימת חברות הבת בתוך הדוח השנתי (Item 4.C / Item 1)"
                chk["prior_checked"] = True
                print(f"  CIK {cik} {chk['name']}: {ann['form']} {ann['filed']}, {len(files)} קבצים")
        m["edgar_checked"] = chk
        json.dump(m, open(mp, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(f"EDGAR: {done} חבילות נבדקו")


if __name__ == "__main__":
    sys.exit(main())
