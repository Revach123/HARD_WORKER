# הורדת מסמך דרך resolver - כמה צורות בקשה (הדפדפן טוען אותו ב-iframe ומקבל הפניה לקובץ)
import urllib.parse, urllib.request
P = "akn/il/officialGazette/publicNotices/15101/heb@2026-11-04"
U = "https://api.justice.gov.il/reshumot/resolver?path=" + urllib.parse.quote(P)


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


op = urllib.request.build_opener(NoRedirect)
for hdr in ({"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/131.0 Safari/537.36",
             "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8", "Referer": "https://reshumot.justice.gov.il/"},
            {"User-Agent": "Mozilla/5.0", "Accept": "application/pdf"},
            {"User-Agent": "Mozilla/5.0", "Accept": "*/*", "Sec-Fetch-Dest": "iframe", "Sec-Fetch-Mode": "navigate",
             "Referer": "https://reshumot.justice.gov.il/"}):
    for u in (U, U + "&download=true"):
        try:
            r = op.open(urllib.request.Request(u, headers=hdr), timeout=60)
            b = r.read()
            print("STATUS", r.status, r.headers.get("Content-Type"), len(b), r.headers.get("Location"), b[:200])
        except urllib.error.HTTPError as e:
            print("HTTP", e.code, e.headers.get("Location"), e.read()[:200])
        except Exception as e:
            print("ERR", e)
