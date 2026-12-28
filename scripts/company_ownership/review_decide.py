"""החלטות מפקח בדשבורד ההחזקות (23/12): כותב ל-holdings_review (securities_db) כמו הדשבורד, עם note "supervisor".
DECISIONS (JSON): [{"item_id","report_id","kind","decision","value"}]. LOOKUP: מספרי רשם להדפסת שמם (companies / partnerships)."""
import json, os, urllib.request
from datetime import datetime, timezone

acc, tok = os.environ["CF_ACCOUNT_ID"], os.environ["CF_D1_TOKEN"]


def q(db, sql, params):
    url = f"https://api.cloudflare.com/client/v4/accounts/{acc}/d1/database/{db}/query"
    req = urllib.request.Request(url, data=json.dumps({"sql": sql, "params": params}).encode(), method="POST",
                                 headers={"Authorization": f"Bearer {tok}", "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=120) as r:
        return json.loads(r.read().decode())["result"][0]["results"]


REG, SEC = "c1d082fc-c125-4f62-8b33-9b62d5bda2da", "cfacee10-f755-4f6a-9a00-9c741b7218c3"
for n in [x for x in os.environ.get("LOOKUP", "").replace(",", " ").split() if x]:
    for t in ("companies", "partnerships"):
        for r in q(REG, f"SELECT * FROM {t} WHERE id = ?", [n]):
            print(f"REG {n} | {t} | {r.get('name')} | {r.get('status')}")
            if os.environ.get("FULL"):
                print("ROW " + json.dumps(r, ensure_ascii=False))
if os.environ.get("DUMP"):          # קריאה בלבד: כל ההחלטות (מדשבורד / מפקח), לבדיקה מה עוד פתוח
    for r in q(SEC, "SELECT item_id, report_id, kind, decision, value, note, decided_at, applied_at FROM holdings_review", []):
        print("ROWD " + json.dumps(r, ensure_ascii=False))
now = datetime.now(timezone.utc).isoformat(timespec="seconds")
for d in json.loads(os.environ.get("DECISIONS") or "[]"):
    q(SEC, "INSERT INTO holdings_review (item_id, report_id, kind, decision, value, note, decided_at) VALUES (?, ?, ?, ?, ?, ?, ?) "
           "ON CONFLICT(item_id) DO UPDATE SET decision = excluded.decision, value = excluded.value, note = excluded.note, "
           "decided_at = excluded.decided_at WHERE holdings_review.applied_at IS NULL",
      [d["item_id"], d.get("report_id") or "", d.get("kind") or "question", d["decision"], d.get("value"), "supervisor", now])
    print(f"DECIDED {d['item_id']} | {d['decision']} | {d.get('value')}")
