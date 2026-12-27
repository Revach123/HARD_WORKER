"""בדיקה חד-פעמית: האם הנתונים ב-fundscenter מתעדכנים במהלך היום, או רק פעם ביום.
רץ כמה פעמים ביום (probe-fundscenter-intraday.yml) מתוך checkout של Revach (scripts/fundscenter.py),
ושומר בכל ריצה תקציר לכל קרן: תאריך מחיר, מחיר, סטיית עקיבה, תאריך ההרכב וטביעת אצבע של ההרכב -
ואת ההשוואה לריצה הקודמת באותו יום. הפלט: <revach>/probe/fundscenter/<תאריך>/<HHMM>.json"""
import hashlib, json, os, sys, time
from collections import Counter
from datetime import datetime
from zoneinfo import ZoneInfo

REV = sys.argv[1] if len(sys.argv) > 1 else "revach"
sys.path.insert(0, os.path.join(REV, "scripts"))
import fundscenter as fc  # noqa: E402

now = datetime.now(ZoneInfo("Asia/Jerusalem"))
key = fc.get_key()
funds, comp = {}, {}
for brand, (mname, men) in fc.MANAGERS.items():
    try:
        for f in fc.list_manager(brand, men, key):
            funds.setdefault(f["nrnum"], f)
    except Exception as e:
        print("list", brand, type(e).__name__)
    try:
        for nr, d in fc.fetch_components_all(brand, men, key).items():
            comp.setdefault(nr, d)
    except Exception as e:
        print("comp", brand, type(e).__name__)
    time.sleep(0.3)

h = lambda o: hashlib.sha1(json.dumps(o, ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:12]
rows = {nr: [f.get("price_date"), f.get("last_price"), f.get("tracking_diff"), f.get("tracking_date"),
             (comp.get(nr) or {}).get("as_of"), h((comp.get(nr) or {}).get("holdings", []))] for nr, f in funds.items()}
out = {"fetched_at": now.isoformat(timespec="seconds"), "funds_count": len(funds), "with_holdings": len(comp),
       "price_dates": dict(Counter(r[0] for r in rows.values()).most_common(5)),
       "holdings_dates": dict(Counter(r[4] for r in rows.values()).most_common(5)), "funds": rows}

d = os.path.join(REV, "probe", "fundscenter", now.strftime("%Y-%m-%d"))
os.makedirs(d, exist_ok=True)
prev = sorted(f for f in os.listdir(d) if f.endswith(".json"))
if prev:
    p = json.load(open(os.path.join(d, prev[-1]), encoding="utf-8"))
    pf = p.get("funds", {})
    ch = lambda i: [nr for nr, r in rows.items() if nr in pf and pf[nr][i] != r[i]]
    out["vs_prev"] = {"prev": p.get("fetched_at"), "price_changed": len(ch(1)), "price_date_changed": len(ch(0)),
                      "tracking_changed": len(ch(2)), "holdings_changed": len(ch(5)), "holdings_date_changed": len(ch(4)),
                      "examples_price": ch(1)[:10], "examples_holdings": ch(5)[:10]}
json.dump(out, open(os.path.join(d, now.strftime("%H%M") + ".json"), "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))
print("funds", len(funds), "holdings", len(comp), "price dates", out["price_dates"], "vs prev", {k: v for k, v in out.get("vs_prev", {}).items() if not k.startswith("examples")})
