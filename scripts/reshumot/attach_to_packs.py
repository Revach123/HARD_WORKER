# -*- coding: utf-8 -*-
"""
attach_to_packs.py - הודעות רשומות (ילקוט הפרסומים) שנוגעות לקבוצה של כל חבילה -> manifest.reshumot.

מקורות: data/reshumot/mergers.json (מיזוגים מפוענחים), data/reshumot/notices.json (פירוק מרצון / סיום פירוק / שינוי שם /
הפיכה לפרטית - השמות מכותרת ההודעה), עץ החברות באתר (extracted_subsidiaries.json - שמות חברת האם וכל חברות הבת),
ושם החברה המדווחת ממאיה. התאמה: מפתח שם מנורמל זהה (בלי צורת התאגדות, פיסוק ורווחים) - בלי התאמה רופפת, כדי לא לצרף רעש.
manifest.reshumot = [{type, date, issue, no, matched, companies, title}] - עד 80, מהחדש לישן.
"""
import argparse
import json
import os
import re
from collections import defaultdict

LEGAL = r'בע"?מ|בע״מ|\(?ה?חברה\)?|ltd\.?|limited|inc\.?|llc|l\.?p\.?|plc|corp\.?|s\.?a\.?|gmbh|b\.?v\.?|n\.?v\.?|שותפות\s+מוגבלת|ש\.?מ\.?'


def key(n):
    n = str(n or "").lower()
    n = re.sub(LEGAL, " ", n)
    n = re.sub(r"[\"'׳״`.,()\-–:;/&]", " ", n)
    return " ".join(n.split())


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--packs", required=True)
    ap.add_argument("--site", required=True)
    ap.add_argument("--maya", required=True)
    ap.add_argument("--data", default="data/reshumot")
    a = ap.parse_args()
    site = json.load(open(a.site, encoding="utf-8")).get("parents", {})
    maya = json.load(open(a.maya, encoding="utf-8"))
    maya = maya if isinstance(maya, list) else maya.get("companies") or []
    hp_name = {str(c.get("corporateNo") or "").lstrip("0"): c.get("longName") or c.get("name") for c in maya}
    # אינדקס: מפתח שם -> [(hp קבוצה, השם המקורי)]
    idx = defaultdict(list)
    for hp, x in site.items():
        for n in [hp_name.get(hp)] + [c.get("name") for c in x.get("children") or []] + [c.get("raw") for c in x.get("children") or []]:
            k = key(n)
            if len(k) >= 4:
                idx[k].append((hp, n))
    for hp, n in hp_name.items():
        k = key(n)
        if len(k) >= 4 and not any(h == hp for h, _ in idx.get(k, [])):
            idx[k].append((hp, n))
    items = defaultdict(list)       # hp -> notices
    mg = json.load(open(os.path.join(a.data, "mergers.json"), encoding="utf-8")).get("mergers") or []
    for m in mg:
        hit = {}
        for c in m.get("companies") or []:
            for hp, n in idx.get(key(c), []):
                hit.setdefault(hp, []).append(c)
        for hp, cs in hit.items():
            items[hp].append({"type": "merger", "date": m["date"], "issue": m["issue"], "no": m["no"], "decision": m.get("decision"),
                              "matched": sorted(set(cs)), "companies": m["companies"][:12]})
    nt = json.load(open(os.path.join(a.data, "notices.json"), encoding="utf-8")).get("notices") or []
    for x in nt:
        if x["type"] == "merger":
            continue
        hit = {}
        for c in x.get("companies") or []:
            for hp, n in idx.get(key(c), []):
                hit.setdefault(hp, []).append(c)
        for hp, cs in hit.items():
            items[hp].append({"type": x["type"], "date": x["date"], "issue": x["issue"], "matched": sorted(set(cs)), "title": x["title"][:200]})
    n_packs = n_items = 0
    for rid in sorted(os.listdir(a.packs)):
        mp = os.path.join(a.packs, rid, "manifest.json")
        if not os.path.exists(mp):
            continue
        try:
            m = json.load(open(mp, encoding="utf-8"))
        except ValueError as e:
            print(f"  {rid}: manifest פגום - מדלגים ({e})")
            continue
        hp = str(m.get("hp") or "").lstrip("0")
        lst = sorted(items.get(hp) or [], key=lambda z: z["date"], reverse=True)[:80]
        if (m.get("reshumot") or []) == lst:
            continue
        if lst:
            m["reshumot"] = lst
        else:
            m.pop("reshumot", None)
        json.dump(m, open(mp, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        n_packs += 1
        n_items += len(lst)
    print(f"reshumot -> packs: {n_packs} חבילות עודכנו ({n_items} הודעות); קבוצות עם הודעות: {len(items)}")


if __name__ == "__main__":
    main()
