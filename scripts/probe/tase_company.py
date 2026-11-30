# בדיקה: האם פרופיל החברה / נייר הערך ב-api.tase.co.il כולל תאריך רישום למסחר (לציר הזמן: "הפכה לציבורית")
import json, re, sys, urllib.request
H = {"accept": "application/json", "content-type": "application/json", "accept-language": "he-IL",
     "referer": "https://market.tase.co.il/", "User-Agent": "Mozilla/5.0"}
cid = (sys.argv[1] if len(sys.argv) > 1 else "746").replace("tase:", "")
for u in [f"https://api.tase.co.il/api/company/companydetails?companyId={cid.zfill(6)}&lang=0",
          f"https://api.tase.co.il/api/company/companydetails?companyId={cid}&lang=0",
          f"https://api.tase.co.il/api/company/securitydata?securityId={cid}016&lang=0",
          f"https://api.tase.co.il/api/company/securitydata?securityId={cid.zfill(6)}16&lang=0",
          f"https://api.tase.co.il/api/company/companysecurities?companyId={cid.zfill(6)}&lang=0"]:
    try:
        r = urllib.request.urlopen(urllib.request.Request(u, headers=H), timeout=40)
        s = r.read().decode("utf-8", "replace")
        print("====", u, r.status, len(s))
        print(s[:1500])
        print("DATES", sorted(set(re.findall(r'"([A-Za-z]*(?:Date|date|Listing|listing|Year|year)[A-Za-z]*)"\s*:\s*("?[^,}]{0,30})', s)))[:30])
    except Exception as e:
        print("====", u, "ERR", e)
