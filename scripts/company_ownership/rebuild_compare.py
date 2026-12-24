"""(24/12) אחרי בנייה מחדש של חבילות שכבר חולצו (work_pack_queue.py --rebuild-done): האם הבונה החדש מצא משהו
שהסוכן לא ראה? בלי AI.

לכל חבילה שנבנתה מחדש - עמודים "חדשים לסוכן":
  - עמוד שנכנס עכשיו לחלק כלשהו (תרשים / תקנה 11 / ביאור מוחזקות / Exhibit 21 / טבלה) ולא היה בשום חלק קודם;
  - עמוד שנכנס עכשיו ל"תרשים" (מקבל render) ולא היה תרשים קודם;
  - עמוד שהיה בלי טקסט ועכשיו יש לו טקסט (OCR).
בעמודים האלה מחפשים שמות תאגידים (בע"מ / שותפות מוגבלת / Ltd / LLC / ...) שאינם בשום מקום בתוצאה הקיימת
(results/<id>.json - כל הטקסט שלה, כולל disagreements), ולא שם החברה המדווחת / בנק / נאמן / רואה חשבון.
עמוד תרשים חדש בלי טקסט בכלל (תמונה) - נחשב כמצא (הבעלים: עדיף עמוד מיותר מאשר לפספס).

יש ממצא -> redo/<id>.json (recheck_pages = העמודים עם הממצא בלבד, new_names לעזרת הסוכן). אין ממצא -> אין redo,
ו-recheck_pages מתאפס ב-manifest (שלא ייקרא בטעות ב-redo אחר).

שימוש: python rebuild_compare.py --list done_rebuilt.txt --packs-dir wp/packs --results-dir ar/results --redo-dir ar/redo
"""
import argparse
import difflib
import gzip
import io
import json
import os
import re
import subprocess
import time

SEC = ("charts", "reg11", "fs_notes", "exhibit21", "tables")
SUFFIX = (r"בע[\"״'׳]?מ(?![\"״'׳\w])|שותפות\s+מוגבלת|\(?ש\.?מ\.?\)?(?=\s|$)|Ltd\.?|Limited|L\.?L\.?C\.?|L\.?P\.?(?=\s|$|,)|Inc\.?|"
          r"Corp(?:oration)?\.?|S\.?[Rr]\.?[Ll]\.?|B\.?V\.?|GmbH|S\.?A\.?(?=\s|$|,)|PLC|plc|N\.?V\.?|Kft\.?|d\.o\.o\.?|"
          r"AG(?=\s|$|,)|Pty|S\.?p\.?A\.?|SE(?=\s|$|,)|A/S|AB(?=\s|$|,)|Oy|SAS|SARL|LTD|LLC|LP")
NAME = re.compile(r"((?:[^\s\d%:;|•·\-–—()][^\s%:;|•·]*\s+){1,5}?)(?:\(\d{4}\)\s+)?(?:" + SUFFIX + r")", re.M)
SKIP = re.compile(r"בנק|נאמנות|נאמנויות|נאמנים|רו\"ח|רואי\s+חשבון|KPMG|BDO|Deloitte|PwC|Ernst|קסלמן|סומך|בריטמן|קוסט|"
                  r"PricewaterhouseCoopers|member\s+firm|Consulting|ייעוץ|יועצים|שמא(?:ות|י)|הערכות?\s+שווי|Valuation|Advisory|Research|Survey|RAND\b|דיבידנד|הבורסה|בורסה|רשות\s+ניירות|מסלקת|חברה\s+לרישומים|Bank|Trust(?:ee)?s?\b|Clearing|Registr", re.I)
# צדדים שכנגד נפוצים (ספק / לקוח / מלווה / גוף ממשלתי) - לא החזקה, אלא אם זו החברה המדווחת עצמה
COUNTER = re.compile(r"חברת\s+החשמל|ניהול\s+המערכת|נמל\s+(?:אשדוד|חיפה|אילת)|מקורות|נתיבי|רכבת\s+ישראל|קצא\"?א|נתג\"?ז|"
                     r"אגודה\s+שיתופית|מנורה|הראל|הפניקס|מגדל|כלל\s|לאומי|דיסקונט|הפועלים|מזרחי|הבינלאומי|אלטשולר|מור\s|"
                     r"מיטב|ילין|אנליסט|פסגות|אקסלנס|רשות|משרד\s|ממשלת|עיריית|מינהל")
STOP = {"של", "את", "עם", "על", "ידי", "ע\"י", "החברה", "חברה", "חברת", "ה", "ו", "the", "of", "and", "ב", "מ", "כי", "אשר",
        "להלן", "לרבות", "התקשרות", "הסכם", "בהסכמים", "בהסכם", "תקופת", "הדוח", "אישור", "שונה", "שמה", "באמצעות", "דרך", "מניות", "הון", "בעלי", "בעלת", "המניות", "%"}


def norm(s):
    s = re.sub(r"[\"״'׳`’]", "", s.lower())
    s = re.sub(r"[\.,\-–—()\[\]/\\:;]", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def page_texts(path):
    try:
        return gzip.open(path, "rt", encoding="utf-8").read().split("\f")
    except OSError:
        return []


def git_old(repo, rel):
    """קובץ מהחבילה הישנה (ה-commit האחרון בענף, לפני הבנייה מחדש)."""
    r = subprocess.run(["git", "show", "HEAD:" + rel], cwd=repo, capture_output=True)
    return r.stdout if r.returncode == 0 else None


def names_in(text, company=""):
    out = []
    for m in NAME.finditer(text):
        words = [re.sub(r"^[\d.,()\[\]\-]+", "", w) for w in re.split(r"\s+", m.group(1).strip())]
        words = [w for w in words if w]
        # זנב השם (עד 2 מילים לפני צורת ההתאגדות) - שורות תרשים שבורות מכניסות זבל מתיבה קודמת לתחילת ההתאמה
        words = [re.sub(r"^[בלמהוכש]+(?=[A-Za-z])", "", w) for w in words]      # "בDoral" -> "Doral"
        suf = m.group(0)[len(m.group(1)):].strip()
        if re.search(r"[A-Za-z]", suf):
            # צורה לועזית: רק רצף המילים הלטיניות שלפניה, כל אחת באות גדולה / ספרה ("Statement of Inc" - לא)
            run = []
            for w in reversed(words):
                if not re.match(r"[A-Z0-9&]", w):
                    break
                run.insert(0, w)
            words = run
        words = [w for w in words if w not in STOP and not re.fullmatch(r"[\d.,%]+", w)]
        if not words:
            continue
        tail = words[-2:] if len(words) >= 2 else words
        full = " ".join(words) + " " + suf
        if SKIP.search(full):
            continue
        cm = COUNTER.search(m.group(0))
        if cm and norm(cm.group(0)) not in norm(company):
            continue
        core = norm(" ".join(tail))
        if any(difflib.SequenceMatcher(None, core.replace(" ", ""), "".join(norm(cn).split()[-len(core.split()) - 1:-1]
                                                                             if norm(cn).endswith(" בעמ") else norm(cn).split()[-len(core.split()):])).ratio() > 0.8
               for cn in company.split("|") if cn.strip()):
            continue                     # שם החברה המדווחת (גם בשגיאת הקלדה: "מתחדעוות")
        if len(core.replace(" ", "")) < 3 or all(w in STOP or w in GENERIC for w in core.split()):
            continue                     # שבר של שם ("פיתוח נדלן בע"מ" כשתחילת השם בשורה אחרת)
        if re.fullmatch(r"[a-z ]+", core) and not any(w[:1].isupper() for w in tail):
            continue                     # משפט באנגלית ("Country of Inc", "immaterial. P. Inc")
        out.append((core, re.sub(r"\s+", " ", full).strip()))
    return out


BIO = re.compile(r"ניסיון\s+(?:עסקי|תעסוקתי)|השכלה|תקנה\s+26\b|דירקטור(?:ית)?\s+(?:חיצוני|בלתי\s+תלוי)|מכהן\s+כ|בחמש\s+השנים\s+האחרונות")
TABU = re.compile(r"הערת\s+אזהרה|נסח\s+(?:טאבו|רישום)|לשכת\s+רישום\s+המקרקעין")
MIXED = re.compile(r"[\u05d0-\u05ea].*\b[a-z]{2,5}\b|\b[a-z]{2,5}\b.*[\u05d0-\u05ea]")   # עברית + מילה לטינית קטנה = OCR שבור


def covered(core, blob):
    """השם כבר בתוצאה - גם בלי אות שימוש בתחילתו (במ.ג.י.ע -> מ.ג.י.ע, לטריגולד -> טריגולד)."""
    if core in blob:
        return True
    w = core.split(" ")
    if w and len(w[0]) > 2 and w[0][0] in "בלמהוכש" and " ".join([w[0][1:]] + w[1:]) in blob:
        return True
    # זנב שבור בתרשים / משפט ("מניבים טרבלסי"): המילה האחרונה ייחודית (לא "נדלן" / "החזקות") וכבר בתוצאה כמילה שלמה
    return len(w) > 1 and len(w[-1]) >= 4 and w[-1] not in GENERIC and re.search(r"(?<!\w)" + re.escape(w[-1]) + r"(?!\w)", blob) is not None


GENERIC = set("נדלן החזקות אחזקות השקעות נכסים פרויקטים פרוייקטים ישראל אנרגיה ניהול שירותים מימון תעשיות בניה בנייה "
              "שירותי יזום ייזום מסחר סחר אגירה סולאר סולארי סולאריים טכנולוגיות פיתוח הנדסה מגורים מבנים ביטוח הון קרן גמל "
              "holdings holding properties property investments investment capital energy management finance group "
              "international israel real estate partners fund solar owner llc".split())


def full_company(res):
    rc = res.get("reporting_company") or res.get("company") or ""
    return rc.get("name", "") if isinstance(rc, dict) else str(rc)


def compare(rid, packs_dir, results_dir):
    root = os.path.join(packs_dir, rid)
    man = json.load(open(os.path.join(root, "manifest.json"), encoding="utf-8"))
    repo = os.path.dirname(os.path.abspath(packs_dir))
    raw = git_old(repo, f"packs/{rid}/manifest.json")
    old = json.loads(raw) if raw else {}
    oldf = {f["name"]: f for f in old.get("files") or []}
    try:
        res = json.load(open(os.path.join(results_dir, rid + ".json"), encoding="utf-8"))
    except (OSError, ValueError):
        return None
    blob = norm(json.dumps(res, ensure_ascii=False) + " " + str(man.get("company") or ""))
    found, pages = {}, {}
    # (24/12) דוחות שינוי שצורפו עכשיו (לא היו בחבילה) - redo מסוג changes, בלי קשר לשמות
    new_chg = [f["name"] for f in man.get("files") or [] if "_c" in f["name"] and f["name"] not in oldf]
    for f in man.get("files") or []:
        nm = f["name"]
        if nm in new_chg:
            continue
        sec = f.get("sections") or {}
        new_all = {int(p) for k in SEC for p in sec.get(k) or []}
        o = oldf.get(nm)
        if o is None:
            cand = set(new_all)                       # קובץ חדש בחבילה - כל עמודי החלקים שלו
            old_txt = []
        else:
            osec = o.get("sections") or {}
            old_all = {int(p) for k in SEC for p in osec.get(k) or []}
            cand = (new_all - old_all) | ({int(p) for p in sec.get("charts") or []} - {int(p) for p in osec.get("charts") or []})
            ob = git_old(repo, f"packs/{rid}/text/{nm}.txt.gz")
            old_txt = gzip.open(io.BytesIO(ob), "rt", encoding="utf-8").read().split("\f") if ob else []
        txt = page_texts(os.path.join(root, "text", nm + ".txt.gz"))
        for p in range(1, len(txt) + 1):           # עמוד שקיבל טקסט עכשיו (OCR)
            if len(re.sub(r"\s", "", txt[p - 1])) >= 40 and (p > len(old_txt) or len(re.sub(r"\s", "", old_txt[p - 1])) < 40) and old_txt:
                cand.add(p)
        charts = {int(p) for p in sec.get("charts") or []}
        for p in sorted(cand):
            t = txt[p - 1] if 0 < p <= len(txt) else ""
            # (24/12) עמודי ביוגרפיות נושאי משרה (תקנה 26) ונסחי טאבו / הערות אזהרה - לא מקור להחזקות
            if p not in charts and (len(BIO.findall(t)) >= 2 or TABU.search(t)):
                continue
            hit = [full for core, full in names_in(t, str(man.get("company") or "") + "|" + full_company(res))
                   if not covered(core, blob) and not MIXED.search(full)]
            if not hit and p in charts and len(re.sub(r"\s", "", t)) < 40:
                hit = ["(עמוד תרשים בלי טקסט - תמונה)"]
            if hit:
                pages.setdefault(nm, []).append(p)
                for h in hit:
                    found.setdefault(h, f"{nm} p{p}")
    return man, found, pages, new_chg


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--list", required=True)
    ap.add_argument("--packs-dir", required=True)
    ap.add_argument("--results-dir", required=True)
    ap.add_argument("--redo-dir", required=True)
    a = ap.parse_args()
    ids = [x.strip() for x in open(a.list, encoding="utf-8") if x.strip()] if os.path.exists(a.list) else []
    os.makedirs(a.redo_dir, exist_ok=True)
    n_redo = 0
    for rid in ids:
        r = compare(rid, a.packs_dir, a.results_dir)
        if r is None:
            print(f"COMPARE {rid}: אין תוצאה / manifest - דילוג")
            continue
        man, found, pages, new_chg = r
        man["recheck_pages"] = {k: sorted(set(v)) for k, v in pages.items()}
        man["recheck_files"] = []
        with open(os.path.join(a.packs_dir, rid, "manifest.json"), "w", encoding="utf-8") as f:
            json.dump(man, f, ensure_ascii=False, indent=1)
        if not found and not new_chg:
            print(f"COMPARE {rid}: אין חדש")
            continue
        n_redo += 1
        names = list(found.items())[:60]
        print(f"COMPARE {rid}: {len(new_chg)} דוחות שינוי חדשים, {len(found)} שמות חדשים בעמודים {man['recheck_pages']}: "
              + "; ".join(f"{k} ({v})" for k, v in names[:8]))
        redo = {"created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
        if new_chg:
            redo.update({"kind": "changes", "reason": "new change reports attached to the pack (published after the pack was built, "
                         "or not attached before)", "added": "manifest.changes (new files: " + ", ".join(new_chg) + ")"
                         + (" + manifest.recheck_pages" if found else "")})
        else:
            redo.update({"reason": "pack rebuilt with the current builder; new section pages contain names that are not in the result",
                         "added": "manifest.recheck_pages"})
        if found:
            redo["new_names"] = [{"name": k, "where": v} for k, v in names]
        with open(os.path.join(a.redo_dir, rid + ".json"), "w", encoding="utf-8") as f:
            json.dump(redo, f, ensure_ascii=False, indent=1)
    print(f"COMPARE: {len(ids)} נבנו מחדש, {n_redo} עם ממצא -> redo")


if __name__ == "__main__":
    main()
