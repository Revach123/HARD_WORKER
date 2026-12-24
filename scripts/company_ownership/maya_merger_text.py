"""אבחון (קריאה בלבד): דוחות של חברה במאיה סביב תאריך, והשורות שמתארות את כיוון המיזוג.
argv: company_id from(YYYY-MM-DD) to(YYYY-MM-DD). רץ מתוך scripts/company_ownership של Revach (t077_core)."""
import os, re, subprocess, sys, tempfile, time, html
sys.path.insert(0, os.getcwd())
import t077_core as C

cid, d0, d1 = sys.argv[1], sys.argv[2], sys.argv[3]
s = C.new_session()
KW = re.compile(r"תתמזג|התמזג|ימוזג|מוזג|לתוך|נקלט|הקולטת|קולטת|הנעלמת|יחוסל|תחוסל|חברת היעד|חברת בת מתמזגת|חברה שורדת|השורדת|משולש|מיזוג הופכי")
seen = set()
rows = []
for off in range(0, 400, 20):
    try:
        page, s = C.fetch_feed_page(s, d0 + "T21:00:00.000Z", d1 + "T21:00:00.000Z", off, 20, form_id=None, company_id=int(cid))
    except Exception as e:
        print("feed:", e); break
    got = page if isinstance(page, list) else (page or {}).get("reports") or (page or {}).get("data") or []
    if not got:
        break
    rows += got
    time.sleep(0.4)
print(f"reports: {len(rows)}")
if True:
    for r in rows:
        form = r.get("formId")
        if r.get("id") in seen:
            continue
        seen.add(r.get("id"))
        t = r.get("title") or ""
        print(f"\n### {r.get('id')} {form} {(r.get('publishDate') or '')[:10]} {t}")
        if not re.search(r"מיזוג|מזג", t):
            continue
        for a in r.get("attachments") or []:
            url = a.get("url")
            if not url:
                continue
            try:
                b = C.fetch_report_html(s, url)
            except Exception as e:
                print("   fetch fail", e); continue
            if (a.get("fileType") or "").lower() == "pdf" or b[:4] == b"%PDF":
                with tempfile.NamedTemporaryFile(suffix=".pdf") as f:
                    f.write(b); f.flush()
                    txt = subprocess.run(["pdftotext", "-layout", f.name, "-"], capture_output=True, text=True).stdout
            else:
                txt = html.unescape(re.sub(r"<[^>]+>", " ", b.decode("utf-8", "ignore")))
            txt = re.sub(r"[ \t\u00a0]+", " ", txt)
            for line in re.split(r"(?<=[.;:])\s+|\n", txt):
                line = line.strip()
                if KW.search(line) and len(line) > 15:
                    print("   >", line[:400])
            time.sleep(0.4)
        time.sleep(0.4)
