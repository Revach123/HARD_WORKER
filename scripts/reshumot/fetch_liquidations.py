# -*- coding: utf-8 -*-
"""
fetch_liquidations.py - הודעות פירוק מרצון "מקובצות" (כותרת בלי שם חברה: "...של שלוש חברות") - הורדת החוברת ופענוח
שמות החברות ומספרי הרשם (ח"פ) מגוף ההודעות. לציר הזמן של החברות ולתיקון העץ.

ההורדה כמו fetch_mergers.py (Playwright, resolver עם %2F -> PDF ב-S3 -> pdftotext).
פלט: data/reshumot/liquidations.json - {"updated", "issues_done", "items": [{name, hp, type, date, issue}]}
  type: liquidation (החלטה על פירוק / מינוי מפרק) | liquidation_final (כינוס אסיפה סופית / סיום פירוק)
"""
import json
import os
import re
import sys
import urllib.parse
import urllib.request
from datetime import datetime, timezone

from fetch_mergers import RES, pdf_text, clean

NOTICES = "data/reshumot/notices.json"
OUT = "data/reshumot/liquidations.json"
PAIR_UNUSED = re.compile(r'([^\n()]{2,90}?(?:בע"?מ|בע״מ|ש\.מ\.?|\bLtd\.?|\bLimited\b))\s*\n?\s*\(?\s*(?:ח[."״]?\s*פ[."״]?|מס[\'׳]?\s*(?:ה)?חברה|מספר\s+חברה)\s*:?\s*'
                  r'((?:5\d|\d{2})[\s-]?\d{3}[\s-]?\d{3}[\s-]?\d?)', re.I)


HP_RX = re.compile(r'ח[."״]?\s*פ[."״]?\s*\)?\s*:?\s*\(?\s*(5\d[\s-]?\d{6}[\s-]?\d)(?!\d)')
ROW = re.compile(r"(?<!\d)(5\d{8})\s{2,}(\S.{1,90}?)\s*$", re.M)          # שורת טבלה: ח"פ ואחריו שם החברה (RTL)
HEAD_FINAL = re.compile(r"אסיפה\s+סופית|אסיפות\s+סופיות|סיום\s+(?:הליכי?\s+)?(?:ה)?פירוק")
HEAD_LIQ = re.compile(r"פירוק\s+מרצון|מינוי\s+מפרק|לפרק\s+את\s+החברה")
NAME_END = re.compile(r'(?:בע"?מ|בע״מ|ש\.מ\.?|\bLtd\.?|\bLimited\b|\(חל"?צ\))\s*$')


def classify(after):
    """הסוג לפי הכותרת הראשונה שמופיעה אחרי שם החברה (לא הכותרת של ההודעה הבאה)"""
    f, l = HEAD_FINAL.search(after), HEAD_LIQ.search(after)
    if f and (not l or f.start() <= l.start()):
        return "liquidation_final"
    return "liquidation" if l else None


def parse(text, issue, date):
    text = re.sub(r"[\u200e\u200f\u202a-\u202e]", "", text)
    out, seen = [], set()

    def add(name, hp, typ):
        name = clean(re.sub(r"\s{2,}.*$", "", name.strip()))
        if typ and len(hp) == 9 and len(name) >= 3 and (hp, typ) not in seen and re.search(r"[א-תA-Za-z]{2}", name):
            seen.add((hp, typ))
            out.append({"name": name, "hp": hp, "type": typ, "date": date, "issue": issue})
    # 1. טבלאות ("הודעה על כינוס אסיפה סופית..." - ח"פ | שם החברה): הסוג לפי הכותרת האחרונה שמעל השורה
    for m in ROW.finditer(text):
        head = text[max(0, m.start() - 4000): m.start()]
        hs = [(x.start(), "liquidation_final") for x in HEAD_FINAL.finditer(head)] + [(x.start(), "liquidation") for x in HEAD_LIQ.finditer(head)]
        if hs:
            add(m.group(2), m.group(1), max(hs)[1])
    # 2. הודעות חופשיות: "<שם> בע"מ" ובשורה הבאה "(ח"פ 51-xxxxxx-x)"; הסוג לפי טקסט ההודעה שאחרי
    lines = text.splitlines()
    for i, line in enumerate(lines):
        m = HP_RX.search(line)
        if not m:
            continue
        hp = re.sub(r"\D", "", m.group(1))
        name = None
        for back in (line[:m.start()], lines[i - 1] if i else "", lines[i - 2] if i > 1 else ""):
            cells = [c.strip() for c in re.split(r"\s{2,}", back) if c.strip()]
            cand = [c for c in cells if NAME_END.search(c) or re.search(r'בע"?מ|בע״מ', c)]
            if cand:
                name = re.sub(r"^.*?(?:בפירוק:|החברה:)\s*", "", cand[-1])
                break
        if name:
            add(name, hp, classify("\n".join(lines[i: i + 8])))
    return out


def main():
    from playwright.sync_api import sync_playwright
    nt = json.load(open(NOTICES, encoding="utf-8"))["notices"]
    want = {}
    for n in nt:
        if n["type"] in ("liquidation", "liquidation_final") and not n["companies"] and n.get("file"):
            want.setdefault(n["file"], (n["issue"], n["date"]))
    old = json.load(open(OUT, encoding="utf-8")) if os.path.exists(OUT) else {"issues_done": [], "items": []}
    done = set() if os.environ.get("REPARSE") == "1" else set(old.get("issues_done") or [])
    items = {(x["hp"], x["type"], x["issue"]): x for x in old.get("items") or []}
    todo = sorted((f for f in want if f not in done), key=lambda f: want[f][1], reverse=True)[: int(os.environ.get("LIMIT", "250"))]
    print(f"{len(want)} חוברות עם הודעות פירוק מקובצות, {len(todo)} להורדה")
    with sync_playwright() as pw:
        br = pw.chromium.launch()
        ctx = br.new_context(locale="he-IL")
        pg = ctx.new_page()
        pg.goto("https://reshumot.justice.gov.il/home", wait_until="networkidle", timeout=90000)
        for k, f in enumerate(todo):
            issue, date = want[f]
            try:
                r = ctx.request.get(RES.format(urllib.parse.quote(f.lstrip("/"), safe="")), max_redirects=0, timeout=90000,
                                    headers={"Referer": "https://reshumot.justice.gov.il/"})
                loc = r.headers.get("location")
                if r.status not in (301, 302, 303, 307) or not loc:
                    print(f"  {issue}: resolver {r.status}")
                    continue
                txt = pdf_text(urllib.request.urlopen(loc, timeout=300).read())
                found = parse(txt, issue, date)
                if os.environ.get("DEBUG") and k < 2:
                    t2 = re.sub(r"[\u200e\u200f\u202a-\u202e]", "", txt)
                    i0 = t2.rfind("אסיפה סופית")
                    print("----- SAMPLE", issue, repr(t2[max(0, i0 - 1800): i0 + 1200]))
                for x in found:
                    items[(x["hp"], x["type"], x["issue"])] = x
                done.add(f)
                if k % 10 == 0 or not found:
                    print(f"  [{k + 1}/{len(todo)}] {issue} {date}: {len(found)} חברות", found[:2] if os.environ.get("DEBUG") else "")
            except Exception as e:                       # noqa: BLE001
                print(f"  {issue}: {e}")
        br.close()
    res = sorted(items.values(), key=lambda x: (x["date"], x["hp"]), reverse=True)
    json.dump({"updated": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%MZ"), "issues_done": sorted(done), "items": res},
              open(OUT, "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))
    print(f"liquidations: {len(res)} חברות מ-{len(done)} חוברות")
    return 0


if __name__ == "__main__":
    sys.exit(main())
