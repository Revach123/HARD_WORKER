# -*- coding: utf-8 -*-
"""
fetch_mergers.py - הורדת החוברות של ילקוט הפרסומים עם הודעות על מיזוגי חברות (מתוך data/reshumot/notices.json) ופענוח
טבלאות המיזוג: מס' מיזוג, שמות החברות המתמזגות, העיסוק, וסוג ההחלטה (הסכמה / הסכמה בתנאים / התנגדות).

ההורדה: resolver?path=<file>&download=true מחזיר הפניה (302) לקובץ PDF ב-S3 - דרך APIRequestContext של Playwright
(בקשת urllib רגילה מקבלת תשובה ריקה). הטקסט: pdftotext -layout.
פלט: data/reshumot/mergers.json - {"updated", "issues_done": [...], "mergers": [{no, issue, date, decision, companies, text}]}
"""
import json
import os
import re
import subprocess
import sys
import tempfile
import urllib.parse
import urllib.request
from datetime import datetime, timezone

NOTICES = "data/reshumot/notices.json"
OUT = "data/reshumot/mergers.json"
RES = "https://api.justice.gov.il/reshumot/resolver?path={}&download=true"
NO = re.compile(r"(?<!\d)(20\d\d)\s*[-–]\s*(\d{5,6})(?!\d)")
ENT = re.compile(r'[^\n|]{2,90}?(?:בע"?מ|בע״מ|שותפות\s+מוגבלת|ש\.מ\.?(?=\s|$)|\bLtd\.?|\bLimited\b|\bInc\.?|\bLLC\b|\bL\.?P\.?|\bS\.?A\.?|'
                 r'\bS\.?L\.?|\bGmbH\b|\bB\.?V\.?|\bN\.?V\.?|\bPLC\b|\bCorp(?:oration)?\.?|\bAG\b|\bS\.?p\.?A\.?|\bS\.?A\.?S\.?|\bAB\b|\bA/S\b)',
                 re.I)


def pdf_text(b):
    with tempfile.NamedTemporaryFile(suffix=".pdf") as f:
        f.write(b)
        f.flush()
        return subprocess.run(["pdftotext", "-layout", f.name, "-"], capture_output=True, text=True, timeout=180).stdout


def clean(n):
    n = re.sub(r"\s+", " ", n).strip(" ,.;:-–|")
    n = re.sub(r"\s+\.", ".", n)                                  # "ב .לוגיסטיקה" (pdftotext) -> "ב.לוגיסטיקה"
    n = re.sub(r'(?<=[^\s(])(בע"?מ|בע״מ)$', r" \1", n)                # "א.ק.בע"מ" -> "א.ק. בע"מ"
    n = re.sub(r"\(\s*\)\s*(\d{4})", r"(\1)", n)                        # "( )2000" (כיוון כתיבה) -> "(2000)"
    n = re.sub(r"^\d+(?=[א-ת])", "", n)                                    # "5שותפות" - מספר הערת שוליים צמוד
    n = re.sub(r"^(?:החזקה|החזקות|שליטה)\s+ב(?:חברת\s+)?|^(?:ו|ה)?(?:\d+[.)]\s+)", "", n)
    return n.strip()


def partial(n):
    """שם שנחתך בין שורות ("2025בע"מ", ")1983( בע"מ") - חסר את תחילתו"""
    core = re.sub(r'בע"?מ|בע״מ|Ltd\.?|Inc\.?', "", n).strip(" ()")
    return len(re.findall(r"[א-תA-Za-z]", core)) < 3


def parse(text, issue, date):
    text = re.sub(r"[\u200e\u200f\u202a-\u202e]", "", text)
    out = []
    for sec in re.split(r"(?=הודעה\s+על\s+(?:הסכמה\s+ל)?מיזוגי\s+חברות|הודעות\s+על\s+מיזוגי\s+חברות)", text)[1:]:
        sec = re.split(r"\n\s*(?:הודעה|הודעות)\s+(?!על\s+(?:הסכמה\s+ל)?מיזוגי)", sec)[0]
        decision = "conditional" if re.search(r"בתנאים", sec[:600]) else ("objection" if re.search(r"להתנגד", sec[:600]) else "consent")
        ms = list(NO.finditer(sec))
        for i, m in enumerate(ms):
            # מהשורה של מספר המיזוג (כולה - בעמודות RTL השמות לפני המספר) עד השורה של המספר הבא
            line_start = sec.rfind("\n", 0, m.start()) + 1
            end = sec.rfind("\n", 0, ms[i + 1].start()) + 1 if i + 1 < len(ms) else len(sec)
            chunk = sec[line_start: max(end, m.end())]
            names = []
            # טבלה בשלוש עמודות (pdftotext -layout): תאים מופרדים ב-2+ רווחים; שם חברה = תא שמסתיים בצורת התאגדות
            prev_cells = []
            for line in chunk.splitlines():
                cells = [c for c in re.split(r"\s{2,}", line) if c.strip()]
                for cell in cells:
                    cell = NO.sub("", cell)
                    e = ENT.search(cell)
                    if not e:
                        continue
                    n = clean(e.group(0))
                    if partial(n) and prev_cells:       # המשך של השם מהשורה הקודמת (העמודה הצרה של השמות)
                        cand = [c for c in prev_cells if not ENT.search(c) and len(c.strip()) <= 45]
                        if cand:
                            n = clean(cand[-1] + " " + n)
                    if 3 <= len(n) <= 120 and n not in names and not partial(n) and \
                            not re.search(r"לפי\s+חוק|התשמ|ילקוט|עמ'|העיסוק", n):
                        names.append(n)
                prev_cells = cells
            if names:
                out.append({"no": f"{m.group(1)}-{m.group(2)}", "issue": issue, "date": date, "decision": decision,
                            "companies": names[:30], "text": re.sub(r"\s+", " ", chunk)[:1200]})
    return out


def main():
    from playwright.sync_api import sync_playwright
    notices = json.load(open(NOTICES, encoding="utf-8"))["notices"]
    want = {}
    for n in notices:
        if n["type"] == "merger" and n.get("file"):
            want.setdefault(n["file"], (n["issue"], n["date"]))
    old = json.load(open(OUT, encoding="utf-8")) if os.path.exists(OUT) else {"issues_done": [], "mergers": []}
    done = set() if os.environ.get("REPARSE") == "1" else set(old.get("issues_done") or [])
    mergers = {(m["no"], m["issue"]): m for m in old.get("mergers") or []}
    todo = [f for f in want if f not in done][: int(os.environ.get("LIMIT", "400"))]
    print(f"{len(want)} חוברות עם הודעות מיזוג, {len(todo)} להורדה")
    with sync_playwright() as pw:
        # הקשר של דפדפן אמיתי, אחרי פתיחת האתר (בקשה בלי דפדפן מקבלת מ-resolver תשובה ריקה)
        br = pw.chromium.launch()
        ctx = br.new_context(locale="he-IL")
        pg = ctx.new_page()
        pg.goto("https://reshumot.justice.gov.il/home", wait_until="networkidle", timeout=90000)
        req = ctx.request
        for k, f in enumerate(todo):
            issue, date = want[f]
            try:
                r = req.get(RES.format(urllib.parse.quote(f.lstrip("/"), safe="")), max_redirects=0, timeout=90000,
                            headers={"Referer": "https://reshumot.justice.gov.il/"})
                loc = r.headers.get("location")
                if r.status not in (301, 302, 303, 307) or not loc:
                    print(f"  {issue}: resolver {r.status}")
                    continue
                b = urllib.request.urlopen(loc, timeout=180).read()
                found = parse(pdf_text(b), issue, date)
                for m in found:
                    mergers[(m["no"], m["issue"])] = m
                done.add(f)
                print(f"  [{k + 1}/{len(todo)}] {issue} {date}: {len(found)} מיזוגים")
            except Exception as e:                       # noqa: BLE001
                print(f"  {issue}: {e}")
        br.close()
    res = sorted(mergers.values(), key=lambda m: (m["date"], m["no"]), reverse=True)
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    json.dump({"updated": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%MZ"), "issues_done": sorted(done), "mergers": res},
              open(OUT, "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))
    print(f"mergers: {len(res)} מיזוגים מ-{len(done)} חוברות")
    return 0


if __name__ == "__main__":
    sys.exit(main())
