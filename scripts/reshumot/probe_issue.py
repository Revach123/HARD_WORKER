# החוברת המלאה (includePromulgationData) - מבנה, וקישורי המסמכים של כל הודעה
import json, urllib.parse, urllib.request
ID = "/officialGazette/publicNotices/13408"
u = ("https://api.justice.gov.il/reshumot/official-gazette?ID=" + urllib.parse.quote(urllib.parse.quote(ID, safe=""), safe="")
     + "&includePromulgationData=true")
r = urllib.request.urlopen(urllib.request.Request(u, headers={"Accept": "application/json, text/plain, */*", "User-Agent": "Mozilla/5.0",
                                                              "Origin": "https://reshumot.justice.gov.il", "Referer": "https://reshumot.justice.gov.il/"}), timeout=90)
d = json.loads(r.read())
s = json.dumps(d, ensure_ascii=False)
print("SIZE", len(s))
print(s[:6000])
import re
print("URLS", sorted(set(re.findall(r'"(?:[a-zA-Z_]*(?:file|File|url|Url|path|Path|pdf|Pdf|json|Json)[a-zA-Z_]*)"\s*:\s*"([^"]+)"', s)))[:40])
