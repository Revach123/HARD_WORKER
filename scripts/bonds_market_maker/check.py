"""לכמה מאג"ח הקונצרני הסחיר יש עושה שוק: השדה is_market_maker שסריקת הניירות כבר שומרת ב-D1 (קריאה בלבד)."""
import json
import os
import sys

data, dump = sys.argv[1], sys.argv[2]
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "results", "bonds_market_maker")

bonds = {str(b["security_id"]) for b in json.load(open(os.path.join(data, "bonds_all.json"), encoding="utf-8"))["rows"]
         if b["is_tradable"] and b["security_type"] == 'אג"ח קונצרני'}
rows = {str(r["security_id"]): r for r in json.load(open(dump, encoding="utf-8"))[0]["results"]}
found = [rows[s] for s in bonds if s in rows]
seen = sorted(r["last_seen_at"] for r in found if r["last_seen_at"])
count = {"yes": sum(r["is_market_maker"] in (1, True, "1", "true") for r in found),
         "no": sum(r["is_market_maker"] in (0, False, "0", "false") for r in found)}
count["unknown"] = len(bonds) - count["yes"] - count["no"]
result = {"total": len(bonds), "count": count, "last_seen_from": seen[0] if seen else None,
          "last_seen_to": seen[-1] if seen else None}
info = {str(b["security_id"]): b for b in json.load(open(os.path.join(data, "bonds_all.json"), encoding="utf-8"))["rows"]}
result["with_market_maker"] = sorted(
    ({"security_id": r["security_id"], "name": info[str(r["security_id"])]["security_name"],
      "issuer": info[str(r["security_id"])]["issuer_name"]} for r in found if r["is_market_maker"] in (1, True, "1", "true")),
    key=lambda x: x["name"])
os.makedirs(OUT, exist_ok=True)
json.dump(result, open(os.path.join(OUT, "results.json"), "w", encoding="utf-8"), indent=1)
print(result)
