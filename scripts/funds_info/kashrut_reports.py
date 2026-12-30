# -*- coding: utf-8 -*-
"""
kashrut_reports.py - כל הדיווחים של קרנות מסוימות במאיה (דף "דיווחים" של הקרן), וחיפוש אזכור כשרות בכל אחד מהם:
דיווח על קבלת אישור כשרות / הארכה / החלפת גוף / ביטול, תיקון תשקיף, שינוי הסכם וכו'.

שימוש: python kashrut_reports.py --ids 5124482,1146976 [--from 2020-01-01] [--minutes 60]
פלט: data/funds_info/prospectus/fund_reports.json   {"funds": {קרן: [id]}, "reports": {id: {form, pub, title, mgr, url, files, kosher}}}
     text/NN/<id>-<k>.txt.gz  ;  דף הדיווח עצמו (htm): text/NN/<id>-h.txt.gz
"""
import argparse, html, json, os, re, sys, time
from collections import Counter
from datetime import date

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import prospectus_fetch as pf   # noqa: E402

OUT = os.path.join(pf.OUT, "fund_reports.json")
SKIP = re.compile(r"דוח חודשי|דוחות כספיים|דו\"ח חודשי|אסיפ|אספ")
KOSHER = re.compile(r'הלכתי|ההלכה|כשרות|ואזנר|קרליץ|גלאט|חרדית|בד"?[צץ]\b')


def patient(method, url, what, **kw):
    """חסימה של מאיה נמשכת לפעמים כמה דקות - סבבים נוספים לפני ויתור."""
    for i in range(6):
        try:
            return pf.req(method, url, what, **kw)
        except pf.Blocked as e:
            if "400" in str(e) or "404" in str(e) or i == 5:
                raise
            time.sleep(45)


def fund_reports(fid, frm="", form="", kinds=("mutual-funds", "etfs")):
    """בלי תאריך מאיה מחזירה רק שנה אחרונה. דיווחי קרן סל מפוצלים בין שתי הרשימות."""
    out = {}
    for kind in kinds:
        off = 0
        while True:
            body = {"limit": 20, "offset": off, "fundId": int(fid)}
            if frm:
                body.update(fromDate=f"{frm}T00:00:00.000Z", toDate=f"{date.today()}T00:00:00.000Z")
            if form:
                body["formId"] = form
            r = patient("POST", f"{pf.cl.BASE}/api/v1/reports/{kind}", f"דיווחי {fid} {kind} {form} {off}",
                        headers=dict(pf.cl.HEADERS, referer=f"{pf.cl.BASE}/he/funds/mutual-funds/{fid}/reports"), data=json.dumps(body))
            d = r.json() or []
            out.update({x["id"]: x for x in d})
            off += len(d)
            if not d or off >= int(r.headers.get("x-total-count") or 0) or off > 1500:
                break
    return sorted(out.values(), key=lambda x: x.get("publishDate") or "", reverse=True)


def page_text(rep):
    a = pf.atts(rep, pdf=False)
    if not a:
        return ""
    raw = patient("GET", pf.cl.FILES_BASE + a[0]["url"], f"htm {rep['id']}", headers=pf.cl.GET_HEADERS).content
    enc = "utf-8" if b"utf-8" in raw[:1500].lower() else "cp1255"
    t = re.sub(r"(?is)<(style|script).*?</\1>", " ", raw.decode(enc, "replace"))
    t = html.unescape(re.sub(r"<[^>]+>", " ", re.sub(r"(?i)<(?:br|/tr|/p|/div)[^>]*>", "\n", t)))
    return "\n".join(l for l in (re.sub(r"\s+", " ", pf.MARKS.sub("", x)).strip() for x in t.split("\n")) if l)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--ids", required=True)
    ap.add_argument("--from", dest="frm", default="2020-01-01")
    ap.add_argument("--forms", default="", help="ק123,ק062 - רק הטפסים האלה (מהיר בהרבה, ומאפשר לחזור שנים אחורה)")
    ap.add_argument("--minutes", type=float, default=60)
    a = ap.parse_args()
    t0 = time.time()
    db = json.load(open(OUT, encoding="utf-8")) if os.path.exists(OUT) else {"funds": {}, "reports": {}}
    have = json.load(open(pf.INDEX, encoding="utf-8"))["reports"]

    def save():
        with open(OUT, "w", encoding="utf-8") as f:
            json.dump(db, f, ensure_ascii=False, indent=0)

    forms, fails = Counter(), 0
    for fid in a.ids.split(","):
        if time.time() - t0 > a.minutes * 60:
            print("נגמר הזמן")
            break
        reps = [x for form in a.forms.split(",") for x in fund_reports(fid, a.frm, form)]
        db["funds"][fid] = sorted(set(db["funds"].get(fid, [])) | {str(r["id"]) for r in reps}, key=int, reverse=True)
        print(f"\n### {fid}: {len(reps)} דיווחים {Counter(r.get('formId') for r in reps)}, {reps[-1]['publishDate'][:10] if reps else ''} - {reps[0]['publishDate'][:10] if reps else ''}", flush=True)
        for rep in reps:
            rid, pub, title = str(rep["id"]), (rep.get("publishDate") or "")[:10], rep.get("title") or ""
            forms[(rep.get("formId"), title[:45])] += 1
            if rid in db["reports"] or pub < a.frm:
                continue
            rec = {"form": rep.get("formId"), "pub": pub, "title": title, "files": [],
                   "mgr": ((rep.get("companies") or [{}])[0].get("name") or "").strip()}
            db["reports"][rid] = rec
            if SKIP.search(title):
                continue
            try:
                texts = []
                if (have.get(rid) or {}).get("files"):
                    rec["files"] = have[rid]["files"]
                    texts = [pf.read_text(rid, k) for k in range(len(rec["files"]))]
                else:
                    h = page_text(rep)
                    if h:
                        pf.write_text(rid, "h", h)
                        texts.append(h)
                    for k, x in enumerate(pf.atts(rep)):
                        data = patient("GET", pf.cl.FILES_BASE + x["url"], f"pdf {rid}-{k}", headers=pf.cl.GET_HEADERS).content
                        t, note = pf.pdf_text(data) if data[:4] == b"%PDF" else ("", "לא PDF")
                        pf.write_text(rid, k, t)
                        rec["files"].append({"url": x["url"], "name": x.get("fileName") or "", "chars": len(t), **({"note": note} if note else {})})
                        texts.append(t)
                u = " ".join(" ".join(texts).split())
                m = next(iter(re.finditer("ואזנר|קרליץ|גלאט", u)), None) or KOSHER.search(u)
                rec["kosher"] = bool(m)
                if m and rec["form"] not in ("ק121", "ק131", "ק141"):
                    print(f"  * {rid} {pub} {rec['form']} {title[:80]} | ...{u[max(0, m.start() - 150):m.end() + 350]}", flush=True)
            except pf.Blocked as e:
                fails += 1
                rec["fail"] = 1
                print(f"  ! {rid} {e}", flush=True)
        save()
    print("\nטפסים:")
    for k, n in forms.most_common(60):
        print("  ", n, k)
    print("כשלונות:", fails)


if __name__ == "__main__":
    main()
