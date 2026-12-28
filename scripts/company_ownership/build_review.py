# -*- coding: utf-8 -*-
"""
build_review.py - רשימת השינויים שממתינים לאישור המנהל (בלי AI).

לכל תוצאה של סוכן החילוץ (results/<report_id>.json בענף agent-results) - השוואה למה שהאתר מציג היום
(data/holdings/extracted_subsidiaries.json):
  verified  - שינויים שהסוכן אימת בלי ספק: חברה חדשה / חברה שתוסר / אחוז שהשתנה / חברת אם. אישור בלחיצה אחת לכל חברה.
  questions - שאלות שהסוכן ביקש להכריע בהן: תמונת האזור בדוח, הצעה, אפשרויות נוספות.
הפלט: <out>/pending.json + תמונות השאלות <out>/<report_id>/<qid>.jpg (מוצג בדשבורד הפענוח, extraction-dashboard.html).

הרצה:  python build_review.py --results ../../ar/results --site ../../revach/data/holdings/extracted_subsidiaries.json
                              --maya ../../revach/data/registry/maya_companies_full.json --out ../../revach/data/holdings/review
"""
import hashlib
import argparse
import datetime
import glob
import json
import os
import re
import shutil
import sys

LEG = r"בע\"?מ|בע״מ|\bltd\.?|\blimited\b|\binc\.?|\bllc\b|\bb\.?v\.?|\bgmbh\b|\bs\.?a\.?|\bplc\b|\bcorp\.?|\bl\.?p\.?|\bag\b|\bco\.?\b"


def tkey(n):
    """מפתח שם שלא תלוי בסדר המילים, בפיסוק, בצורת ההתאגדות ובכינוי המוגדר בסוגריים ("סטור")."""
    n = str(n or "").lower().replace("״", '"').replace("׳", "'")
    n = re.sub(r'\(\s*["“”][^()]{0,40}["“”]?\s*\)', " ", n)
    n = re.sub(LEG, " ", n)
    n = re.sub(r"[\"'`.,()\[\]\-–/&]", " ", n)
    return " ".join(sorted(t for t in n.split() if t and t not in ("and", "ו")))


def _exact_key(n):
    return " ".join(re.findall(r"[א-תA-Za-z0-9]+", str(n or "").lower()))


def norm(n):
    """שם מנורמל בלי לוותר על הצורה המשפטית (להבחנה בין Ltd. ל-Inc.)."""
    n = str(n or "").lower().replace("״", '"').replace("׳", "'")
    return " ".join(re.sub(r"[\"'`.,()\[\]\-–/&]", " ", n).split())


DESC = re.compile(r"חברה|רשומה|רשום|קפריסא|יוונ|הולנד|אמריקא|אנגל|גרמנ|סינ|מיזם|שותפות|בקפריסין|ביוון|בהולנד|בסין|"
                  r"בארה\"?ב|registered|company|incorporated|partnership|\b(?:jv|joint venture)\b", re.I)
LOOSE_LEGAL = {"בע", "מ", "בעמ", "ltd", "inc", "llc", "limited", "bv", "lp", "שותפות", "מוגבלת", "sa",
               "co", "corp", "corporation", "gmbh", "plc", "pty", "as", "ag", "nv"}


def loose(name):
    """כמו review_apply._loose: בלי תיאור בסוגריים; סוגריים מבחינים (שנה / שם) - אין מפתח רופף."""
    n = str(name or "").lower()
    for par in re.findall(r"\([^()]*\)", n):
        if not DESC.search(par):
            return ""
        n = n.replace(par, " ")
    n = re.sub(r"\b(?:b\.?\s?v|l\.?\s?p|s\.?\s?a|n\.?\s?v|l\.?\s?l\.?\s?c)\b\.?", " ", n)   # אות בודדת אחרת נשארת (Solar A ≠ Solar B)
    toks = [t for t in re.findall(r"[א-תa-z0-9]+", n) if t not in LOOSE_LEGAL]
    return " ".join(sorted(toks)) if len(toks) >= 2 else ""


LEGAL_FORM = re.compile(r'בע"?מ|בע״מ|שותפות|ש\.מ|אגודה|עמותה|חל"צ|\b(?:ltd|limited|llc|l\.?l\.?c|inc|corp|corporation|plc|gmbh|ag|'
                        r'b\.?v|n\.?v|s\.?a|s\.?p\.?a|s\.?r\.?l|s\.?a\.?s|kft|d\.o\.o|sp\.?\s?z|pty|oy|ab|as|lp|l\.p|co)\b', re.I)
ACTIVITY = re.compile(r"^(?:תאגיד|פעילות|פעילויות|פרויקט|פרוייקט|פרויקטי|תחנת|תחנות|מערכות|מערכת|נכסי|נכס|מתחם|קניון|אתר|מגרש|"
                      r"project|plant|portfolio|activities|operations|assets?)\b", re.I)


def name_toks(n):
    n = re.sub(r"\([^()]*\)", " ", str(n or "").lower())
    return [t for t in re.findall(r"[א-תa-z0-9]+", n) if t not in LOOSE_LEGAL]


def certain_error(name, rep_keys, agent_tok):
    """סיבה להסרה אוטומטית של רשומה ישנה שהסוכן לא מצא, רק כשזו טעות ודאית; None - ספק אמיתי (נשאר לאישור).
    1. החברה המדווחת עצמה. 2. פעילות / נכס / פרויקט בלי צורה משפטית ("פעילות ההיסעים", "תחנות צפוניות").
    3. כינוי קצר (בלי צורה משפטית) של חברה שהסוכן מצא בשמה המלא - כל המילים בתוך חברה אחת ("Lukovac" -> "Vjetroelektrana Lukovac d.o.o.")."""
    if tkey(name) in rep_keys:
        return "החברה המדווחת עצמה - לא החזקה"
    if LEGAL_FORM.search(str(name or "")):
        return None
    if ACTIVITY.search(str(name or "").strip()):
        return "פעילות / נכס / פרויקט - לא ישות משפטית"
    t = set(name_toks(name))
    if t:
        cont = [a for a in agent_tok if t < a]
        if cont:
            return "כינוי קצר של חברה שנמצאה בדוח בשמה המלא"
    return None


# סתירה בין השם בדוח לשם ברשם (תוכן סוגריים שונה - כמו match_subsidiary_names.paren_conflict): קישור חשוד לרשם
SOFT_PAREN = re.compile(r"""^\s*(?:["“”'].*|\d|\*+|שותפות(?:\s+(?:רשומה|מוגבלת|כללית))?|ש\.?\s*ר\.?|ש\.?\s*מ\.?|ל\.?\s*ר\.?|"""
                        r"""בפירוק.*|לשעבר.*|להלן.*|ראו?\s.*|[A-Za-z][A-Za-z0-9 .,'&-]*)\s*$""")


def _lev(a, b):
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def paren_keys(s):
    out = []
    for p in re.findall(r"\(([^)]*)\)", str(s or "")):
        p = p.strip()
        if p and not SOFT_PAREN.match(p):
            out.append(re.sub(r"^ה", "", re.sub(r"[\"'\u05f4\u05f3.\-\s]", "", p)))
    return sorted(out)


def paren_hard_conflict(name, reg_name):
    """True רק בסתירה אמיתית: לשני הצדדים סוגריים מבחינים ותוכנם שונה ("(1965)" מול "(שירותי ניהול)").
    הבדל קטן / שנה מקוצרת ("(93)" = "(1993)") / סוגריים רק בצד אחד - לא (כלל המנהל: "אם זה קרוב - אין צורך")."""
    a, b = paren_keys(name), paren_keys(reg_name)
    if not a or not b:
        return False

    def near(x, y):
        if x == y or (x.isdigit() and y.isdigit() and min(len(x), len(y)) >= 2 and (x.endswith(y) or y.endswith(x))):
            return True
        L = max(len(x), len(y))
        return not L or _lev(x, y) / L <= 0.2
    return not all(any(near(x, y) for y in b) for x in a)


def rkey(n):
    """מפתח שם להתאמה מול רשומות - בלי צורת התאגדות, פיסוק ורווחים (כמו scripts/reshumot/attach_to_packs.py)"""
    n = str(n or "").lower()
    n = re.sub(r'בע"?מ|בע״מ|\(?ה?חברה\)?|ltd\.?|limited|inc\.?|llc|l\.?p\.?|plc|corp\.?|s\.?a\.?|gmbh|b\.?v\.?|n\.?v\.?|'
               r'שותפות\s+מוגבלת|ש\.?מ\.?', " ", n)
    n = re.sub(r"[\"'׳״`.,()\-–:;/&]", " ", n)
    return " ".join(n.split())


def reshumot_liq_by_hp(path):
    """{ח"פ: הודעה} מ-liquidations.json (הודעות פירוק מקובצות, עם מספר רשם) - סיום פירוק גובר על החלטה; האחרונה בזמן"""
    try:
        items = json.load(open(os.path.join(os.path.dirname(path), "liquidations.json"), encoding="utf-8")).get("items") or []
    except (OSError, ValueError):
        return {}
    out = {}
    rank = {"liquidation_final": 2, "liquidation": 1}
    for x in items:
        o = out.get(x["hp"])
        if not o or (rank[x["type"]], x["date"]) > (rank[o["type"]], o["date"]):
            out[x["hp"]] = x
    return out


def _name_ok(a, b):
    """שם בהודעה תואם לשם בעץ - לפחות מילה משמעותית משותפת (הגנה מפני ח"פ של שכנה בטור)"""
    # שם שבור מניתוח ההודעה (28/12): "בשותפות לעמל הולדינגס א.ד. בע\"מ" / "עמל) ,ולנאות אפעל" - קטע מתוך הודעה אחרת,
    # שהצמיד את ח"פ עמל (חברה ציבורית פעילה) לסיום פירוק. שם כזה אינו ראיה
    if re.match(r"\s*(?:ב|ל|ו)?שותפות\s+ל|\s*[),]", str(a or "")) or str(a or "").count(")") > str(a or "").count("("):
        return False
    ta = {w for w in rkey(a).split() if len(w) >= 3}
    tb = {w for w in rkey(b).split() if len(w) >= 3}
    return bool(ta & tb)


def reshumot_final(path):
    """{מפתח שם: ההודעה} - סיום פירוק מרצון (liquidation_final), רק שמות ספציפיים (2+ מילים, 6+ תווים)"""
    try:
        nt = json.load(open(path, encoding="utf-8")).get("notices") or []
    except (OSError, ValueError):
        return {}
    out = {}
    for x in nt:
        if x.get("type") != "liquidation_final":
            continue
        for c in x.get("companies") or []:
            k = rkey(c)
            if len(k) >= 6 and len(k.split()) >= 2 and (k not in out or x["date"] > out[k]["date"]):
                out[k] = x
    return out


def cid_to_hp(maya_path):
    try:
        d = json.load(open(maya_path, encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {str(c["companyId"]): str(c["corporateNo"]).lstrip("0")
            for c in (d if isinstance(d, list) else d.get("companies") or []) if c.get("companyId") and c.get("corporateNo")}


def validate(script, res_path, pack_dir):
    """validate_result.py על התוצאה מול החבילה: {"ok", "errors"}. None - אין חבילה לבדיקה."""
    import contextlib
    import importlib.util
    import io
    if not os.path.exists(os.path.join(pack_dir, "manifest.json")):
        return None
    spec = importlib.util.spec_from_file_location("validate_result", script)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    buf = io.StringIO()
    try:
        with contextlib.redirect_stdout(buf):
            rc = mod.main(res_path, pack_dir)
    except Exception as e:  # noqa: BLE001 - בדיקה שקרסה = לא עברה
        return {"ok": False, "errors": [f"הבדיקה נכשלה: {type(e).__name__}: {e}"[:200]]}
    errs = [x[len("שגיאה: "):][:200] for x in buf.getvalue().splitlines() if x.startswith("שגיאה:")]
    return {"ok": rc == 0, "errors": errs[:6], "n_errors": len(errs)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--results", required=True, help="תיקיית results מענף agent-results")
    ap.add_argument("--site", required=True)
    ap.add_argument("--maya", default="")
    ap.add_argument("--packs", default="", help="תיקיית packs (לח.פ / שם החברה מה-manifest)")
    ap.add_argument("--out", required=True)
    ap.add_argument("--redo-dir", default="", help="redo/ מענף agent-results - דוח שממתין להרצה חוזרת לא נכנס לרשימה")
    ap.add_argument("--validator", default="", help="validate_result.py (מאגר Revach) - תוצאה שלא עברה: בלי כניסה אוטומטית")
    ap.add_argument("--registry-fixes", default="registry_fixes.json",
                    help="קישורים לרשם החברות שנמצאו חשודים (סוגריים סותרים / התאמה מקורבת) - שאלות לאישור")
    ap.add_argument("--reshumot", default="../../data/reshumot/notices.json",
                    help="הודעות רשומות (index_notices.py) - סיום פירוק מרצון של חברה בעץ -> שאלה")
    a = ap.parse_args()
    site = json.load(open(a.site, encoding="utf-8")).get("parents", {})
    rs_final = reshumot_final(a.reshumot)
    rs_hp = reshumot_liq_by_hp(a.reshumot)
    c2h = cid_to_hp(a.maya) if a.maya else {}
    os.makedirs(a.out, exist_ok=True)
    reports = []
    reg_qs = []
    redo = {x[:-5] for x in os.listdir(a.redo_dir) if x.endswith(".json")} if a.redo_dir and os.path.isdir(a.redo_dir) else set()
    # רשימת החברות שבאתר לכל חבילה (הכרעת הבעלים 12/12): הסוכן חייב לתת דין וחשבון על כל אחת (site_check בתוצאה) -
    # data/holdings/review/site_lists/<report_id>.json. כך "הסרה בלי סיבה" לא נוצרת סתם, וכפילויות בשם אחר מזוהות.
    if a.packs and os.path.isdir(a.packs):
        sl_dir = os.path.join(a.out, "site_lists")
        os.makedirs(sl_dir, exist_ok=True)
        for mf in glob.glob(os.path.join(a.packs, "*", "manifest.json")):
            try:
                m = json.load(open(mf, encoding="utf-8"))
            except (OSError, ValueError):
                continue
            r_id = os.path.basename(os.path.dirname(mf))
            h = str(m.get("hp") or c2h.get(str(m.get("company_id") or "")) or "").lstrip("0") or None
            kids = (site.get(h) or {}).get("children", []) if h else []
            if kids:
                with open(os.path.join(sl_dir, f"{r_id}.json"), "w", encoding="utf-8") as fo:
                    json.dump({"report_id": r_id, "hp": h, "company": m.get("company"),
                               "site_children": [{"name": c.get("name"), "pct": c.get("vot"), "via": c.get("via"),
                                                  "type": c.get("type")} for c in kids]}, fo, ensure_ascii=False, indent=0)
    for f in sorted(glob.glob(os.path.join(a.results, "*.json"))):
        d = json.load(open(f, encoding="utf-8"))
        rid = str(d.get("report_id") or os.path.basename(f)[:-5])
        if rid in redo:
            print(f"  {rid}: ממתין להרצה חוזרת (redo) - לא ברשימה")
            continue
        man = {}
        if a.packs and os.path.exists(os.path.join(a.packs, rid, "manifest.json")):
            man = json.load(open(os.path.join(a.packs, rid, "manifest.json"), encoding="utf-8"))
        hp = str(man.get("hp") or c2h.get(str(man.get("company_id") or "")) or d.get("hp") or "").lstrip("0") or None
        cur = (site.get(hp) or {}).get("children", []) if hp else []
        # מפתח -> כל החברות באתר עם המפתח הזה. tkey מוריד צורה משפטית, ולכן "Actimize Ltd." ו-"Actimize Inc." (שתי חברות
        # שונות) מקבלות אותו מפתח - שומרים את כולן, לא רק את הראשונה, אחרת השנייה נראית "חסרה בדוח" ומסומנת להסרה.
        cur_by = {}
        for ch in cur:
            for n in (ch.get("name"), ch.get("raw")):
                if n:
                    lst = cur_by.setdefault(tkey(n), [])
                    if not any(x is ch for x in lst):
                        lst.append(ch)
        holds = d.get("holdings") or []
        seen = set()
        changes = []
        for h in holds:
            names = [x for x in [h.get("name")] + list(h.get("alt_names") or []) if x]
            keys = {tkey(x) for x in names}
            cands = [c for k in keys for c in cur_by.get(k, [])]
            for c in cands:          # כל חברה באתר שחולקת מפתח עם החזקה בדוח - לא תוסר
                seen.add(id(c))
            exact = {norm(x) for x in names}
            ch = next((c for c in cands if norm(c.get("name")) in exact or norm(c.get("raw")) in exact), None) \
                or (cands[0] if cands else None)
            if ch is None:               # תיאור בסוגריים באתר ("ICH Europe Ltd. (חברה קפריסאית)") - אותה חברה, לא חדשה
                lk = {loose(x) for x in names} - {""}
                lc = [c for c in cur if lk & {loose(c.get("name")), loose(c.get("raw"))}]
                if len(lc) == 1:
                    ch = lc[0]
                    seen.add(id(ch))
            # קישור לרשם שהשם שלו סותר את השם בדוח - שאלה (נכנסת לחלק "קישורים לרשם החברות")
            if ch is not None and ch.get("hp") and ch.get("raw") and paren_hard_conflict(h.get("name"), ch.get("name")):
                reg_qs.append({"id": f"reg-{ch['hp']}-{hp}", "holding": h.get("name"), "field": "registry", "parent_hp": hp,
                               "parent": d.get("company") or man.get("company"), "current_no": str(ch["hp"]),
                               "current_name": ch.get("name"), "page": h.get("page"), "image": None,
                               "question": f'"{h.get("name")}" (כך בדוח) מקושר ל"{ch.get("name")}" ({ch["hp"]}) - '
                                           f'הסוגריים בשם סותרים. להסיר את הקישור?',
                               "suggestion": "להסיר את הקישור", "options": ["להסיר את הקישור", "להשאיר כמו שהוא"],
                               "reason": "תוכן הסוגריים בשם בדוח שונה מהשם ברשם - כנראה חברה אחות"})
            item = {"name": h.get("name"), "type": h.get("type"), "parent": h.get("parent"), "parent_basis": h.get("parent_basis"),
                    "pct": h.get("pct_capital"), "page": h.get("page"), "section": h.get("section"), "evidence": h.get("evidence"),
                    "verified": h.get("verified", True)}
            # סתירה בדוח (החלטת המנהל 28/11): הערך שנבחר הוא של רוב המקורות, אבל הערך האחר מופיע יותר מפעם אחת -
            # בעץ באתר "?" עם "קיים סתירה בדוח החברה". מגיע מהסוכן ב-holding.conflict (+ conflict_detail)
            if h.get("conflict"):
                item["conflict"] = h.get("conflict_detail") or "קיים סתירה בדוח החברה"
            # החזקה עתידית (הכרעת הבעלים 29/11): עסקה שנחתמה ולא הושלמה עד הפרסום - נכנסת עם הסיבה ("ממתין לאישור...")
            if h.get("pending"):
                item["pending"] = h.get("pending_reason") or "ממתין להשלמת העסקה"
            if ch is None:
                changes.append({**item, "change": "add"})
            else:
                old = ch.get("vot")
                new = h.get("pct_capital")
                if isinstance(old, (int, float)) and isinstance(new, (int, float)) and abs(old - new) > 0.01:
                    changes.append({**item, "change": "pct", "old_pct": old})
                elif (item.get("conflict") and not ch.get("conflict")) or (item.get("pending") or None) != (ch.get("pending") or None):
                    changes.append({**item, "change": "flag"})      # בלי שינוי בשיעור - רק סימון הסתירה בעץ
        # כפילות בין חברות שנמצאו (שתיהן חולקות מפתח עם החזקה): שם מנורמל זהה / מפתח רופף זהה, ובלי ח.פ שונים - אחת נשארת
        # (זו שהשם שלה כמו בדוח), השאר הסרה עם סיבה. "Actimize Ltd." / "Actimize Inc." - שם מנורמל שונה ואין מפתח רופף: לא כפילות
        agent_norms = {norm(x) for h in holds for x in [h.get("name")] + list(h.get("alt_names") or []) if x}
        groups = {}
        for ch in cur:
            if id(ch) in seen:
                for k in {("n", norm(ch.get("name"))), ("l", loose(ch.get("name")))}:
                    if k[1]:
                        groups.setdefault(k, []).append(ch)
        dropped = set()
        for k, g in groups.items():
            g = [c for c in g if id(c) not in dropped]
            if len(g) < 2 or len({str(c.get("hp")) for c in g if c.get("hp")}) > 1:
                continue
            keep = next((c for c in g if norm(c.get("name")) in agent_norms or norm(c.get("raw")) in agent_norms), g[0])
            for c in g:
                if c is not keep:
                    dropped.add(id(c))
                    changes.append({"name": c.get("name"), "change": "remove", "old_pct": c.get("vot"), "verified": True,
                                    "reason": f"כפילות של {keep.get('name')} (אותה חברה פעמיים בנתונים הקודמים)"})
        # כפילות בנתונים הישנים: חברה באתר שאינה בדוח, אבל זהה בשמה (שם מנורמל / מפתח רופף - לא רק tkey, שמאחד Ltd. ו-Inc.)
        # לחברה אחרת באתר שהסוכן כן מצא - כפילות טהורה, הסרה עם סיבה (נכנסת אוטומטית)
        found_keys = {}
        for ch in cur:
            if id(ch) in seen:
                for x in (ch.get("name"), ch.get("raw")):
                    if x:
                        found_keys.setdefault(("n", norm(x)), ch.get("name"))
                        if loose(x):
                            found_keys.setdefault(("l", loose(x)), ch.get("name"))
        for ch in cur:
            if id(ch) in seen:
                continue
            dup = next((found_keys[k] for x in (ch.get("name"), ch.get("raw")) if x
                        for k in (("n", norm(x)), ("l", loose(x))) if k in found_keys and k[1]), None)
            if dup:
                seen.add(id(ch))
                changes.append({"name": ch.get("name"), "change": "remove", "old_pct": ch.get("vot"), "verified": True,
                                "reason": f"כפילות של {dup} (אותה חברה פעמיים בנתונים הקודמים)"})
        # הסרה של טעות ודאית - נכנסת אוטומטית עם סיבה (כלל המנהל 27/11: "אם זה בטוח טעות - בלי אישור, רק הספקות האמיתיות")
        rep_keys = {tkey(d.get("company")), tkey(man.get("company"))} - {""}
        agent_tok = [set(name_toks(x)) for h in holds for x in [h.get("name")] + list(h.get("alt_names") or []) if x]
        for ch in cur:
            if id(ch) in seen:
                continue
            why = certain_error(ch.get("name"), rep_keys, agent_tok)
            if why:
                seen.add(id(ch))
                changes.append({"name": ch.get("name"), "change": "remove", "old_pct": ch.get("vot"), "verified": True, "reason": why})
        # (12/12) שם באתר שהאתר עצמו ימזג עם החזקה של הסוכן (אותו מפתח כמו ב-review_apply.key) - אותה רשומה, לא הסרה.
        # בלי זה "מדטכניקה בע'מ" / "מדטכניקה בע"מ" יצרו הסרה, ואישורה מחק את החברה עצמה
        def akey(n):
            return frozenset(t for t in re.findall(r"[א-תA-Za-z0-9]+", str(n or "").lower())
                             if t not in {"בע", "מ", "בעמ", "ltd", "inc", "llc", "limited", "b", "v", "bv"})
        agent_akeys = {akey(x) for h in holds for x in [h.get("name")] + list(h.get("alt_names") or []) if x} - {frozenset()}
        # site_check של הסוכן (12/12): דין וחשבון על כל חברה שבאתר. same_as -> כפילות; former / not_company / reg26_only -> הסרה
        # עם הסיבה והראיה; not_mentioned -> נשארת באתר (אין ראיה לשום כיוון, לא נוצר פריט)
        sc = {}
        for x in d.get("site_check") or []:
            if isinstance(x, dict) and x.get("site_name"):
                sc[_exact_key(x["site_name"])] = x
        def _same_as_target(ch, x):
            """(19/12) same_as לשם אחר, והחברה ששמה same_as כבר באתר כרשומה נפרדת - הרשומה הזו כפילות.
            ("Ratesti" 50% לצד "Ratesti Solar Plant S.R.L." 100%; "Attractive Scent" לצד "Attractive Scent SAS").
            בלי רשומה נפרדת - לא הסרה (המיזוג לפי alt_names ב-review_apply מחליף את השם)."""
            tgt = x.get("same_as")
            if x.get("status") != "same_as" or not tgt or _exact_key(tgt) in {_exact_key(ch.get("name")), _exact_key(ch.get("raw"))}:
                return None
            for o in cur:
                if o is ch or id(o) in dropped:
                    continue
                if _exact_key(tgt) in {_exact_key(o.get("name")), _exact_key(o.get("raw"))} or \
                        (akey(tgt) and akey(tgt) in {akey(o.get("name")), akey(o.get("raw"))}):
                    if ch.get("hp") and o.get("hp") and str(ch["hp"]) != str(o["hp"]):
                        return None      # שני מספרי רשם שונים - לא מסירים על סמך הסוכן בלבד
                    return o
            return None
        for ch in cur:
            x = sc.get(_exact_key(ch.get("name")))
            o = _same_as_target(ch, x) if x and id(ch) not in dropped else None
            if o is not None:
                seen.add(id(ch))
                dropped.add(id(ch))
                changes = [c for c in changes if not (c.get("change") == "remove" and c.get("name") == ch.get("name"))]
                changes.append({"name": ch.get("name"), "change": "remove", "old_pct": ch.get("vot"), "verified": True,
                                "reason": f"כפילות של {o.get('name')} (הסוכן, עמ' {x.get('page') or '?'}: "
                                          f"{str(x.get('reason') or x.get('evidence') or '')[:200]})"})
                continue
            if id(ch) in seen:
                continue
            if {akey(ch.get("name")), akey(ch.get("raw"))} & agent_akeys:
                seen.add(id(ch))
                continue
            x = sc.get(_exact_key(ch.get("name")))
            if not x:
                continue
            st = str(x.get("status") or "")
            if st == "not_mentioned" or st == "found":
                seen.add(id(ch))
                continue
            why = {"same_as": f"כפילות של {x.get('same_as')}", "former": x.get("reason"),
                   "not_company": f"לא חברה: {x.get('reason') or ''}".strip(),
                   "reg26_only": "מופיעה רק בתפקידי נושאי משרה (תקנה 26) - אין ראיה לאחזקה"}.get(st)
            if why and (x.get("evidence") or st == "same_as"):
                seen.add(id(ch))
                changes.append({"name": ch.get("name"), "change": "remove", "old_pct": ch.get("vot"), "verified": True,
                                "reason": f"{why} (הסוכן, עמ' {x.get('page') or '?'}: {str(x.get('evidence') or '')[:200]})"})
        for ch in cur:
            if id(ch) not in seen:
                changes.append({"name": ch.get("name"), "change": "remove", "old_pct": ch.get("vot"),
                                "reason": next((x.get("reason") for x in d.get("former") or []
                                                if {tkey(y) for y in [x.get("name")] + list(x.get("alt_names") or []) if y}
                                                & {tkey(ch.get("name")), tkey(ch.get("raw"))}), None)})   # גם alt_names (ברזאני 11/12)
        qs = []
        for q in d.get("questions") or []:
            q = dict(q)
            img = q.get("image")
            src = os.path.join(a.results, rid, os.path.basename(img)) if img else ""
            if src and os.path.exists(src):
                os.makedirs(os.path.join(a.out, rid), exist_ok=True)
                shutil.copy(src, os.path.join(a.out, rid, os.path.basename(img)))
                q["image"] = f"{rid}/{os.path.basename(img)}"
            else:
                q["image"] = None
            q["item_id"] = f"{rid}:{q.get('id')}"
            qs.append(q)
        # רשומות (30/11): הודעה על סיום פירוק מרצון של חברה שבעץ (באתר או בתוצאה) - שאלה "להוציא מהעץ?" (התשובה מוחלת כרגיל:
        # "לא החזקה - פורקה" מוציאה). רק התאמת שם מדויקת, ורק חברה שאינה כבר ב-former של הדוח
        former_k = {rkey(x.get("name")) for x in d.get("former") or []}
        asked = set()
        for ch in list(cur) + [{"name": h.get("name")} for h in holds]:
            k = rkey(ch.get("name"))
            if not k or k in asked or k in former_k or k not in rs_final:
                continue
            asked.add(k)
            n = rs_final[k]
            qid = f"rs-{n['issue']}-{len(asked)}"
            qs.append({"id": qid, "item_id": f"{rid}:{qid}", "holding": ch.get("name"), "field": "include", "image": None,
                       "question": f'לפי רשומות (ילקוט הפרסומים {n["issue"]}, {n["date"]}): "{n["title"][:160]}". '
                                   f'האם "{ch.get("name")}" עדיין החזקה של הקבוצה?',
                       "suggestion": "לא החזקה - פורקה (סיום פירוק מרצון)",
                       "options": ["לא החזקה - פורקה (סיום פירוק מרצון)", "חברה אחרת באותו שם - להשאיר"],
                       "reason": "הודעה רשמית על כינוס אסיפה סופית לסיום פירוק מרצון; שם החברה זהה (אחרי הסרת צורת ההתאגדות)",
                       "source": "reshumot"})
        # רשומות לפי מספר רשם (הודעות פירוק מקובצות): חברה בעץ עם ח"פ ששם החברה בהודעה תואם לה
        for ch in cur:
            h_ = str(ch.get("hp") or "").lstrip("0")
            n = rs_hp.get(h_)
            k = rkey(ch.get("name"))
            if not n or k in asked or k in former_k or not _name_ok(n["name"], ch.get("name")):
                continue
            asked.add(k)
            final = n["type"] == "liquidation_final"
            qid = f"rsh-{h_}"
            qs.append({"id": qid, "item_id": f"{rid}:{qid}", "holding": ch.get("name"), "field": "include", "image": None,
                       "question": (f'לפי רשומות (ילקוט הפרסומים {n["issue"]}, {n["date"]}): '
                                    + ("הסתיים פירוק מרצון" if final else "הוחלט על פירוק מרצון / מונה מפרק")
                                    + f' של "{n["name"]}" (ח"פ {h_}). האם "{ch.get("name")}" עדיין החזקה של הקבוצה?'),
                       "suggestion": "לא החזקה - פורקה (סיום פירוק מרצון)" if final else "כן - בהליכי פירוק מרצון (pending)",
                       "options": (["לא החזקה - פורקה (סיום פירוק מרצון)", "חברה אחרת - להשאיר"] if final else
                                   ["כן - בהליכי פירוק מרצון (pending)", "לא החזקה - הפירוק הסתיים", "חברה אחרת - להשאיר"]),
                       "reason": "התאמה לפי מספר הרשם (ח\"פ) ושם החברה", "source": "reshumot"})
        # חברת ביניים: חברה שמחזיקה בחברה בת היא בעצמה חברה בת. אם החזקה נכנסת וחברת האם שלה (מהדוח) לא באתר ולא נכנסת -
        # מוסיפים גם אותה מהפלט של הסוכן (גם אם סומנה לא-מאומתת בגלל שאלה על פרט אחר), אחרת הקישור בעץ נשבר (סאמיט: 110 חברות
        # תחת "Summit Properties Ltd." שחיכתה לשאלה)
        by_name = {}
        for h in holds:
            for x in [h.get("name")] + list(h.get("alt_names") or []):
                if x:
                    by_name.setdefault(tkey(x), h)
        on_site = set(cur_by) | {loose(c.get("name")) for c in cur} - {""}
        entering = {tkey(c["name"]) for c in changes if c["change"] in ("add", "pct") and (c.get("verified", True))}
        # כל החזקה שנכנסת או שכבר באתר (גם בלי שינוי) - חברת האם שלה צריכה להיות בעץ
        site_keys = set(cur_by)
        queue = [c.get("parent") for c in changes if c["change"] in ("add", "pct") and c.get("verified", True)] + \
                [h.get("parent") for h in holds if {tkey(x) for x in [h.get("name")] + list(h.get("alt_names") or []) if x} & site_keys]
        while queue:
            par = queue.pop()
            if not par or par == "REPORTING_COMPANY":
                continue
            k = tkey(par)
            if k in on_site or loose(par) in on_site or k in entering:
                continue
            h = by_name.get(k)
            if not h:
                continue
            entering.add(k)
            changes.append({"name": h.get("name"), "type": h.get("type"), "parent": h.get("parent"),
                            "parent_basis": h.get("parent_basis"), "pct": h.get("pct_capital"), "page": h.get("page"),
                            "section": h.get("section"), "evidence": h.get("evidence"), "verified": True,
                            "change": "add", "as_parent": True})
            queue.append(h.get("parent"))
        val = validate(a.validator, f, os.path.join(a.packs, rid)) if a.validator and a.packs else None
        auto, gated = [], []
        for c in changes:
            if c["change"] != "remove" and not c.get("verified", True):
                continue                                   # unverified - נכנס רק אחרי תשובה לשאלה
            if val is not None and not val["ok"]:
                gated.append({**c, "gate": "validation"})  # התוצאה לא עברה את validate_result.py
            elif c["change"] == "remove" and not c.get("reason"):
                gated.append({**c, "gate": "no_reason"})   # הסרה בלי סיבה בדוח (מיזוג / מכירה / חיסול) - רק באישור
            else:
                auto.append(c)
        # מזהה לכל שינוי ממתין - אישור / דחייה לפי הצעה בדשבורד (בעלים 12/12), לא לכל הדוח
        for c in gated:
            c["item_id"] = f"{rid}:g:" + hashlib.sha1(f"{c['change']}|{norm(c.get('name'))}".encode("utf-8")).hexdigest()[:10]
        reports.append({"report_id": rid, "company": d.get("company") or man.get("company"), "hp": hp,
                        "report_date": d.get("report_date"), "publish_date": man.get("publish_date"),
                        "holdings": len(holds), "current": len(cur), "validation": val,
                        "verified_changes": auto, "gated_changes": gated,
                        "unverified": [c for c in changes if not c.get("verified", True) and c["change"] != "remove"],
                        "questions": qs, "disagreements": d.get("disagreements") or [],
                        "item_id": f"{rid}:company"})
    regs = json.load(open(a.registry_fixes, encoding="utf-8")) if a.registry_fixes and os.path.exists(a.registry_fixes) else []
    ids = {q["id"] for q in regs}
    for q in reg_qs:
        if q["id"] not in ids:
            ids.add(q["id"])
            regs.append(q)
    if True:
        for q in regs:
            q["item_id"] = f"registry:{q['id']}"
        if regs:
            reports.append({"report_id": "registry", "company": "קישורים לרשם החברות", "hp": None, "holdings": 0, "current": 0,
                            "verified_changes": [], "gated_changes": [], "unverified": [], "questions": regs, "disagreements": [],
                            "item_id": "registry:company"})
    out = {"built": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="minutes"), "reports": reports}
    with open(os.path.join(a.out, "pending.json"), "w", encoding="utf-8") as fo:
        json.dump(out, fo, ensure_ascii=False, indent=1)
    nq = sum(len(r["questions"]) for r in reports)
    nv = sum(len(r["verified_changes"]) for r in reports)
    ng = sum(len(r.get("gated_changes") or []) for r in reports)
    nf = sum(1 for r in reports if r.get("validation") and not r["validation"]["ok"])
    print(f"REVIEW {len(reports)} דוחות: {nv} שינויים אוטומטיים, {ng} ממתינים לאישור ({nf} דוחות לא עברו בדיקה), {nq} שאלות")
    # מעקב: כפילויות שנשארו באתר (שם מנורמל / מפתח רופף זהה, בלי ח.פ שונים) - יורדות כשסוכן מגיע לחברה
    dup = 0
    for p in site.values():
        g = {}
        for k in p.get("children", []):
            for key in {("n", norm(k.get("name"))), ("l", loose(k.get("name")))}:
                if key[1]:
                    g.setdefault(key, []).append(k)
        dup += sum(1 for v in g.values() if len(v) > 1 and len({str(x.get("hp")) for x in v if x.get("hp")}) <= 1)
    ndup = sum(1 for r in reports for c in r["verified_changes"] if "כפילות" in str(c.get("reason")))
    print(f"DUPLICATES באתר: {dup} קבוצות; מוסרות עכשיו: {ndup}")


if __name__ == "__main__":
    sys.exit(main())
