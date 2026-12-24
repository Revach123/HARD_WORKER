# -*- coding: utf-8 -*-
"""
work_pack_queue.py - בוחר את הדוחות הבאים לסוכן ובונה להם חבילות עבודה (work_pack.build_pack). בלי AI.

סדר עדיפות: חברות שחיפשו באתר (ציון מכל ההיסטוריה, חיפושים אחרונים שווים יותר - טבלת company_views), אחר כך ת"א-35, אחר כך ת"א-90 (= שאר ת"א-125 - ת"א-125 כולל את ת"א-35 ואת ת"א-90), אחר כך חברות שבמדד מניות כלשהו
אחר, ואז השאר; בתוך כל קבוצה - חברות עם יותר חברות מוחזקות באתר היום
קודם (מבנה מורכב = יותר מה לתקן). דוח שכבר יש לו חבילה (בענף work-packs) - מדלגים.

הרצה:  python work_pack_queue.py --n 20 --packs-dir ../../wp/packs --indices ../../revach/data/indices/by-company.json
                                 --site ../../revach/data/holdings/extracted_subsidiaries.json [--reports 1730567,...]
"""
import argparse
import shutil
import subprocess
import io
import json
import re
import os
import sys
import tempfile
import time
from datetime import datetime

import work_pack as wp

TOP = [("ת\"א-35", 0), ("ת\"א-90", 1)]      # ת"א-125 = ת"א-35 + ת"א-90


KEEP_KEYS = ("edgar_checked", "edgar_files", "gleif_checked", "reshumot")   # שדות מצנרות אחרות - נשמרים בבנייה מחדש
KEEP_DIRS = ("edgar", "gleif")


def cid_to_hp(maya_path=""):
    """companyId של מאיה -> ח.פ: רשימת החברות של מאיה (data/registry/maya_companies_full.json במאגר Revach),
    ובהיעדרה - הרשומות הקיימות של החילוץ."""
    out = {}
    if maya_path and os.path.exists(maya_path):
        d = json.load(open(maya_path, encoding="utf-8"))
        for c in (d if isinstance(d, list) else d.get("companies") or []):
            if c.get("companyId") and c.get("corporateNo"):
                out[str(c["companyId"])] = str(c["corporateNo"]).lstrip("0")
    for line in open("private_subsidiaries.jsonl", encoding="utf-8"):
        try:
            r = json.loads(line)
        except ValueError:
            continue
        if r.get("parent_hp") and r.get("parent_ch_p"):
            out.setdefault(str(r["parent_hp"]), str(r["parent_ch_p"]).lstrip("0"))
    return out


def html_to_pdf(url, base):
    """הורדת קובץ HTML / XHTML (או zip שבתוכו HTML) של דוח והמרה ל-PDF ב-Chrome headless. None אם לא הצליח."""
    import glob
    import shutil
    import subprocess
    import zipfile
    import maya_reports_client as mrc
    try:
        data = mrc.download_report_file(url)
    except Exception as ex:
        print(f"  HTML: הורדה נכשלה ({type(ex).__name__}): {url}")
        return None
    os.makedirs(base, exist_ok=True)
    src = os.path.join(base, "doc")
    if data[:2] == b"PK":
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            z.extractall(base)
        cands = sorted(glob.glob(os.path.join(base, "**", "*.*htm*"), recursive=True), key=os.path.getsize, reverse=True)
        if not cands:
            print(f"  HTML: אין קובץ HTML ב-zip: {url}")
            return None
        src = cands[0]
    else:
        src += ".html"
        open(src, "wb").write(data)
    chrome = next((c for c in ("google-chrome", "chromium", "chromium-browser") if shutil.which(c)), None)
    if not chrome:
        print("  HTML: אין Chrome להמרה")
        return None
    out = base + ".pdf"
    subprocess.run([chrome, "--headless", "--no-sandbox", "--disable-gpu", f"--print-to-pdf={out}", "--no-pdf-header-footer",
                    "file://" + os.path.abspath(src)], capture_output=True, timeout=600)
    if os.path.exists(out) and os.path.getsize(out) > 0:
        print(f"  HTML -> PDF: {os.path.basename(src)} ({os.path.getsize(out) // 1024} KB)")
        return out
    print(f"  HTML: ההמרה נכשלה: {url}")
    return None


def view_counts(half_life_days=30):
    """ציון חיפושים לכל חברה מכל ההיסטוריה (טבלת company_views ב-company-info-db): כל צפייה נספרת, ומשקלה יורד
    בחצי כל half_life_days ימים - חיפוש מאתמול שווה כמעט 1, מלפני חודש 0.5, מלפני שנה עדיין קצת. {ח.פ: ציון}.
    דרך Cloudflare D1 HTTP API (CF_ACCOUNT_ID, CF_D1_TOKEN, CF_DATABASE_ID). בלי הגדרות / תקלה - מילון ריק."""
    acc, tok, dbid = (os.environ.get(k, "").strip() for k in ("CF_ACCOUNT_ID", "CF_D1_TOKEN", "CF_DATABASE_ID"))
    if not (acc and tok and dbid):
        print("VIEWS: אין הגדרות D1 - בלי צפיות")
        return {}
    import datetime
    import requests
    try:
        r = requests.post(f"https://api.cloudflare.com/client/v4/accounts/{acc}/d1/database/{dbid}/query",
                          headers={"Authorization": f"Bearer {tok}"},
                          json={"sql": "SELECT hp, day, n FROM company_views"}, timeout=60)
        rows = (r.json().get("result") or [{}])[0].get("results") or []
    except Exception as e:
        print(f"VIEWS: שגיאה ({type(e).__name__}) - בלי צפיות")
        return {}
    today = datetime.date.today()
    out = {}
    for x in rows:
        try:
            age = (today - datetime.date.fromisoformat(str(x["day"]))).days
        except ValueError:
            continue
        hp = str(x["hp"]).lstrip("0")
        out[hp] = out.get(hp, 0.0) + int(x["n"]) * 0.5 ** (max(age, 0) / half_life_days)
    print(f"VIEWS: {len(out)} חברות נצפו (כל ההיסטוריה, משקל יורד בחצי כל {half_life_days} ימים)")
    return out


def priorities(plan, indices_path, site_path, maya_path=""):
    idx = json.load(open(indices_path, encoding="utf-8")).get("companies", {}) if os.path.exists(indices_path) else {}
    site = json.load(open(site_path, encoding="utf-8")).get("parents", {}) if os.path.exists(site_path) else {}
    c2h = cid_to_hp(maya_path)
    views = view_counts()
    rows = []
    for cid, e in plan.items():
        s = e.get("snapshot")
        if not s:
            continue
        hp = c2h.get(str(cid))
        ind = (idx.get(hp) or {}).get("indices", []) if hp else []
        names = {i.get("name") for i in ind}
        tier = min([t for n, t in TOP if n in names] or [2 if any(i.get("assetClass") == "equity" for i in ind) else 3])
        kids = len((site.get(hp) or {}).get("children", [])) if hp else 0
        v = views.get(hp or "", 0)
        rows.append({"report_id": str(s["report_id"]), "cid": str(cid), "hp": hp, "company": e.get("company_name"),
                     "tier": -1 if v else tier, "views": v, "kids": kids, "publish_date": s.get("publish_date")})
    # חברות שחיפשו באתר - קודם (לפי ציון החיפושים), ואז לפי המדדים; בתוך קבוצה - יותר חברות מוחזקות קודם
    rows.sort(key=lambda r: (r["tier"], -r["views"], -r["kids"], r["publish_date"] or ""))
    for i, r in enumerate(rows):
        r["priority"] = i + 1
    return rows


# דוחות שינוי שמצורפים לחבילת הדוח השנתי (--with-changes): רבעוני / חצי שנתי, ודיווח מיידי על אירוע בהחזקות.
# הסוכן קורא את הדוח השנתי ואת דוחות השינוי יחד - "יום הדוח" הוא מועד פרסום דוח השינוי האחרון (ר' ההוראות)
# "FORM 10Q- לרבעון 2" (אורמת: דוח רבעון 2 חסר בחבילה - 1725016), "דו\"ח רבעון 1"
CHG_PERIODIC = re.compile(r"דו[\"״]?ח\s+(?:ה)?רבעון|חצי\s+שנתי|(?:ל|ה)?רבעון\s+(?:ה)?(?:[1-4](?!\d)|ראשון|שני|שלישי)|\b10-?Q\b", re.I)
CHG_EVENT = re.compile(r"רכיש|מכיר|מיזוג|מימוש|השלמת\s+(?:ה)?עסק|הקמת|פירוק|חיסול|הצעת\s+רכש|שינוי\s+(?:ב)?(?:שיעור\s+)?(?:ה)?החזק|"
                       r"השקעה\s+ב|הסכם\s+(?:ל)?(?:רכישת|מכירת)|acquisit|merger|divest|disposal", re.I)
CHG_SKIP = re.compile(r"מועד\s+פרסום|פרסום\s+(?:ה)?דוחות|מצגת|תרגום|translat|\b8-?K\b|שיחת\s+(?:ה)?(?:ועידה|משקיעים)|פרטי\s+התקשרות", re.I)    # 8-K = הודעה לעיתונות שחוזרת על ה-10-Q
# (24/12) דוח רבעוני בשם אחר - אנגלית / "דוחות כספיים ליום" (כ-150 דוחות לא צורפו: "Quarterly Report as of March 31, 2026",
# "Financial Statements Q1 2026", "FINANCIAL STATEMENTS AS OF JUNE 30, 2026", "6K - דוחות כספיים ליום 30 ביוני 2026").
# רק לחברה שאין לה דוחות רבעון בשם הרגיל (שלא ייקרא אותו רבעון פעמיים - לאומי: עברית + אנגלית)
CHG_PERIODIC_ALT = re.compile(r"Quarterly\s+(?:Financial\s+)?(?:Report|Statements)|Financial\s+(?:Statements|Report)|"
                              r"Interim\s+(?:Condensed\s+)?(?:Consolidated\s+)?(?:Financial|Report)|"
                              r"(?:^|\s)(?:20\d\d\s+)?Q[1-4](?:[\s.,/]*20\d\d)?\s+Financial|"
                              r"דו[\"״]?ח(?:ות)?\s+כספי(?:ים)?\s+(?:\S+\s+){0,2}ליום|\b6-?K\b.*כספי", re.I)
# לא דוח החברה עצמה / לא הדוח: מצגת, הודעה על מועד, שיחת משקיעים, דוח של חברה בת / אם, יחס כושר פירעון, דיווח מקדים
CHG_ALT_SKIP = re.compile(r"Presentation|prestation|Notice|intends?\s+to\s+publish|will\s+publish|to\s+report|Conference|"
                          r"Call\s+Report|Solvency|דיווח\s+מקדים|צפויה\s+לפרסם|שיחו?ת|כושר\s+פירעון|הערכות|וולונטרי|"
                          r"חב(?:רת|')\s*(?:ה)?(?:בת|אם)|החברה\s+האם|\((?:ה)?אם\)|של\s+הקרן|מוחזקות|טעות", re.I)
CHG_OTHER_CO = re.compile(r"חב(?:רת|')\s*(?:ה)?(?:בת|אם)|החברה\s+האם|\((?:ה)?אם\)", re.I)
MAX_CHANGES = 8


MAX_IMMEDIATE = 12


def pick_changes(e):
    """דוחות השינוי לחבילה, מהישן לחדש: עד MAX_CHANGES דוחות רבעוניים אחרונים + עד MAX_IMMEDIATE דיווחים מיידיים על
    אירוע בהחזקות (kind "immediate" - נבחרו כבר לפי כותרת ב-report_selector). בלי כותרת בתוכנית (תוכנית ישנה) - לא מצרפים."""
    ch = [c for c in e.get("changes") or [] if c.get("title") and c.get("pdf_url") and not CHG_SKIP.search(c["title"])]
    # דוח של חברה בת / אם ("דוחות כספיים של חברת הבת CTY לרבעון 1") אינו דוח הרבעון של החברה (ג'י סיטי - הרבעונים שלה באנגלית)
    per = [c for c in ch if c.get("kind") != "immediate" and CHG_PERIODIC.search(c["title"]) and not CHG_OTHER_CO.search(c["title"])]
    alt = [] if per else [c for c in ch if c.get("kind") != "immediate" and not CHG_PERIODIC.search(c["title"])
                          and CHG_PERIODIC_ALT.search(c["title"]) and not CHG_ALT_SKIP.search(c["title"])]
    per = per or alt
    imm = [c for c in ch if c not in per and (c.get("kind") == "immediate" or (not CHG_PERIODIC.search(c["title"]) and CHG_EVENT.search(c["title"])))]
    key = lambda c: c.get("publish_date") or ""
    return sorted(sorted(per, key=key)[-MAX_CHANGES:] + sorted(imm, key=key)[-MAX_IMMEDIATE:], key=key)


def claimed_now(results_dir, hours=6):
    """דוחות ששוריינו בשעות האחרונות - ייתכן שסוכן עובד עליהם. בנייה מחדש באמצע העבודה
    גורמת לתוצאה שלא עוברת בדיקה (29/11: שלוש תוצאות של REVACH)."""
    if not results_dir:
        return set()
    cdir = os.path.join(os.path.dirname(os.path.abspath(results_dir)), "claims")
    if not os.path.isdir(cdir):
        return set()
    now = time.time()
    out = set()
    for fn in os.listdir(cdir):
        if not fn.endswith(".json"):
            continue
        try:
            c = json.load(open(os.path.join(cdir, fn), encoding="utf-8"))
            t = datetime.fromisoformat(str(c.get("claimed_at")).replace("Z", "+00:00")).timestamp()
        except (OSError, ValueError):
            continue
        if now - t < hours * 3600:
            out.add(fn[:-5])
    return out


def fix_doc_kind(packs_dir, done):
    """(23/12) חבילות שנבנו לפני שזיהוי סוג המסמך נוסף (11/12) נשארו "periodic" גם כשהכותרת היא "תשקיף..." (1744930,
    1767283, 1745070, 1744222, 1745130, 1744743, 1767223). מחשבים מחדש בכל ריצה. רק משדרגים מ-periodic לסוג מפורש
    (בענף יש כאן רק manifest.json, בלי טקסט - "notice" שצריך את הטקסט לא ייקבע כאן, וסוג קיים לא מוחלף ב-periodic)."""
    n = 0
    for rid in sorted(done):
        fp = os.path.join(packs_dir, rid, "manifest.json")
        try:
            m = json.load(open(fp, encoding="utf-8"))
        except (OSError, ValueError):
            continue
        k = wp.doc_kind(m.get("title"), m, os.path.join(packs_dir, rid))
        # notice: רק כשנקבע מהכותרת (בענף אין טקסט) - NOTICE_TITLE (24/12)
        if (m.get("doc_kind") or "periodic") == "periodic" and k != "periodic":
            m["doc_kind"] = k
            with open(fp, "w", encoding="utf-8") as f:
                json.dump(m, f, ensure_ascii=False, indent=1)
            n += 1
    if n:
        print(f"DOC_KIND: {n} חבילות עודכנו (periodic -> סוג לפי הכותרת)")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=20, help="כמה חבילות חדשות לבנות בהרצה")
    ap.add_argument("--reports", default="", help="report_id מסוימים (מופרדים בפסיק) במקום סדר העדיפות")
    ap.add_argument("--plan", default="selection_plan.json")
    ap.add_argument("--packs-dir", required=True)
    ap.add_argument("--indices", default="")
    ap.add_argument("--site", default="")
    ap.add_argument("--maya", default="", help="data/registry/maya_companies_full.json")
    ap.add_argument("--results-dir", default="", help="results/ מענף agent-results - חבילה שכבר יש לה תוצאה לא נבנית מחדש")
    ap.add_argument("--rebuild-old", action="store_true",
                    help="לבנות מחדש חבילות שנבנו בגרסה ישנה (בלי table_renders: בלי תרשימים וקטוריים ותמונות טבלאות), לפני חדשות")
    ap.add_argument("--requests-dir", default="", help="pack-requests/ מענף agent-results: עמודים שסוכן ביקש להוסיף לחבילה")
    ap.add_argument("--done-requests", default="", help="קובץ פלט: רשימת report_id שהבקשות שלהם טופלו")
    ap.add_argument("--with-changes", action="store_true", help="לצרף לחבילה את דוחות השינוי שפורסמו אחרי הדוח השנתי")
    ap.add_argument("--changes-for-done", type=int, default=0,
                    help="N דוחות שכבר חולצו (יש results/) בלי דוחות שינוי בחבילה - לפי סדר העדיפות: בנייה מחדש עם דוחות השינוי, "
                         "ורשימתם ל---done-changes (ה-workflow יוצר redo מסוג changes)")
    ap.add_argument("--done-changes", default="", help="קובץ פלט: report_id שנבנו מחדש עם דוחות שינוי (redo מסוג changes)")
    ap.add_argument("--rebuild-done", type=int, default=0,
                    help="(24/12) N דוחות שכבר חולצו וחבילתם מגרסה ישנה של הבונה: בנייה מחדש מאותם קבצים בדיוק (כתובות ה-manifest "
                         "הישן - אותם שמות קבצים, כדי שהציטוטים בתוצאה יישארו נכונים), ורשימתם ל---done-rebuilt. "
                         "rebuild_compare.py מחליט אם לפתוח redo")
    ap.add_argument("--done-rebuilt", default="", help="קובץ פלט: report_id שנבנו מחדש ב---rebuild-done")
    a = ap.parse_args()
    plan = json.load(open(a.plan, encoding="utf-8"))
    rows = priorities(plan, a.indices, a.site, a.maya)
    done = {d for d in os.listdir(a.packs_dir) if os.path.exists(os.path.join(a.packs_dir, d, "manifest.json"))} \
        if os.path.isdir(a.packs_dir) else set()
    fix_doc_kind(a.packs_dir, done)
    extra = {}
    if a.requests_dir and os.path.isdir(a.requests_dir):
        for fn in sorted(os.listdir(a.requests_dir)):
            if fn.endswith(".json"):
                try:
                    req = json.load(open(os.path.join(a.requests_dir, fn), encoding="utf-8"))
                except ValueError:
                    continue
                ex = {}
                for x in req.get("pages") or []:
                    ex.setdefault(str(x.get("file")), []).append(int(x.get("page") or 0))
                extra[fn[:-5]] = ex
    if extra:
        # בקשות של סוכנים קודמות לתור: בונים מחדש את החבילה עם העמודים שביקשו
        todo = [r for r in rows if r["report_id"] in extra]
        print(f"REQUESTS: {len(todo)} חבילות לבנייה מחדש עם עמודים שהתבקשו")
    elif a.changes_for_done:
        has_result = {x[:-5] for x in os.listdir(a.results_dir) if x.endswith(".json")} \
            if a.results_dir and os.path.isdir(a.results_dir) else set()
        by_cid0 = {str(c): e for c, e in plan.items()}

        def no_changes(rid):
            try:
                m = json.load(open(os.path.join(a.packs_dir, rid, "manifest.json"), encoding="utf-8"))
            except (OSError, ValueError):
                return False
            return not m.get("changes")
        todo = [r for r in rows if r["report_id"] in has_result and r["report_id"] in done and no_changes(r["report_id"])
                and pick_changes(by_cid0[r["cid"]])][:a.changes_for_done]
        a.with_changes = True
        print(f"CHANGES-FOR-DONE: {len(todo)} דוחות שחולצו נבנים מחדש עם דוחות השינוי")
    elif a.rebuild_done:
        has_result = {x[:-5] for x in os.listdir(a.results_dir) if x.endswith(".json")} \
            if a.results_dir and os.path.isdir(a.results_dir) else set()
        redo_dir = os.path.join(os.path.dirname(os.path.abspath(a.results_dir)), "redo") if a.results_dir else ""
        busy = claimed_now(a.results_dir)

        def bver(rid):
            try:
                return json.load(open(os.path.join(a.packs_dir, rid, "manifest.json"), encoding="utf-8")).get("builder") or 0
            except (OSError, ValueError):
                return None
        cand = [r for r in rows if r["report_id"] in done and r["report_id"] in has_result and r["report_id"] not in busy
                and not os.path.exists(os.path.join(redo_dir, r["report_id"] + ".json"))
                and not os.path.exists(os.path.join(os.path.dirname(redo_dir), "pack-requests", r["report_id"] + ".json"))]
        by_cid1 = {str(c): e for c, e in plan.items()}

        def missing_chg(r):
            """(24/12) דוחות שינוי שנבחרים עכשיו (pick_changes) ואינם בחבילה - פורסמו אחרי הבנייה / לא צורפו מעולם"""
            try:
                m = json.load(open(os.path.join(a.packs_dir, r["report_id"], "manifest.json"), encoding="utf-8"))
            except (OSError, ValueError):
                return 0
            have = {str(c.get("report_id")) for c in m.get("changes") or []}
            return len({str(c["report_id"]) for c in pick_changes(by_cid1.get(r["cid"]) or {})} - have)
        # קודם חבילות שחסרים בהן דוחות שינוי (עבודה קצרה לסוכן), אחר כך בונה ישן - הישנות קודם
        cand = [(0 if missing_chg(r) else 1, bver(r["report_id"]), i, r) for i, r in enumerate(cand)]
        todo = [r for k, v, i, r in sorted(x for x in cand if x[1] is not None and (x[0] == 0 or x[1] < wp.BUILDER_VERSION))][:a.rebuild_done]
        a.with_changes = True
        print(f"REBUILD-DONE: {len(todo)} חבילות של דוחות שחולצו נבנות מחדש (הישנות קודם)")
    elif a.rebuild_old:
        def old(rid):
            try:
                m = json.load(open(os.path.join(a.packs_dir, rid, "manifest.json"), encoding="utf-8"))
            except (OSError, ValueError):
                return False
            return (m.get("builder") or 0) < wp.BUILDER_VERSION
        has_result = {x[:-5] for x in os.listdir(a.results_dir) if x.endswith(".json")} \
            if a.results_dir and os.path.isdir(a.results_dir) else set()
        busy = claimed_now(a.results_dir)
        todo = [r for r in rows if r["report_id"] in done and r["report_id"] not in has_result and old(r["report_id"])
                and r["report_id"] not in busy][:a.n]
        if busy:
            print(f"REBUILD: {len(busy)} דוחות בעבודה אצל סוכן (שריון פחות מ-6 שעות) - לא נבנים מחדש עכשיו")
        print(f"REBUILD: {len(todo)} חבילות מגרסה ישנה נבנות מחדש")
    elif a.reports:
        want = [r.strip() for r in a.reports.split(",") if r.strip()]
        todo = [r for r in rows if r["report_id"] in want]
    else:
        todo = [r for r in rows if r["report_id"] not in done][:a.n]
    print(f"QUEUE: {len(rows)} דוחות בתוכנית, {len(done)} עם חבילה, נבנות עכשיו {len(todo)}")
    by_cid = {str(c): e for c, e in plan.items()}
    import maya_reports_client as mrc
    for r in todo:
        e = by_cid[r["cid"]]
        amend = e["snapshot"].get("amendments") or []     # תיקון דוח שפורסם אחרי הדוח - קבצים נוספים בחבילה
        urls = [e["snapshot"]["pdf_url"]] + list(e["snapshot"].get("extra_pdfs") or []) + \
            [u for x in amend for u in [x["pdf_url"]] + list(x.get("extra_pdfs") or [])]
        chg = pick_changes(e) if a.with_changes else []
        om_pre = None
        if a.rebuild_done:
            # אותם קבצים בדיוק כמו בחבילה הקיימת (התוצאה מצטטת file / page שלהם)
            try:
                om_pre = json.load(open(os.path.join(a.packs_dir, r["report_id"], "manifest.json"), encoding="utf-8"))
            except (OSError, ValueError):
                continue
            ou = om_pre.get("urls") or {}
            mains = sorted((int(m.group(1)), u) for k, u in ou.items()
                           for m in [re.fullmatch(re.escape(r["report_id"]) + r"_(\d+)", k)] if m)
            if not mains:
                continue
            urls = [u for _, u in mains]
            amend = []
            chg = [dict(c, pdf_url=ou[c["file"]], _file=c["file"]) for c in om_pre.get("changes") or [] if ou.get(c["file"])]
            # דוחות שינוי חדשים (לא בחבילה) - בשמות קבצים חדשים אחרי האחרון, כדי לא לשנות שמות קיימים
            have = {str(c.get("report_id")) for c in om_pre.get("changes") or []}
            nxt = 1 + max([int(m.group(1)) for k in ou for m in [re.fullmatch(re.escape(r["report_id"]) + r"_c(\d+)", k)] if m] or [-1])
            for c in pick_changes(e):
                if str(c["report_id"]) in have:
                    continue
                parts = [(0, c["pdf_url"])]
                if (c.get("kind") or "periodic") != "immediate":
                    parts += [(j + 1, u) for j, u in enumerate((c.get("extra_pdfs") or [])[:2])]
                for part, u in parts:
                    chg.append(dict(c, pdf_url=u, part=part, _file=f"{r['report_id']}_c{nxt}", _new=True))
                    nxt += 1
        chg_files = {}
        html_urls = {}
        with tempfile.TemporaryDirectory() as td:
            files = []
            for i, u in enumerate(urls):
                local = os.path.join(td, f"{r['report_id']}_{i}.pdf")
                for attempt in range(6):
                    try:
                        with open(local, "wb") as f:
                            f.write(mrc.download_report_file(u))
                        break
                    except Exception as ex:
                        print(f"  {r['report_id']}_{i}: הורדה נכשלה ({type(ex).__name__}) - ניסיון {attempt + 1}")
                        time.sleep(15)
                if os.path.exists(local) and os.path.getsize(local) > 0:
                    files.append((f"{r['report_id']}_{i}", local))
                time.sleep(5)
            # דוח רבעוני שמחולק לכמה קבצים (דוח הדירקטוריון / הדוחות הכספיים / נספחים): הראשי (-00) ועד 2 קבצים נוספים,
            # כל אחד c<k> משלו עם אותו report_id ב-manifest.changes ("part")
            items = []
            for c in (chg if om_pre is not None else []):
                items.append(c)
            for c in (chg if om_pre is None else []):
                items.append(dict(c, part=0))
                if (c.get("kind") or "periodic") != "immediate":
                    items += [dict(c, pdf_url=u, part=j + 1) for j, u in enumerate((c.get("extra_pdfs") or [])[:2])]
            for k, c in enumerate(items):
                fname = c.get("_file") or f"{r['report_id']}_c{k}"
                local = os.path.join(td, f"{fname}.pdf")
                for attempt in range(4):
                    try:
                        with open(local, "wb") as f:
                            f.write(mrc.download_report_file(c["pdf_url"]))
                        break
                    except Exception as ex:
                        print(f"  {r['report_id']}_c{k}: הורדה נכשלה ({type(ex).__name__}) - ניסיון {attempt + 1}")
                        time.sleep(15)
                if os.path.exists(local) and os.path.getsize(local) > 0:
                    files.append((fname, local))
                    chg_files[fname] = c
                time.sleep(5)
            # דוח ב-iXBRL / HTML: ה-PDF הוא רק נספח (בזק - עבודת EY, 36 עמ'). ממירים את ה-HTML ל-PDF (Chrome headless)
            # ומוסיפים כקובץ נוסף בחבילה - כך יש טקסט, עמודים ותמונות כמו בכל דוח
            other = [(j, o) for j, o in enumerate(e["snapshot"].get("other_files") or [])
                     if re.search(r"x?html?|xbrl|zip", str(o.get("type") or "") + " " + o["url"], re.I)]
            if om_pre is not None:
                other = [(int(k.rsplit("_h", 1)[1]), {"url": u}) for k, u in (om_pre.get("urls") or {}).items()
                         if re.fullmatch(re.escape(r["report_id"]) + r"_h\d+", k)]
            for j, o in other:
                pdf = html_to_pdf(o["url"], os.path.join(td, f"{r['report_id']}_h{j}"))
                if pdf:
                    files.append((f"{r['report_id']}_h{j}", pdf))
                    html_urls[f"{r['report_id']}_h{j}"] = o["url"]
            if not files:
                print(f"  {r['report_id']} ({r['company']}): אף קובץ לא ירד - מדלג")
                continue
            # חבילה של דוח שכבר חולץ, שנבנית מחדש: מה היה בה קודם - כדי לסמן לסוכן רק את מה שחדש (עמודי חלקים שהבונה
            # מוצא עכשיו ולא מצא אז, וקבצים חדשים), בלי קריאה מחדש של כל הדוח
            old_sec, old_files, old_req, keep = {}, set(), {}, {}
            try:
                om = json.load(open(os.path.join(a.packs_dir, r["report_id"], "manifest.json"), encoding="utf-8"))
                # שדות שצנרות אחרות הוסיפו (EDGAR / GLEIF / רשומות) - נשמרים בבנייה מחדש (issues 1729027, 1732495, 1730108)
                keep = {k: om[k] for k in KEEP_KEYS if k in om}
                for f in om.get("files") or []:
                    old_files.add(f["name"])
                    # עמודים שסוכן ביקש בעבר (pack-requests קודמים) - נשמרים גם בבנייה מחדש
                    if f.get("requested_pages"):
                        old_req[f["name"]] = {int(x) for x in f["requested_pages"]}
                    old_sec[f["name"]] = {int(p) for k in ("charts", "reg11", "fs_notes", "exhibit21", "tables")
                                          for p in (f.get("sections") or {}).get(k) or []}
            except (OSError, ValueError):
                pass
            # בנייה מחדש: קבצים ישנים שלא ייבנו שוב (c4 שהוצא - 1730693) נשארים בענף, כי ה-checkout דליל. מוציאים את כל
            # תיקיית החבילה מהאינדקס; git add --sparse packs מוסיף אחר כך רק את מה שנבנה עכשיו
            stash = tempfile.mkdtemp()
            if old_files:
                # edgar/ ו-gleif/ (מצנרות אחרות) לא יוצאים מהאינדקס ולא נמחקים - רק מה שהבונה עצמו יוצר
                repo = os.path.dirname(os.path.abspath(a.packs_dir))
                ls = subprocess.run(["git", "ls-files", "--sparse", f"packs/{r['report_id']}"], cwd=repo,
                                    capture_output=True, text=True).stdout.split()
                drop = [x for x in ls if x.split("/")[2] not in KEEP_DIRS]
                for i in range(0, len(drop), 200):
                    subprocess.run(["git", "rm", "-q", "--cached", "--ignore-unmatch", "--sparse"] + drop[i:i + 200],
                                   cwd=repo, capture_output=True)
                for d in KEEP_DIRS:
                    src = os.path.join(a.packs_dir, r["report_id"], d)
                    if os.path.isdir(src):
                        shutil.move(src, os.path.join(stash, d))
                shutil.rmtree(os.path.join(a.packs_dir, r["report_id"]), ignore_errors=True)
            req_now = {k: sorted(set(v) | set((extra.get(r["report_id"]) or {}).get(k) or [])) for k, v in old_req.items()}
            req_now.update({k: v for k, v in (extra.get(r["report_id"]) or {}).items() if k not in req_now})
            man = wp.build_pack(r["report_id"], files, a.packs_dir, req_now or None,
                                optional={f for f, c in chg_files.items() if c.get("part")})
            skipped = {x["name"] for x in man.get("skipped_files") or []}
            chg_files = {f: c for f, c in chg_files.items() if f not in skipped}
            if old_files:
                rp = {}
                for f in man["files"]:
                    if f["name"] in old_files:
                        new = {int(p) for k in ("charts", "reg11", "fs_notes", "exhibit21", "tables")
                               for p in (f.get("sections") or {}).get(k) or []} - old_sec.get(f["name"], set())
                        if new:
                            rp[f["name"]] = sorted(new)
                man["recheck_pages"] = rp
                man["recheck_files"] = [f["name"] for f in man["files"] if f["name"] not in old_files and "_c" not in f["name"]]
            for d in KEEP_DIRS:
                if os.path.isdir(os.path.join(stash, d)):
                    shutil.move(os.path.join(stash, d), os.path.join(a.packs_dir, r["report_id"], d))
            shutil.rmtree(stash, ignore_errors=True)
            for k, v in keep.items():
                man.setdefault(k, v)
        man.update({"title": e["snapshot"].get("title"), "doc_kind": wp.doc_kind(e["snapshot"].get("title"), man, os.path.join(a.packs_dir, r["report_id"]))})
        man.update({"company": r["company"], "company_id": r["cid"], "hp": r["hp"], "publish_date": r["publish_date"],
                    "priority": r["priority"], "index_tier": r["tier"],
                    "urls": {**{f"{r['report_id']}_{i}": u for i, u in enumerate(urls)}, **html_urls}})
        if chg_files:
            man["urls"].update({f: c["pdf_url"] for f, c in chg_files.items()})
            man["changes"] = [{"file": f, "report_id": c["report_id"], "title": c.get("title"),
                               "publish_date": c.get("publish_date"), "kind": c.get("kind") or "periodic",
                               **({"part": c["part"]} if c.get("part") else {})}
                              for f, c in chg_files.items()]
        if amend:
            k = len(urls) - sum(1 + len(x.get("extra_pdfs") or []) for x in amend)
            man["amendments"] = []
            for x in amend:
                n_f = 1 + len(x.get("extra_pdfs") or [])
                man["amendments"].append(dict(x, files=[f"{r['report_id']}_{k + j}" for j in range(n_f)]))
                k += n_f
        if om_pre is not None:
            if om_pre.get("amendments"):
                man["amendments"] = om_pre["amendments"]
            for k, v in om_pre.items():
                if k not in man and k not in ("recheck_pages", "recheck_files"):
                    man[k] = v
        with open(os.path.join(a.packs_dir, r["report_id"], "manifest.json"), "w", encoding="utf-8") as f:
            json.dump(man, f, ensure_ascii=False, indent=1)
        if om_pre is not None and a.done_rebuilt:
            with open(a.done_rebuilt, "a", encoding="utf-8") as f:
                f.write(r["report_id"] + "\n")
        if a.changes_for_done and a.done_changes and man.get("changes"):
            with open(a.done_changes, "a", encoding="utf-8") as f:
                f.write(r["report_id"] + "\n")
        if r["report_id"] in extra and a.done_requests:
            with open(a.done_requests, "a", encoding="utf-8") as f:
                f.write(r["report_id"] + "\n")
        print(f"PACK {r['report_id']} ({r['company']}) priority {r['priority']}: " + "; ".join(
            f"{f['name']} {f['pages']}p " + " ".join(f"{k}={len(v)}" for k, v in f["sections"].items() if v)
            for f in man["files"]))


if __name__ == "__main__":
    sys.exit(main())
