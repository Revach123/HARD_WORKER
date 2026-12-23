"""אבחון חד-פעמי לעמודים בלי טקסט: לכל עמוד - אורך הטקסט, תמונות, ריק/לא ריק, האם ייבחר ל-OCR, ומה יצא מה-OCR."""
import os, re, sys, urllib.request
sys.path.insert(0, os.path.dirname(__file__))
import work_pack as w
url, first, last = sys.argv[1], int(sys.argv[2]), int(sys.argv[3])
req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
open("/tmp/d.pdf", "wb").write(urllib.request.urlopen(req, timeout=300).read())
raw = w.pdftotext_pages("/tmp/d.pdf", False)
imgs = w.image_list("/tmp/d.pdf", first, last)
sel = []
for p in range(first, last + 1):
    t = len(re.sub(r"\s", "", raw[p - 1]))
    im = [(a, b) for q, _, a, b in imgs if q == p]
    bl = w.blank_page("/tmp/d.pdf", p) if t < 40 else None
    print(f"p{p}: text {t}, images {im}, blank {bl}")
    if t < 40 and (any(a >= 800 and b >= 800 for a, b in im) or bl is False):
        sel.append(p)
print("selected for OCR:", sel)
for p, txt in sorted(w.ocr_pages("/tmp/d.pdf", sel[:6]).items()):
    print(f"--- OCR p{p}: {len(txt)} chars\n{txt[:400]}")
