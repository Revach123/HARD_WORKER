# -*- coding: utf-8 -*-
"""
build_projects.py - רשימת הפרויקטים של כל חברה (הכרעת הבעלים 29/11), נפרדת מעץ החברות.

מקור: results/<report_id>.json בענף agent-results - השדה projects (פרויקטים / נכסים / הסדרים משותפים שאינם ישות משפטית).
פלט: data/holdings/projects.json באתר:
  {"updated": ..., "parents": {<ח.פ החברה המדווחת>: {"company", "report_id", "report_date", "as_of",
                                                     "projects": [{name, kind, pct, partners, held_via, location, status, page}]}}}
כשיש כמה דוחות לאותה חברה - הדוח העדכני (as_of / report_date) שיש בו projects.
"""
import argparse
import glob
import json
import os
from datetime import datetime, timezone

from build_review import cid_to_hp

KEEP = ("name", "kind", "pct", "partners", "held_via", "location", "status", "file", "page")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--results", required=True)
    ap.add_argument("--packs", default="")
    ap.add_argument("--maya", default="")
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    c2h = cid_to_hp(a.maya) if a.maya else {}
    best = {}
    for f in sorted(glob.glob(os.path.join(a.results, "*.json"))):
        try:
            d = json.load(open(f, encoding="utf-8"))
        except ValueError:
            continue
        P = d.get("projects")
        if not isinstance(P, list):
            continue                       # תוצאה מלפני 29/11 - עוד אין בה רשימת פרויקטים
        rid = str(d.get("report_id") or os.path.basename(f)[:-5])
        man = {}
        mp = os.path.join(a.packs, rid, "manifest.json") if a.packs else ""
        if mp and os.path.exists(mp):
            man = json.load(open(mp, encoding="utf-8"))
        hp = str(man.get("hp") or c2h.get(str(man.get("company_id") or "")) or d.get("hp") or "").lstrip("0")
        if not hp:
            continue
        when = str(d.get("as_of") or d.get("report_date") or "")
        if hp in best and best[hp]["_when"] >= when:
            continue
        rows = []
        for p in P:
            if not isinstance(p, dict) or not p.get("name"):
                continue
            r = {k: p.get(k) for k in KEEP if p.get(k) not in (None, "", [])}
            if r.get("held_via") == "REPORTING_COMPANY":
                r.pop("held_via")
            rows.append(r)
        best[hp] = {"company": d.get("company") or man.get("company"), "report_id": rid,
                    "report_date": d.get("report_date"), "as_of": d.get("as_of"), "projects": rows, "_when": when}
    for v in best.values():
        v.pop("_when", None)
    out = {"updated": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
           "parents": {k: best[k] for k in sorted(best)}}
    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    old = None
    if os.path.exists(a.out):
        try:
            old = json.load(open(a.out, encoding="utf-8"))
        except ValueError:
            old = None
    if old and old.get("parents") == out["parents"]:
        print("projects.json: אין שינוי")
        return
    json.dump(out, open(a.out, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(f"projects.json: {len(best)} חברות, {sum(len(v['projects']) for v in best.values())} פרויקטים")


if __name__ == "__main__":
    main()
