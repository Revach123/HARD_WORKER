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
# "<שם> בע"מ" ואחריו (בשורה הבאה או באותה שורה) ח"פ / מס' חברה
PAIR = re.compile(r'([^\n()]{2,90}?(?:בע"?מ|בע״מ|ש\.מ\.?|\bLtd\.?|\bLimited\b))\s*\n?\s*\(?\s*(?:ח[."״]?\s*פ[."״]?|מס[\'׳]?\s*(?:ה)?חברה|מספר\s+חברה)\s*:?\s*'
                  r'((?:5\d|\d{2})[\s-]?\d{3}[\s-]?\d{3}[\s-]?\d?)', re.I)


def classify(after):
    if re.search(r"אסיפה\s+סופית|אסיפות\s+סופיות|סיום\s+(?:הליכי?\s+)?(?:ה)?פירוק|דוח\s+(?:ה)?מפרק\s+על\s+(?:ה)?פירוק", after):
        return "liquidation_final"
    if re.search(r"פירוק\s+מרצון|לפרק\s+את\s+החברה|מינוי\s+מפרק|מפרק(?:ת)?\s+(?:ה)?חברה", after):
        return "liquidation"
    return None


def parse(text, issue, date):
    text = re.sub(r"[‎‏‪-‮]", "", text)
    out, seen = [], set()
    for m in PAIR.finditer(text):
        name = clean(m.group(1))
        hp = re.sub(r"\D", "", m.group(2))
        if len(hp) < 8 or (name, hp) in seen:
            continue
        typ = classify(text[m.end(): m.end() + 700])
        if not typ:
            continue
        seen.add((name, hp))
        out.append({"name": name, "hp": hp, "type": typ, "date": date, "issue": issue})
    return out


def main():
    from playwright.sync_api import sync_playwright
    nt = json.load(open(NOTICES, encoding="utf-8"))["notices"]
    want = {}
    for n in nt:
        if n["type"] in ("liquidation", "liquidation_final") and not n["companies"] and n.get("file"):
            want.setdefault(n["file"], (n["issue"], n["date"]))
    old = json.load(open(OUT, encoding="utf-8")) if os.path.exists(OUT) else {"issues_done": [], "items": []}
    done = set(old.get("issues_done") or [])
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
