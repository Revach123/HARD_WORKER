# חקירת ה-API של רשומות (api.justice.gov.il/reshumot): מבנה החיפוש, חוברת, ומסמך
import json, sys, urllib.request
API = "https://api.justice.gov.il/reshumot/"
H = {"Content-Type": "application/json", "Accept": "application/json", "Origin": "https://reshumot.justice.gov.il",
     "Referer": "https://reshumot.justice.gov.il/", "User-Agent": "Mozilla/5.0"}


def call(path, body=None):
    req = urllib.request.Request(API + path, data=json.dumps(body).encode() if body is not None else None, headers=H,
                                 method="POST" if body is not None else "GET")
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read())


def show(x, depth=0, maxd=4):
    if depth > maxd:
        return
    if isinstance(x, dict):
        for k, v in list(x.items())[:40]:
            s = json.dumps(v, ensure_ascii=False)
            print("  " * depth + f"{k}: {s[:160]}")
            if isinstance(v, (dict, list)) and len(s) > 160:
                show(v, depth + 1, maxd)
    elif isinstance(x, list) and x:
        print("  " * depth + f"[list {len(x)}] first:")
        show(x[0], depth + 1, maxd)


q = sys.argv[1] if len(sys.argv) > 1 else "הודעה על מיזוגי חברות"
for sic in (False, True):
    body = {"filters": {}, "freeText": q, "searchInContent": sic, "page": 0, "pageSize": 3, "sort": {"_score": "desc"}, "lang": "heb"}
    print(f"===== search searchInContent={sic}")
    try:
        d = call("search/portfolios", body)
        show(d)
    except Exception as e:
        print("ERR", e)
try:
    d = call("search/portfolios", {"filters": {}, "freeText": q, "searchInContent": False, "page": 0, "pageSize": 1,
                                   "sort": {"_score": "desc"}, "lang": "heb"})
    s = json.dumps(d, ensure_ascii=False)
    import re
    ids = re.findall(r'"(?:id|_id|portfolio_c|portfolioId|Id)"\s*:\s*"([^"]+)"', s)[:6]
    print("===== ids", ids)
    for i in ids[:3]:
        for prm in ("portfolio_c", "ID"):
            try:
                g = call(f"official-gazette?{prm}={i}")
                print(f"===== official-gazette {prm}={i}")
                show(g, maxd=3)
                break
            except Exception as e:
                print("ERR", prm, i, e)
except Exception as e:
    print("ERR2", e)
