# Playwright: פותח את אתר רשומות ואז את קישור ההורדה (resolver) באותו דפדפן - האם מתקבלת הפניה ל-PDF
from playwright.sync_api import sync_playwright
P = "https://api.justice.gov.il/reshumot/resolver?path=akn%2Fil%2FofficialGazette%2FpublicNotices%2F13408%2Fheb%402025-04-30&download=true"
with sync_playwright() as pw:
    b = pw.chromium.launch()
    ctx = b.new_context(locale="he-IL", accept_downloads=True)
    pg = ctx.new_page()
    pg.goto("https://reshumot.justice.gov.il/home", wait_until="networkidle", timeout=90000)
    print("cookies", [(c["domain"], c["name"]) for c in ctx.cookies()])
    import json, urllib.parse
    notices = json.load(open("data/reshumot/notices.json", encoding="utf-8"))["notices"]
    files = [P] + ["https://api.justice.gov.il/reshumot/resolver?path=" + urllib.parse.quote(n["file"].lstrip("/")) + "&download=true"
                   for n in notices if n["type"] == "merger"][:3] + \
        ["https://api.justice.gov.il/reshumot/resolver?path=" + urllib.parse.quote(n["file"].lstrip("/")) + "&download=true"
         for n in notices if n["type"] == "merger" and n["date"] < "2025-06-01"][:3]
    for u in files:
        r = ctx.request.get(u, headers={"Referer": "https://reshumot.justice.gov.il/"}, max_redirects=0)
        print("request.get", u[-70:], r.status, r.headers.get("location", "")[:110], r.body()[:50])
    try:
        with pg.expect_download(timeout=60000) as dl:
            pg.evaluate(f"window.location.href = {P!r}")
        d = dl.value
        path = d.path()
        import os
        print("DOWNLOAD", d.suggested_filename, os.path.getsize(path), d.url[:150])
    except Exception as e:
        print("download", e)
        print("page url", pg.url[:200])
    b.close()
