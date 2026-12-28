#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""sup_fetch.py - כלי מחקר למפקח: דיווחי מאיה לבירור שאלות פתוחות (בלי AI, רק הורדה).

SPEC (פסיקים):
  list:<companyId>:<YYYY-MM-DD>:<YYYY-MM-DD>[:<regex על הכותרת>]  - רשימת דיווחי החברה בטווח -> sup/list-<cid>.txt
  <rid>                       - כל קובצי ה-PDF של הדיווח (P<rid>-00..09): טקסט מלא (gz)
  <rid>-<k>:<p>[+<p>...]      - קובץ k: גם התמונות המוטבעות בעמודים האלה ברזולוציה המקורית + רינדור 300dpi
פלט: wp/sup/<rid>/ (ענף work-packs)."""
import gzip
import os
import re
import subprocess
import sys
import time
from datetime import datetime, timedelta

import requests

sys.path.insert(0, "revach/scripts/company_ownership")
import t077_core as C         # noqa: E402

OUT = "wp/sup"


def pdf_url(rid, k=0):
    n = int(rid)
    b = (n - 1) // 1000 * 1000 + 1
    return f"https://mayafiles.tase.co.il/rpdf/{b}-{b + 999}/P{n}-{k:02d}.pdf"


def list_reports(cid, d1, d2, rx):
    s = C.new_session()
    a = datetime.fromisoformat(d1)
    end = datetime.fromisoformat(d2)
    rows = []
    while a < end:
        b = min(a + timedelta(days=30), end)
        for off in range(0, 400, 20):
            page = None
            for t in range(3):
                try:
                    page, s = C.fetch_feed_page(s, a.strftime("%Y-%m-%dT00:00:00.000Z"), b.strftime("%Y-%m-%dT23:59:59.000Z"),
                                                off, 20, form_id=None, company_id=int(cid))
                    break
                except Exception as e:
                    print(f"   feed {cid} {a.date()}: {type(e).__name__}")
                    time.sleep(4 * (t + 1))
            for x in page or []:
                att = ";".join(f"{y.get('fileType')}:{y.get('url')}" for y in (x.get("attachments") or []))
                t = x.get("title") or ""
                if not rx or re.search(rx, t):
                    rows.append(f"{x.get('id')}\t{(x.get('publishDate') or '')[:10]}\t{x.get('formId')}\t{t}\t{att}")
            if not page or len(page) < 20:
                break
            time.sleep(0.4)
        a = b + timedelta(days=1)
    rows = list(dict.fromkeys(rows))
    os.makedirs(OUT, exist_ok=True)
    open(os.path.join(OUT, f"list-{cid}.txt"), "w", encoding="utf-8").write("\n".join(rows) + "\n")
    print(f"SUP list {cid}: {len(rows)}")
    for r in rows:
        print("  ", r[:220])


def fetch(h, rid, k, pages):
    dd = os.path.join(OUT, rid)
    os.makedirs(dd, exist_ok=True)
    r = h.get(pdf_url(rid, k), timeout=120)
    if not (r.ok and r.content.startswith(b"%PDF")):
        return False
    pp = os.path.join(dd, f"{k}.pdf")
    open(pp, "wb").write(r.content)
    txt = subprocess.run(["pdftotext", "-layout", pp, "-"], capture_output=True).stdout
    with gzip.open(os.path.join(dd, f"{k}.txt.gz"), "wb") as f:
        f.write(txt)
    info = subprocess.run(["pdfinfo", pp], capture_output=True, text=True).stdout
    npg = re.search(r"Pages:\s*(\d+)", info)
    print(f"SUP {rid}-{k}: {len(r.content)//1024}KB, {npg.group(1) if npg else '?'} pages")
    for p in pages:
        lst = subprocess.run(["pdfimages", "-list", "-f", str(p), "-l", str(p), pp], capture_output=True, text=True).stdout
        open(os.path.join(dd, f"{k}_p{p}_images.txt"), "w").write(lst)
        subprocess.run(["pdfimages", "-png", "-f", str(p), "-l", str(p), pp, os.path.join(dd, f"{k}_p{p}_img")], check=False)
        subprocess.run(["pdftoppm", "-r", "300", "-png", "-f", str(p), "-l", str(p), "-singlefile", pp,
                        os.path.join(dd, f"{k}_p{p}_r300")], check=False)
        print(f"   p{p}: {len([x for x in os.listdir(dd) if x.startswith(f'{k}_p{p}_img')])} images")
    os.remove(pp)
    return True


def fetch_html(s, rid):
    """h<rid> - דיווח HTML (למשל ת077 החזקות בעלי עניין) -> טקסט נקי, שורה לכל תא/שורה."""
    import html as H
    n = int(rid)
    b = (n - 1) // 1000 * 1000 + 1
    raw = C.fetch_report_html(s, f"rhtm/{b}-{b + 999}/H{n}.htm")
    if isinstance(raw, bytes):
        enc = "cp1255" if re.search(rb"charset=[\"']?(windows-1255|iso-8859-8)", raw[:3000], re.I) else "utf-8"
        t = raw.decode(enc, "ignore")
    else:
        t = raw
    t = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", t)
    t = re.sub(r"(?i)<\s*(br|/tr|/p|/div|/td|/th)[^>]*>", "\n", t)
    t = H.unescape(re.sub(r"<[^>]+>", " ", t))
    lines = [re.sub(r"[ \t\xa0]+", " ", x).strip() for x in t.splitlines()]
    lines = [x for x in lines if x]
    dd = os.path.join(OUT, rid)
    os.makedirs(dd, exist_ok=True)
    open(os.path.join(dd, "h.txt"), "w", encoding="utf-8").write("\n".join(lines))
    print(f"SUP h{rid}: {len(lines)} lines")


def main():
    h = requests.Session()
    h.headers["User-Agent"] = "Mozilla/5.0 (compatible; revach-packs)"
    for part in [x.strip() for x in os.environ.get("SPEC", "").split(",") if x.strip()]:
        if part.startswith("list:"):
            bits = part.split(":", 4)
            list_reports(bits[1], bits[2], bits[3], bits[4] if len(bits) > 4 else "")
            continue
        if part.startswith("url="):     # url=<name>=<https://...> - תשובה מלאה (רשמי חברות ציבוריים וכד') -> sup/url/<name>
            _, nm, u = part.split("=", 2)
            os.makedirs(os.path.join(OUT, "url"), exist_ok=True)
            try:
                r = h.get(u.replace("%2C", ","), timeout=60)
                open(os.path.join(OUT, "url", nm), "wb").write(r.content)
                print(f"SUP url {nm}: {r.status_code} {len(r.content)}B")
            except Exception as e:
                print(f"SUP url {nm}: {type(e).__name__}")
            continue
        if part.startswith("h"):
            try:
                fetch_html(C.new_session(), part[1:])
            except Exception as e:
                print(f"SUP {part}: {type(e).__name__} {e}"[:200])
            continue
        m = re.match(r"^(\d+)(?:-(\d+))?(?::([\d+]+))?$", part)
        if not m:
            print(f"SUP bad spec: {part}")
            continue
        rid, k, pages = m.group(1), m.group(2), [int(x) for x in (m.group(3) or "").split("+") if x]
        if k is not None:
            if not fetch(h, rid, int(k), pages):
                print(f"SUP {rid}-{k}: no PDF")
            continue
        miss = 0
        for kk in range(10):
            if fetch(h, rid, kk, []):
                miss = 0
            else:
                miss += 1
                if miss >= 2 and kk >= 1:
                    break


if __name__ == "__main__":
    main()
