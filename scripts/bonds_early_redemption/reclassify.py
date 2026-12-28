"""תיקון סיווג מתוך הקטעים השמורים (בלי לגשת למאיה): איסור = רק משפט מפורש שהמנפיק לא רשאי, בלי מגבלת זמן/סכום."""
import json
import os
import re
import sys
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from check import OUT, save  # noqa: E402

BAN = (r"(?:החברה|הבנק)? ?לא (?:תהא|תהיה|יהיה|תוכל|יוכל)(?: ה(?:חברה|בנק))?(?: רשאית?| זכאית?)? (?:ל(?:בצע|עשות|פרוע|פדות))"
       r"[^.]{0,80}?(?:פדיון|פרעון|פירעון) מוקדם")
LIMIT = r"^.{0,90}?(?:לפני|אלא|פחות|נמוך|סכום|שיעור|חלקי|הימים|ימים|בתקופה|עד (?:למועד|תום)|במועד)"


def ban(text):
    """'own' (איסור "ביוזמתה") / 'absolute' / 'limited' / None"""
    found = None
    for m in re.finditer(BAN, text):
        after = text[m.end():m.end() + 100]
        if re.search(r"^.{0,60}?ביוזמת[הו]", after):
            return "own"
        if "בכל מקרה" in text[max(0, m.start() - 40):m.end()] or not re.search(LIMIT, after):
            found = "absolute"
        else:
            found = found or "limited"
    return found


results = json.load(open(os.path.join(OUT, "results.json"), encoding="utf-8"))
changed = Counter()
for r in results["results"].values():
    snips, company = r.get("snippets", {}), r.get("company")
    text = " ".join(snips.values())
    found = ban(text)
    if company in ("unclear", "not_found") and found == "own":
        r["company"] = "no"
    elif company == "unclear" and found != "absolute":
        r["company"] = "yes"
    elif company == "not_found" and re.search(r"(?:השותפות|הבנק) (?:תהא|תהיה|יהיה) רשאית?", text):
        r["company"] = "yes"
    if r.get("company") != company:
        changed[f"{company}->{r['company']}"] += 1
save(results["results"], results["errors"])
print(dict(changed))
