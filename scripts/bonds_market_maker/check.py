"""לכמה מאג"ח הקונצרני הסחיר יש עושה שוק: השדה isMarketMaker בפרטי החברה במאיה. מאיה חוסמת (403) -> עוצרים."""
import json
import os
import sys
import time

import requests

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "company_ownership"))
from maya_reports_client import HEADERS  # noqa: E402

DATA = sys.argv[1]
OUT = os.path.join(HERE, "..", "..", "results", "bonds_market_maker")

rows = json.load(open(os.path.join(DATA, "bonds_all.json"), encoding="utf-8"))["rows"]
ids = json.load(open(os.path.join(DATA, "maya_company_ids.json"), encoding="utf-8"))["ids"]
bonds = {str(b["security_id"]): b for b in rows if b["is_tradable"] and b["security_type"] == 'אג"ח קונצרני'}
flags, errors = {}, []
for company_id in sorted({ids[b["chp_number"]] for b in bonds.values() if b["chp_number"] in ids}):
    time.sleep(1.0)
    r = requests.get(f"https://maya.tase.co.il/api/v1/companies/{company_id}/details", headers=HEADERS, timeout=60)
    if r.status_code == 403:
        sys.exit(f"Maya blocked the request (403) at company {company_id} - stopping")
    if r.status_code != 200:
        errors.append({"company": company_id, "status": r.status_code})
        continue
    for s in r.json().get("secrities") or []:
        sid = str(s.get("securityId") or s.get("id"))
        if sid in bonds:
            flags[sid] = s.get("isMarketMaker")

count = {"yes": sum(v is True for v in flags.values()), "no": sum(v is False for v in flags.values()),
         "unknown": len(bonds) - sum(v is True or v is False for v in flags.values())}
os.makedirs(OUT, exist_ok=True)
json.dump({"total": len(bonds), "count": count, "errors": errors,
           "securities": {k: {"name": b["security_name"], "market_maker": flags.get(k)} for k, b in bonds.items()}},
          open(os.path.join(OUT, "results.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
print("total", len(bonds), count, "errors", len(errors))
