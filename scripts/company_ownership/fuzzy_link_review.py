"""בדיקה ידנית (23/12): קישורים לא ודאיים לרשם (c=fuzzy) ב-registry_name_cache.json של Revach - מדפיס לכל אחד
את השם מהדוח מול השם ברשם (D1: companies / partnerships לפי ח.פ), כדי שהמפקח יכריע ידנית. רק קריאה."""
import json, os, urllib.request

acc, tok, db = (os.environ[k] for k in ("CF_ACCOUNT_ID", "CF_D1_TOKEN", "CF_DATABASE_ID"))
URL = f"https://api.cloudflare.com/client/v4/accounts/{acc}/d1/database/{db}/query"


def q(sql, params):
    req = urllib.request.Request(URL, data=json.dumps({"sql": sql, "params": params}).encode(), method="POST",
                                 headers={"Authorization": f"Bearer {tok}", "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=120) as r:
        return json.loads(r.read().decode())["result"][0]["results"]


cache = json.load(open(os.environ["CACHE"], encoding="utf-8"))
fz = {k: v for k, v in cache.items() if v.get("hp") and v.get("c") == "fuzzy"}
ids = sorted({str(v["hp"]) for v in fz.values()})
names = {}
for tbl in ("companies", "partnerships"):
    for i in range(0, len(ids), 90):
        ch = ids[i:i + 90]
        for r in q(f"SELECT id, name, status FROM {tbl} WHERE id IN ({','.join('?' * len(ch))})", ch):
            names[str(r["id"])] = (r.get("name"), r.get("status"))
print(f"{len(fz)} קישורים לא ודאיים")
for k, v in sorted(fz.items()):
    nm, st = names.get(str(v["hp"]), ("?", "?"))
    print(f"@@ {k} || {nm} || {v['hp']} || {st}")
