"""
report_selector.py

שלב 1 בתוכנית העבודה: לכל חברה, מוצא את דוח ה"סיכום" האחרון (שנתי/20-F)
כבסיס, ואת כל דוחות ה"שינויים" (רבעוניים/מיידיים) שפורסמו אחריו.

לא שולח כלום ל-Gemini בשלב הזה - רק בונה את התוכנית: אילו PDFs לעבד
ובאיזה תפקיד (בסיס מלא / דלתא).

הרצה:
    python report_selector.py --from-date 2024-01-01 --to-date 2026-08-24 \
        --out selection_plan.json
"""

import argparse
import os
import re
import json
from collections import defaultdict
from datetime import date, datetime, timedelta

import maya_reports_client as mrc

# קודים מאושרים על ידי אריה (לא ניחוש):
SNAPSHOT_EVENT_IDS = [101, 103]      # דוח שנתי, 20-F - כולל את כל רשימת ההחזקות
CHANGE_EVENT_IDS = [104, 105, 106]   # בפועל: דוחות רבעוניים / חצי שנתיים, מצגות והודעות על מועד פרסום (בלי דיווחים מיידיים)
# דיווחים מיידיים על אירוע בהחזקות (טופס ת053 ודומיו) - לפי סריקת הקטגוריות במאיה (maya_event_probe.py, 27/11):
# 201 דיווח מיידי כללי ("הושלמה עסקת מכירת מניות"), 203 מיזוג / הצעת רכש, 211 ו-219 העברת שליטה במיזוג / מכירה,
# 223 הליכים / מכירת נכסים, 230 פירוק, 322 ("הבנות לרכישת קבוצת חברות"). הקטגוריות מעורבות - רק כותרת על אירוע בהחזקות נכנסת
IMMEDIATE_EVENT_IDS = [201, 203, 211, 219, 223, 230, 322]
IMM_HOLD = re.compile(r"(?:רכישת|מכירת|מימוש|העברת)\s+(?:כל\s+)?(?:ה)?(?:מניות|שליטה|השליטה|חברה|חב'|חברת|חברות|פעילות|קבוצת|קב'|החזק|זכויות|אחזק|השקע)|"
                      r"מיזוג|השלמת\s+(?:ה)?עסק|הושלמה\s+(?:ה)?עסק|הקמת\s+(?:חברה|חב'|שותפות|מיזם)|פירוק|חיסול|הצעת\s+רכש|"
                      r"חברה\s+בת|חב'\s+בת|חברת\s+בת|חברה\s+מוחזקת|הבנות\s+לרכישת|acquisit|merger|divest", re.I)
IMM_SKIP = re.compile(r"רכישה\s*/?\s*מכירה\s+עצמית|רכישה\s+עצמית|רכישת\s+פוליס|FORM\s*4|בעלי\s+עניין|ב\"ע|זימון\s+אסיפ|תוצאות\s+אסיפ|"
                      r"אסיפת\s+(?:ה)?אג|מועד\s+פרסום|מצגת|תביעה|ייצוגית|אופצי|תשקיף|החזר(?:י)?\s+מכס|רישיון|רשיון|"
                      r"מחזיקי\s+(?:ה)?(?:אג|אגרות)|אגרות\s+(?:ה)?חוב|אג\"ח|הלוואות|אשראי", re.I)


def _parse_publish_date(s: str) -> datetime:
    # publishDate מגיע כמו "2026-08-21T09:47:01.833" - בלי אזור זמן.
    return datetime.fromisoformat(s)


AMEND = re.compile(r"תיקון|מתוקן|amend", re.I)


def _title_score(title: str) -> int:
    """ציון התאמה לכותרת "דוח תקופתי אמיתי" - גבוה יותר = סביר יותר
    שזה הדוח המלא, לא מצגת/תקציר. מבוסס על כותרות אמיתיות שראינו
    בפועל (עברית: "דוח תקופתי ושנתי לשנת X"; אנגלית: "20-F"/"10-K"/
    "Annual Report"), לא ניחוש."""

    t = title or ""
    if "מצגת" in t:
        return -10  # אף פעם לא הדוח האמיתי - ראינו זאת מאומת (תפרון, אלקו)
    if re.search(r"translat|תרגום|מתורגם", t, re.I):
        return -5   # תרגום חלקי של הדוח (או.פי.סי: "Unofficial English translation of certain sections ... Annual Report")
    if "דוח תקופתי" in t and "ושנתי" in t:
        # "תיקון דוח" - לרוב רק העמודים שתוקנו (אב-גד: 3 עמודים). הדוח המקורי נשאר המקור, והתיקון מצורף אליו
        # כקובץ נוסף (amendments - ר' build_snapshot_index)
        return 9 if AMEND.search(t) else 10
    if re.search(r"מודיע|זמין באתר|\b6[- ]?K\b", t, re.I):
        return 3    # הודעה על הגשה ל-SEC (אלביט, נובה) - רק כשאין את הטופס עצמו
    if re.search(r"\b(?:20|10)[- ]?[FK]\b|\bF[- ]?20\b", t, re.I) or "Annual Report" in t:
        return 10   # גם "20F" / "F20" בלי מקף (14 חברות)
    if "דוח תקופתי" in t:
        return 5
    return 0  # לא ידוע - לא פוסל, רק לא מועדף


def _pdf_total(r: dict) -> int:
    """סך גודל כל קובצי ה-PDF בדיווח (הקובץ הגדול לבדו מטעה: באפריקה תעשיות הגדול בשני הדיווחים הוא אותו נספח הערכת שווי)."""
    return sum(a.get("fileSize") or 0 for a in r.get("attachments") or [] if str(a.get("fileType") or "").startswith("pdf"))


def build_snapshot_index(from_date: date, to_date: date) -> dict:
    """מחזיר {companyId: {"company_name", "report_id", "publish_date", "pdf_url", "extra_pdfs"}}
    - לכל חברה, בוחר את הדוח הנכון מבין כמה מועמדים אפשריים באותו טווח,
    לפי סדר עדיפות:
    1. כותרת - ציון לפי _title_score (מוודא מאומת: "מצגת" בכותרת אף פעם
       איננה הדוח האמיתי, גם אם היא מאוחרת/גדולה יותר).
    2. תאריך - בין דוחות עם אותו ציון כותרת (למשל דוח מקורי + תיקון עם
       אותה כותרת בדיוק), מעדיפים את המאוחר - זו כנראה גרסה מעודכנת.
    3. גודל - רק כ-fallback אחרון, כשאין שום דוח עם ציון כותרת חיובי
       (מקרה קצה: לא ידוע איזו כותרת מייצגת את הדוח האמיתי)."""

    print("שולף דוחות סיכום (שנתי/20-F)...")
    reports = mrc.fetch_all_reports_chunked_cached(
        from_date, to_date, SNAPSHOT_EVENT_IDS, cache_tag="snapshot"
    )
    print(f"  סה\"כ {len(reports)} דוחות סיכום בטווח.")

    best_by_company = {}
    for r in reports:
        pdf_url = mrc.pick_main_pdf_url(r)
        if not pdf_url:
            continue  # אין PDF (למשל iXBRL בלבד) - אין מה לשלוח ל-Gemini

        title = r.get("title") or ""
        title_score = _title_score(title)
        pdf_size = mrc.pick_main_pdf_size(r)
        pub_date = _parse_publish_date(r["publishDate"])

        for c in r.get("companies", []):
            if c.get("isDeleted"):
                continue
            cid = c["companyId"]
            existing = best_by_company.get(cid)

            if existing is None:
                is_better = True
            elif title_score > existing["title_score"]:
                is_better = True
            elif title_score < existing["title_score"]:
                is_better = False
            elif pub_date != existing["publish_date"]:
                is_better = pub_date > existing["publish_date"]  # אותו ציון כותרת - המאוחר עדיף
            else:
                is_better = pdf_size > existing["pdf_size"]  # גם תאריך זהה - fallback לגודל

            if is_better:
                best_by_company[cid] = {
                    "company_name": c["name"],
                    "report_id": str(r["id"]),
                    "title": title,
                    "title_score": title_score,
                    "publish_date": pub_date,
                    "pdf_url": pdf_url,
                    "pdf_size": pdf_size,
                    "pdf_total": _pdf_total(r),
                    "extra_pdfs": mrc.extra_pdfs(r),
                    # קבצים שאינם PDF (iXBRL / HTML - בזק, ג'נריישן קפיטל: הדוח עצמו לא ב-PDF, ה-PDF הוא נספח)
                    "other_files": [{"url": mrc.MAYA_FILES_BASE_URL + a["url"], "type": a.get("fileType"),
                                     "size": a.get("fileSize")}
                                    for a in r.get("attachments") or [] if not str(a.get("fileType") or "").startswith("pdf")],
                }

    # יציבות: דוח (מקור או תיקון) שכבר יש לו תוצאת סוכן נשאר הנבחר - אחרת החבילה שלו יוצאת מהתוכנית והדוח מחולץ שוב תחת
    # מספר אחר (27-28/11: 33 חבילות יצאו ונכנסו בין גרסאות הכלל). רשימת הדוחות עם תוצאה: PREFER_IDS_FILE (selection-plan.yml)
    prefer = set()
    pf = os.environ.get("PREFER_IDS_FILE")
    if pf and os.path.exists(pf):
        prefer = {x.strip() for x in open(pf, encoding="utf-8") if x.strip()}
    if prefer:
        n_kept = 0
        for r in reports:
            rid = str(r["id"])
            if rid not in prefer or not mrc.pick_main_pdf_url(r):
                continue
            t = r.get("title") or ""
            for c in r.get("companies", []):
                b = best_by_company.get(c.get("companyId"))
                if b and b["report_id"] != rid and b["report_id"] not in prefer and _title_score(t) >= 5:
                    best_by_company[c["companyId"]] = dict(b, report_id=rid, title=t, title_score=_title_score(t),
                                                           publish_date=_parse_publish_date(r["publishDate"]),
                                                           pdf_url=mrc.pick_main_pdf_url(r), pdf_size=mrc.pick_main_pdf_size(r),
                                                           extra_pdfs=mrc.extra_pdfs(r), kept_for_result=True,
                                                           other_files=[{"url": mrc.MAYA_FILES_BASE_URL + a["url"], "type": a.get("fileType"),
                                                                         "size": a.get("fileSize")} for a in r.get("attachments") or []
                                                                        if not str(a.get("fileType") or "").startswith("pdf")])
                    n_kept += 1
        print(f"  {n_kept} חברות: נשאר הדוח שכבר יש לו תוצאה")
    # תיקוני דוח שפורסמו אחרי הדוח שנבחר - מצורפים לחבילה שלו (קבצים נוספים), כדי שהסוכן יקרא את שניהם
    for r in reports:
        if not AMEND.search(r.get("title") or "") or _title_score(r.get("title")) <= 0:
            continue
        url = mrc.pick_main_pdf_url(r)
        pub = _parse_publish_date(r["publishDate"])
        for c in r.get("companies", []):
            b = best_by_company.get(c.get("companyId"))
            if url and b and str(r["id"]) != b["report_id"] and pub >= b["publish_date"]:
                b.setdefault("amendments", []).append({"report_id": str(r["id"]), "title": r.get("title"),
                                                       "publish_date": pub.isoformat(), "pdf_url": url,
                                                       # כל קובצי התיקון (אפריקה תעשיות: המסמך המתוקן -00, הגדול -01 הוא נספח)
                                                       "extra_pdfs": mrc.extra_pdfs(r)})
    print(f"  {len(best_by_company)} חברות עם דוח סיכום "
          f"({sum(1 for b in best_by_company.values() if b.get('amendments'))} עם תיקון דוח מצורף).")
    return best_by_company


_PERIODIC = re.compile(r"דוח\s+רבעון|חצי\s+שנתי")
_NOT_PERIODIC = re.compile(r"מועד\s+פרסום")


def is_periodic_change(title: str) -> bool:
    """דוח רבעוני / חצי שנתי (לא הודעה על מועד פרסום, לא מצגת, לא תרגום, לא דיווח מיידי)."""
    return bool(_PERIODIC.search(title or "")) and not _NOT_PERIODIC.search(title or "")


def build_change_index(from_date: date, to_date: date, snapshot_index: dict) -> dict:
    """מחזיר {companyId: [{"report_id","publish_date","pdf_url"}, ...]} -
    רק דוחות שפורסמו *אחרי* ה-snapshot של אותה חברה."""

    print("\nשולף דוחות שינויים (רבעוניים/מיידיים)...")
    reports = mrc.fetch_all_reports_chunked_cached(
        from_date, to_date, CHANGE_EVENT_IDS, cache_tag="change"
    )
    print(f"  סה\"כ {len(reports)} דוחות שינויים בטווח.")

    # CHANGES_QUARTERLY_ONLY=1 (חיסכון): רק דוחות רבעוניים / חצי שנתיים. מצגות, תרגומים והודעות כמעט ולא מוסיפים
    # אירועי שינוי שלא מופיעים ברבעוני (ר' estimate_changes.py)
    quarterly_only = os.environ.get("CHANGES_QUARTERLY_ONLY") == "1"
    skip_pres = os.environ.get("CHANGES_SKIP_PRESENTATIONS") == "1"
    n_skipped = 0
    changes_by_company = defaultdict(list)
    for r in reports:
        if quarterly_only and not is_periodic_change(r.get("title")):
            n_skipped += 1
            continue
        # CHANGES_SKIP_PRESENTATIONS=1: בלי מצגות - בבדיקה רובן פרויקטים ונכסים (רק ~4% חברות), לא חברות
        if skip_pres and "מצגת" in (r.get("title") or ""):
            n_skipped += 1
            continue
        urls_ = mrc.pick_report_pdf_urls(r)
        if not urls_:
            continue
        pdf_url = urls_[0]
        pub_date = _parse_publish_date(r["publishDate"])
        for c in r.get("companies", []):
            if c.get("isDeleted"):
                continue
            cid = c["companyId"]
            snap = snapshot_index.get(cid)
            # אם אין snapshot בכלל לחברה הזו, שומרים את השינוי בכל זאת -
            # יעובד כ"סיכום" חלופי בהיעדר דוח שנתי בטווח (למשל חברה חדשה).
            if snap is not None and pub_date <= snap["publish_date"]:
                continue
            changes_by_company[cid].append({
                "company_name": c["name"],
                "report_id": str(r["id"]),
                "title": r.get("title") or "",
                "publish_date": pub_date,
                "pdf_url": pdf_url,
                "extra_pdfs": urls_[1:],
            })

    for cid in changes_by_company:
        changes_by_company[cid].sort(key=lambda x: x["publish_date"])
    if quarterly_only or skip_pres:
        print(f"  CHANGES_QUARTERLY_ONLY / SKIP_PRESENTATIONS: דולגו {n_skipped} דוחות שאינם רבעוניים / חצי שנתיים.")

    n_companies_with_changes = len(changes_by_company)
    n_total_changes = sum(len(v) for v in changes_by_company.values())
    print(f"  {n_total_changes} דוחות שינויים רלוונטיים ({n_companies_with_changes} חברות).")
    return changes_by_company


def build_immediate_index(from_date: date, to_date: date, snapshot_index: dict) -> dict:
    """דיווחים מיידיים על אירוע בהחזקות (רכישה / מכירה / מיזוג / הקמה / פירוק) שפורסמו אחרי הדוח השנתי של החברה.
    {companyId: [{"report_id","title","publish_date","pdf_url","kind": "immediate"}]}"""
    print("\nשולף דיווחים מיידיים על אירועים בהחזקות...")
    reports = mrc.fetch_all_reports_chunked_cached(from_date, to_date, IMMEDIATE_EVENT_IDS, cache_tag="immediate")
    out = defaultdict(list)
    seen = set()
    n_kept = 0
    for r in reports:
        t = r.get("title") or ""
        if not IMM_HOLD.search(t) or IMM_SKIP.search(t) or str(r.get("id")) in seen:
            continue
        urls_ = mrc.pick_report_pdf_urls(r)
        if not urls_:
            continue
        pdf_url = urls_[0]
        seen.add(str(r.get("id")))
        pub = _parse_publish_date(r["publishDate"])
        comps = [c for c in r.get("companies", []) if not c.get("isDeleted")]
        # דיווח של חברה אחת שמתויג גם לחברה אחרת (נופר על מו"מ לרכישה בהפניקס) - רק לחברה המדווחת:
        # reporterId כשהוא תואם, אחרת החברה הראשונה ברשימה
        rep_id = r.get("reporterId")
        own = [c for c in comps if rep_id is not None and str(c.get("companyId")) == str(rep_id)]
        for c in (own or comps[:1]):
            snap = snapshot_index.get(c["companyId"])
            if snap is not None and pub <= snap["publish_date"]:
                continue
            out[c["companyId"]].append({"company_name": c["name"], "report_id": str(r["id"]), "title": t,
                                        "publish_date": pub, "pdf_url": pdf_url, "kind": "immediate"})
            n_kept += 1
    print(f"  {len(reports)} דיווחים בקטגוריות, {n_kept} על אירוע בהחזקות ({len(out)} חברות).")
    return out


def build_plan(from_date: date, to_date: date) -> dict:
    snapshot_index = build_snapshot_index(from_date, to_date)
    change_index = build_change_index(from_date, to_date, snapshot_index)
    try:
        for cid, items in build_immediate_index(from_date, to_date, snapshot_index).items():
            have = {c["report_id"] for c in change_index.get(cid, [])}
            change_index.setdefault(cid, []).extend(i for i in items if i["report_id"] not in have)
            change_index[cid].sort(key=lambda x: x["publish_date"])
    except Exception as e:
        print(f"  אזהרה: שליפת הדיווחים המיידיים נכשלה ({type(e).__name__}: {e}) - ממשיך בלי")

    all_company_ids = set(snapshot_index) | set(change_index)

    # חברה בלי דוח שנתי בטווח (מנפיקה חדשה): התשקיף האחרון שלה (ת012) כמקור. סופי עדיף על טיוטה, אחר כך המאוחר
    prosp = {}
    try:
        for r in mrc.fetch_prospectuses(from_date, to_date):
            if not mrc.pick_main_pdf_url(r):
                continue
            for c in r.get("companies", []):
                cid = c["companyId"]
                if c.get("isDeleted") or cid in snapshot_index:
                    continue
                t = r.get("title") or ""
                score = (0 if "טיוטה" in t else 1, r.get("publishDate") or "")
                if cid not in prosp or score > prosp[cid][0]:
                    prosp[cid] = (score, r, c.get("name"))
        print(f"  {len(prosp)} חברות בלי דוח שנתי עם תשקיף - התשקיף ישמש כמקור.")
    except Exception as e:
        print(f"  אזהרה: שליפת תשקיפים נכשלה ({e}) - ממשיך בלי")
    all_company_ids |= set(prosp)
    plan = {}
    for cid in all_company_ids:
        snap = snapshot_index.get(cid)
        changes = change_index.get(cid, [])
        if not snap and cid in prosp:
            _, pr, pname = prosp[cid]
            plan[str(cid)] = {"company_name": pname, "snapshot": mrc.prospectus_snapshot(pr),
                              "changes": [{"report_id": c["report_id"], "publish_date": c["publish_date"].isoformat(),
                                           "pdf_url": c["pdf_url"]} for c in changes]}
            continue
        plan[str(cid)] = {
            "company_name": (snap or (changes[0] if changes else {})).get("company_name"),
            "snapshot": (
                {
                    "report_id": snap["report_id"],
                    "title": snap["title"],
                    "publish_date": snap["publish_date"].isoformat(),
                    "pdf_url": snap["pdf_url"],
                    "pdf_size_kb": snap["pdf_size"],
                    "extra_pdfs": snap["extra_pdfs"],
                    "amendments": snap.get("amendments") or [],
                    # iXBRL / HTML (פריורטק: הדוח עצמו iXBRL, ה-PDF הוא דוחות החברה הכלולה) - נדרש להמרה ל-PDF בבניית החבילה
                    "other_files": snap.get("other_files") or [],
                }
                if snap else None
            ),
            "changes": [
                {
                    "report_id": c["report_id"],
                    "title": c.get("title") or "",
                    "publish_date": c["publish_date"].isoformat(),
                    "pdf_url": c["pdf_url"],
                    **({"extra_pdfs": c["extra_pdfs"][:2]} if c.get("extra_pdfs") else {}),
                    **({"kind": c["kind"]} if c.get("kind") else {}),
                }
                for c in changes
            ],
        }
    return plan


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--from-date", required=True, help="YYYY-MM-DD")
    parser.add_argument("--to-date", required=True, help="YYYY-MM-DD")
    parser.add_argument("--out", default="selection_plan.json")
    args = parser.parse_args()

    from_date = date.fromisoformat(args.from_date)
    to_date = date.fromisoformat(args.to_date)

    # Maya מסרבת לבקשות שה-toDate שלהן כולל את "היום" (אימות בפועל:
    # "'To Date Value Date' חייב להיות קטן או שווה ל-<אתמול> 0:00:00") -
    # מגבילים אוטומטית ל"אתמול" לכל היותר, בלי תלות במה שהמשתמש הזין.
    yesterday = date.today() - timedelta(days=1)
    if to_date > yesterday:
        print(f"הערה: to_date ({to_date}) מוגבל אוטומטית ל-{yesterday} "
              f"(Maya לא מקבלת בקשות שכוללות את היום הנוכחי).")
        to_date = yesterday

    plan = build_plan(from_date, to_date)

    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(plan, f, ensure_ascii=False, indent=2)

    n_with_snapshot = sum(1 for v in plan.values() if v["snapshot"])
    n_snapshot_only = sum(1 for v in plan.values() if v["snapshot"] and not v["changes"])
    n_with_changes = sum(1 for v in plan.values() if v["changes"])
    print(f"\n=== סיכום ===")
    print(f"סה\"כ חברות בתוכנית: {len(plan)}")
    print(f"  עם דוח סיכום: {n_with_snapshot}")
    print(f"  עם דוחות שינויים ממתינים: {n_with_changes}")
    print(f"  סיכום בלבד, ללא שינויים: {n_snapshot_only}")
    print(f"נשמר ל-{args.out}")
