# -*- coding: utf-8 -*-
"""
index_notices.py - אינדקס ההודעות על חברות ברשומות (ילקוט הפרסומים), דרך ה-API של רשומות (api.justice.gov.il/reshumot).

החיפוש מחזיר חוברות, ולכל חוברת תוכן עניינים (tableOfContent): כותרת כל הודעה ועמוד. כותרות של הודעות על חברות כוללות לרוב
את שמות החברות ("הודעה על מיזוגי חברות - כלל חברה לביטוח, כלל פנסיה וגמל"; "...סיום הליך פירוק מרצון - מוסך דיזל הר טוב בע"מ").
פלט: data/reshumot/notices.json - {"updated", "notices": [{key, type, title, companies, issue, date, page, work, file}]} (מצטבר).
החיפוש מוגבל ל-500 תוצאות לשאילתה - לכן שאילתה לכל סוג הודעה, ובסוגים הגדולים גם לפי שנה עברית.
"""
import json
import os
import re
import sys
import time
import urllib.request
from datetime import datetime, timezone

API = "https://api.justice.gov.il/reshumot/"
H = {"Content-Type": "application/json", "Accept": "application/json", "Origin": "https://reshumot.justice.gov.il",
     "Referer": "https://reshumot.justice.gov.il/", "User-Agent": "Mozilla/5.0"}
OUT = "data/reshumot/notices.json"

TYPES = [  # (סוג, ביטוי לחיפוש, ביטוי לזיהוי כותרת בתוכן העניינים)
    ("merger", "הודעה על מיזוגי חברות", r"מיזוג(?:י)?\s+חברות"),
    ("merger", "הסכמה למיזוגי חברות", r"מיזוג(?:י)?\s+חברות"),
    ("liquidation_final", "סיום הליך פירוק מרצון", r"סיום\s+(?:הליך\s+)?(?:ה)?פירוק|אסיפה\s+סופית"),
    ("liquidation", "פירוק מרצון", r"פירוק\s+מרצון|החלטה\s+על\s+פירוק|מינוי\s+מפרק"),
    ("public_to_private", "הפיכת חברה ציבורית לחברה פרטית", r"הפיכ(?:ת|ה)\s+.{0,40}ציבורי.{0,15}פרטי"),
    ("name_change", "שינוי שם חברה", r"שינוי\s+(?:ה)?שם"),
    ("arrangement", "הסדר בין חברה לנושיה", r"הסדר|פשרה"),
]


def call(body):
    for i in range(4):
        try:
            req = urllib.request.Request(API + "search/portfolios", data=json.dumps(body).encode(), headers=H, method="POST")
            with urllib.request.urlopen(req, timeout=90) as r:
                d = json.loads(r.read())
            time.sleep(0.4)
            return d
        except Exception as e:                  # noqa: BLE001
            print("  retry", i, e)
            time.sleep(5 * (i + 1))
    return {}


def companies(title):
    parts_ = re.split(r"\s[-–]\s", title, maxsplit=1)
    rest = parts_[1] if len(parts_) > 1 else ""
    if not rest:     # "...סיום פירוק מרצון של X בע"מ" / "...שינוי שם X בע"מ" - השם אחרי "של" / "שם" (בלי מקף)
        # רק "פירוק מרצון של X" / "שינוי שם X" - לא "של" בתוך שם ("חברה לרישומים של הבנק הבינלאומי" היא חברה אחרת מהבנק)
        m = re.search(r"(?:(?:מרצון|פירוק|פירוקה)\s+של|שינוי\s+(?:ה)?שם(?:\s+(?:ה)?חברה)?|בשם)\s+(.+?)$", title)
        rest = m.group(1) if m and not re.match(r"(?:שלוש|שתי|ארבע|חמש|\d+)\s+חברות|חברות\b", m.group(1)) else ""
    if not rest or re.search(r"החלטות\s+הממונה|בעניין\s+\d+\s+מיזוגים", rest):
        return []
    rest = re.sub(r"\s+ב(?:הודעה|ילקוט|רשומות)\b.*$", "", rest)       # "...X בע"מ בהודעה על שינוי שם" -> X בע"מ
    parts = re.split(r",\s*", rest)      # רק פסיק - "כלל פנסיה וגמל" (ו' בתוך שם); ה-ו' האחרונה נשארת בפריט האחרון
    return [p.strip(" .") for p in parts if len(p.strip()) >= 2][:20]


def main():
    old = json.load(open(OUT, encoding="utf-8")) if os.path.exists(OUT) else {"notices": []}
    have = {n["key"]: n for n in old.get("notices") or []}
    full = os.environ.get("FULL") == "1" or not have
    n_new = 0
    for typ, q, rx in TYPES:
        page, seen_old = 0, 0
        while page < 10:
            d = call({"filters": {}, "freeText": q, "searchInContent": False, "page": page, "pageSize": 50,
                      "sort": {"publishDate": "desc"}, "lang": "heb"})
            ps = d.get("portfolios") or []
            if page == 0:
                print(f"{typ} '{q}': total {d.get('total')}")
            if not ps:
                break
            fresh_in_page = 0
            for p in ps:
                data = p.get("data") or {}
                heb = (data.get("languages") or {}).get("heb") or {}
                for t in heb.get("tableOfContent") or []:
                    title = (t.get("publicationName") or "").strip()
                    if not re.search(rx, title):
                        continue
                    key = f"{data.get('magazineNumber')}|{t.get('legislativeWorkActivity_c') or title}"
                    if key in have and not os.environ.get("REFRESH"):
                        continue
                    # הסוג לפי הכותרת (לא לפי השאילתה): סיום פירוק / אסיפה סופית גוברים על "פירוק מרצון"
                    t_ = "liquidation_final" if re.search(r"סיום\s+(?:הליכי?\s+)?(?:ה)?פירוק|אסיפה\s+סופית|אסיפות\s+סופיות", title) else typ
                    have[key] = {"key": key, "type": t_, "title": title, "companies": companies(title),
                                 "issue": data.get("magazineNumber"), "series": data.get("seriesShortName"),
                                 "date": (data.get("publishDate") or "")[:10], "page": t.get("pageNumber"),
                                 "work": t.get("legislativeWork_c"), "activity": t.get("legislativeWorkActivity_c"),
                                 "file": heb.get("file"), "portfolio": data.get("portfolio_c")}
                    n_new += 1
                    fresh_in_page += 1
            if not full and fresh_in_page == 0:
                seen_old += 1
                if seen_old >= 2:
                    break
            page += 1
    notices = sorted(have.values(), key=lambda n: (n["date"], n["key"]), reverse=True)
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    json.dump({"updated": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%MZ"), "notices": notices},
              open(OUT, "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))
    from collections import Counter
    print(f"reshumot: {len(notices)} הודעות ({n_new} חדשות)", dict(Counter(n["type"] for n in notices)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
