# -*- coding: utf-8 -*-
"""
kashrut_reports.py - דיווחים שוטפים של קרנות במאיה (לא תשקיף / דוח שנתי) שמודיעים על אישור כשרות, הארכה, החלפת גוף או ביטול.

--probe: רק מדפיס - אילו טפסים יש, ומה מחזיר החיפוש החופשי של מאיה.
"""
import json, os, sys, time
from collections import Counter
from datetime import date, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import prospectus_fetch as pf   # noqa: E402

WORDS = ["כשרות", "הלכתי", "כשרה", "הכשר", "ועד הפיקוח", "תעודת"]


def search(kind, frm, to, text="", form="", pages=40):
    out, seen = [], set()
    for page in range(1, pages + 1):
        body = {"pageNumber": page, "fromDate": f"{frm}T21:00:00.000Z", "toDate": f"{to}T21:00:00.000Z",
                "noMeetings": False, "isPriority": False, "isSingle": False, "isIntendToTaseMember": False,
                "by": "company", "formId": form, "freeText": text, "limit": 30, "offset": (page - 1) * 30}
        data = pf.req("POST", f"{pf.cl.BASE}/api/v1/reports/{kind}", f"חיפוש {text} {frm} {page}",
                      headers=dict(pf.cl.HEADERS, referer=f"{pf.cl.BASE}/he/reports/{kind}"), data=json.dumps(body)).json() or []
        new = [x for x in data if x["id"] not in seen]
        seen.update(x["id"] for x in new)
        out += new
        if len(data) < 30 or not new:
            break
    return out


def show(x):
    return f"{x['id']} {x['publishDate'][:16]} {x.get('formId')} | {x['title'][:110]} | {[c['name'] for c in x.get('companies') or []][:3]}"


def probe():
    to = date.today() - timedelta(days=1)
    for kind in ("mutual-funds", "etfs"):
        for w in WORDS:
            r = search(kind, date(2022, 1, 1), to, w, pages=3)
            print(f"\n== {kind} '{w}': {len(r)}")
            for x in r[:12]:
                print("  ", show(x))
        for a, b in ((date(2026, 3, 28), date(2026, 3, 29)), (date(2026, 12, 20), date(2026, 12, 23)), (date(2023, 2, 7), date(2023, 2, 8))):
            r = search(kind, a, b, pages=12)
            c = Counter((x.get("formId"), x["title"][:40]) for x in r if x.get("formId") != "ק121")
            print(f"\n== {kind} {a}: {len(r)}")
            for k, n in c.most_common(45):
                print("  ", n, k)
            if r:
                print(json.dumps(r[0], ensure_ascii=False)[:1500])


if __name__ == "__main__":
    if "--probe" in sys.argv:
        probe()
