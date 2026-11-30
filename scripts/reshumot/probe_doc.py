# הורדת מסמך דרך resolver - כמו הדפדפן (ניווט, download=true) - הפניה לקובץ ב-S3
import urllib.parse, urllib.request
H = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0 Safari/537.36",
     "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8", "Upgrade-Insecure-Requests": "1",
     "Referer": "https://reshumot.justice.gov.il/"}
for p in ("akn/il/officialGazette/publicNotices/13408/heb@2025-04-30", "akn/il/officialGazette/publicNotices/15101/heb@2026-11-04"):
    for extra in ("&download=true", ""):
        u = "https://api.justice.gov.il/reshumot/resolver?path=" + urllib.parse.quote(p) + extra
        try:
            r = urllib.request.urlopen(urllib.request.Request(u, headers=H), timeout=120)
            b = r.read()
            print(p, extra, "->", r.status, r.headers.get("Content-Type"), len(b), r.geturl()[:120], b[:60])
        except Exception as e:
            print(p, extra, "ERR", e)
