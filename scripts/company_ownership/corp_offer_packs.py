#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""corp_offer_packs.py - חבילות לסוכן CORP: דיווחי ת020 (תוצאות הנפקה) שקיימים במאיה רק כ-PDF.
קלט: revach/data/corp_events/t020-pdf-index.json. פלט: wp/corp/offerings/<rid>/ = meta.json, doc.pdf, text.txt, pages/p<N>.png
(לעמודים בלי שכבת טקסט). RIDS (פסיקים) או N (לפי סדר עדיפות: לא נקראו -> הקוד לא הצליח -> נקראו בקוד; מהחדש לישן)."""
import json
import os
import re
import subprocess
import sys
import time

import requests

IDX = "revach/data/corp_events/t020-pdf-index.json"
OUT = "wp/corp/offerings"
SKIP_TITLE = re.compile(r"ביטול|דחיית|דחייה")


def pdf_url(rid):
    n = int(rid)
    b = (n - 1) // 1000 * 1000 + 1
    return f"https://mayafiles.tase.co.il/rpdf/{b}-{b + 999}/P{n}-00.pdf"


def main():
    R = json.load(open(IDX, encoding="utf-8"))["reports"]
    done = set(os.listdir(OUT)) if os.path.isdir(OUT) else set()
    rids = [x.strip() for x in (os.environ.get("RIDS") or "").split(",") if x.strip()]
    if not rids:
        def pri(r):
            c = r.get("code") or {}
            return (0 if not c and not r.get("ai") else 1 if c.get("review") else 2 if not r.get("ai") else 3)
        cand = [r for k, r in R.items() if k not in done and not r.get("err")]
        cand.sort(key=lambda r: (pri(r), -int(r["meta"]["id"])))
        rids = [str(r["meta"]["id"]) for r in cand[:int(os.environ.get("N") or 20)]]
    s = requests.Session()
    s.headers["User-Agent"] = "Mozilla/5.0 (compatible; revach-packs)"
    ok = 0
    for rid in rids:
        m = R[rid]["meta"]
        d = os.path.join(OUT, rid)
        try:
            r = s.get(pdf_url(rid), timeout=60)
            r.raise_for_status()
            if not r.content.startswith(b"%PDF"):
                raise RuntimeError("not a PDF")
        except Exception as e:
            print(f"PACK {rid}: נכשל {type(e).__name__}: {e}"[:200])
            continue
        os.makedirs(os.path.join(d, "pages"), exist_ok=True)
        open(os.path.join(d, "doc.pdf"), "wb").write(r.content)
        subprocess.run(["pdftotext", "-layout", os.path.join(d, "doc.pdf"), os.path.join(d, "text.txt")], check=False)
        txt = open(os.path.join(d, "text.txt"), encoding="utf-8", errors="ignore").read() if os.path.exists(os.path.join(d, "text.txt")) else ""
        pages = txt.split("\f")
        img = []
        for i, p in enumerate(pages, 1):
            if len(re.sub(r"\s", "", p)) < 40 and i <= 30:
                subprocess.run(["pdftoppm", "-r", "150", "-png", "-f", str(i), "-l", str(i), "-singlefile",
                                os.path.join(d, "doc.pdf"), os.path.join(d, "pages", f"p{i}")], check=False)
                if os.path.exists(os.path.join(d, "pages", f"p{i}.png")):
                    img.append(i)
        if not img:
            os.rmdir(os.path.join(d, "pages"))
        meta = {"report_id": rid, "kind": "offerings", "company": m.get("companyName"), "companyId": m.get("companyId"),
                "title": m.get("title"), "publish_date": (m.get("publishDate") or "")[:10],
                "maya_url": f"https://maya.tase.co.il/reports/details/{rid}", "pdf_url": pdf_url(rid),
                "pages": len([p for p in pages if p.strip()]) or None, "image_pages": img}
        json.dump(meta, open(os.path.join(d, "meta.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        ok += 1
        print(f"PACK {rid}: {m.get('companyName')} - {len(pages)} עמ', תמונות {img}")
        time.sleep(0.5)
    print(f"CORP-PACKS: נבנו {ok} מתוך {len(rids)}")


if __name__ == "__main__":
    sys.exit(main())
