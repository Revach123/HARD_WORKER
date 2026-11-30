# Playwright על אתר רשומות (לא חסום): פותח חוברת / הודעה ותופס את הבקשות שטוענות את המסמך
import json, re
from playwright.sync_api import sync_playwright

PAGES = ["https://reshumot.justice.gov.il/home",
         "https://reshumot.justice.gov.il/akn/il/officialGazette/publicNotices/15101/heb@2026-11-04"]
with sync_playwright() as pw:
    b = pw.chromium.launch()
    pg = b.new_page(locale="he-IL")
    seen = []
    pg.on("response", lambda r: seen.append((r.request.method, r.status, r.headers.get("content-type", ""), r.url)))
    for u in PAGES:
        seen.clear()
        print("=====", u)
        try:
            pg.goto(u, wait_until="networkidle", timeout=90000)
        except Exception as e:
            print("goto", e)
        pg.wait_for_timeout(6000)
        for m, s, ct, url in seen:
            if not re.search(r"\.(js|css|woff2?|svg|png|ico)(\?|$)|google|elastic-cloud|assets/", url):
                print(m, s, ct[:40], url[:300])
        print("FRAMES", [f.url[:300] for f in pg.frames])
        txt = pg.inner_text("body")[:1500].replace("\n", " | ")
        print("TEXT", txt)
    # חיפוש באתר והקלקה על תוצאה ראשונה
    seen.clear()
    print("===== search click")
    try:
        pg.goto("https://reshumot.justice.gov.il/home", wait_until="networkidle", timeout=90000)
        box = pg.locator("input").first
        box.fill("הודעה על מיזוגי חברות"); box.press("Enter")
        pg.wait_for_timeout(8000)
        links = pg.locator("a").evaluate_all("els => els.map(e => [e.innerText.trim().slice(0,80), e.href]).filter(x => x[1] && x[0])")
        print("LINKS", json.dumps(links[:40], ensure_ascii=False))
        cand = [l for l in links if "מיזוג" in l[0]]
        if cand:
            seen.clear()
            pg.goto(cand[0][1], wait_until="networkidle", timeout=90000)
            pg.wait_for_timeout(8000)
            for m, s, ct, url in seen:
                if not re.search(r"\.(js|css|woff2?|svg|png|ico)(\?|$)|google|elastic-cloud|assets/", url):
                    print(m, s, ct[:40], url[:300])
            print("FRAMES", [f.url[:300] for f in pg.frames])
    except Exception as e:
        print("search", e)
    b.close()
