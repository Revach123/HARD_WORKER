# -*- coding: utf-8 -*-
"""
review_notify.py - מייל לבעל האתר כשנוספו שינויים שממתינים לאישור בדשבורד הפענוח (בלי AI).

משווה את pending.json הקודם (לפני build_review.py) לחדש: אם נוספו פריטים שבאמת ממתינים להכרעה - שאלות, או שינויים
שלא עברו בדיקה (gated_changes) - שולח מייל מעוצב (scripts/registry/alerts.py במאגר Revach) עם שורה לכל חברה וכפתור לדשבורד.
שינויים שהסוכן אימת (verified_changes) נכנסים לאתר אוטומטית (review_apply.py) ולא ממתינים לאישור - לא שולחים עליהם מייל.
בלי חדשים - בלי מייל.

הרצה:  python review_notify.py --old /tmp/pending_old.json --new ../../revach/data/holdings/review/pending.json --alerts ../../revach/scripts/registry
"""
import argparse
import json
import os
import sys

DASH = "https://revach.pages.dev/extraction-dashboard"


def items(path):
    try:
        d = json.load(open(path, encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    out = {}
    for r in d.get("reports") or []:
        for q in r.get("questions") or []:
            out[q["item_id"]] = (r, "q")
        for c in r.get("gated_changes") or []:
            if c.get("item_id"):
                out[c["item_id"]] = (r, "g")
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--old", required=True)
    ap.add_argument("--new", required=True)
    ap.add_argument("--alerts", required=True, help="תיקיית alerts.py")
    a = ap.parse_args()
    old, new = items(a.old), items(a.new)
    fresh = [k for k in new if k not in old]
    # פריט שכבר הוכרע (אושר / נענה - רשום ב-applied.json ליד pending.json) לא נשלח שוב, גם אם חזר לרשימה (31/12: תפרון,
    # שאושר ב-28/12, הופיע שוב במייל כ"ממתין לאישור")
    try:
        ap_ = json.load(open(os.path.join(os.path.dirname(a.new), "applied.json"), encoding="utf-8"))
        decided = set(ap_.get("gated") or {}) | set(ap_.get("answers") or {}) | set(ap_.get("registry") or {})
    except (OSError, ValueError):
        decided = set()
    fresh = [k for k in fresh if k not in decided]
    if not fresh:
        print("NOTIFY: אין פריטים חדשים - בלי מייל")
        return 0
    by_rep = {}
    for k in fresh:
        r, kind = new[k]
        e = by_rep.setdefault(r["report_id"], {"r": r, "q": 0, "g": 0})
        e[kind] += 1
    rows = []
    for e in by_rep.values():
        parts = []
        if e["g"]:
            parts.append(f"{e['g']} שינויים ממתינים לאישור")
        if e["q"]:
            parts.append(f"{e['q']} שאלות")
        rows.append((e["r"].get("company") or e["r"]["report_id"], " | ".join(parts), True))
    nq = sum(e["q"] for e in by_rep.values())
    ng = sum(e["g"] for e in by_rep.values())
    what = " ו-".join(x for x in ((f"{ng} שינויים שלא עברו בדיקה" if ng else ""), (f"{nq} שאלות שצריכות הכרעה" if nq else "")) if x)
    body = (f"סוכן החילוץ סיים לבדוק דוחות. ממתינים לאישורך: {what}.\n"
            "שינויים אלה לא נכנסים לאתר לפני הכרעה בדשבורד.")
    sys.path.insert(0, a.alerts)
    import alerts
    alerts.alert(f"{len(by_rep)} דוחות ממתינים לאישור", body, error=False, rows=rows,
                 link=("לדשבורד האישורים", DASH), subtitle="חילוץ החזקות - ממתין לאישור", accent="#c8a96e", sign="&#9998;",
                 from_name="הון כשר - חילוץ החזקות")
    return 0


if __name__ == "__main__":
    sys.exit(main())
