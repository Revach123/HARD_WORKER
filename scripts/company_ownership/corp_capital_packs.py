#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""corp_capital_packs.py - חבילות אירועי הון לסוכן CORP עם הטקסט המלא של דיווח ת087 (האינדקס שומר רק 150-220 שורות).
קלט: revach/data/corp_events/{t087-index,capital_events}.json, הקוד של Revach (corp_events, t077_core). פלט: wp/corp/capital/<rid>.json.
RIDS (פסיקים) או הכול."""
import json
import os
import sys
import time

sys.path.insert(0, "revach/scripts/company_ownership")
import corp_events as CE      # noqa: E402
import t077_core as C         # noqa: E402

D = "revach/data/corp_events/"
OUT = "wp/corp/capital"


def main():
    R = json.load(open(D + "t087-index.json", encoding="utf-8"))
    R = R.get("reports", R)
    ce = json.load(open(D + "capital_events.json", encoding="utf-8"))["companies"]
    want = {x.strip() for x in (os.environ.get("RIDS") or "").split(",") if x.strip()}
    s = C.new_session()
    os.makedirs(OUT, exist_ok=True)
    ok = 0
    for hp, evs in ce.items():
        for e in evs:
            rid = e["ref"]
            if want and rid not in want:
                continue
            r, m = R[rid], R[rid]["meta"]
            try:
                raw = C.fetch_report_html(s, m["url"])
                lines = CE.visible_lines(raw, limit=100000)
            except Exception as ex:
                print(f"PACK {rid}: נכשל {type(ex).__name__}: {ex}"[:200])
                continue
            pack = {"report_id": rid, "kind": "capital", "company": m.get("companyName"),
                    "company_full": (r.get("fields") or {}).get("ShemYeshutIvrit"), "hp": hp, "date": e.get("date"),
                    "publish_date": (m.get("publishDate") or "")[:10], "title": m.get("title"),
                    "maya_url": "https://maya.tase.co.il/reports/details/" + rid,
                    "cand": {k: e.get(k) for k in ("kind", "before", "after", "newPct", "reason", "share", "text")},
                    "fields": r.get("fields"), "text": lines, "text_full": True}
            json.dump(pack, open(f"{OUT}/{rid}.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
            ok += 1
            print(f"PACK {rid}: {m.get('companyName')} - {len(lines)} שורות")
            time.sleep(0.4)
    print(f"CORP-PACKS: נבנו {ok}")


if __name__ == "__main__":
    main()
