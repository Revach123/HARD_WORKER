# -*- coding: utf-8 -*-
"""
work_pack.py - חבילת עבודה לכל דוח (בלי AI): הסוכן מקבל אותה מוכנה ולא מוריד / מחפש בעצמו.

לכל דוח (report_id מתוך selection_plan.json - הדוח השנתי + קבצים נוספים):
  packs/<report_id>/manifest.json   - קבצים, מספר עמודים, ומיקום החלקים הייעודיים:
        reg11 (תקנה 11), reg12 (תקנה 12), reg26 (דירקטורים - להחרגה), charts (תרשימי החזקות),
        fs_notes (ביאור חברות מוחזקות / מאוחדות / כלולות / ישויות הקבוצה), exhibit21 (רשימת חברות בנות באנגלית)
  packs/<report_id>/pages/<file>_p<N>.txt  - טקסט עמודי החלקים (+-1), במצב layout ובמצב רגיל
  packs/<report_id>/text/<file>.txt.gz      - כל הטקסט של הקובץ (עמודים מופרדים ב-\\f) - לחיפוש
  packs/<report_id>/images/<file>_p<N>_<k>.png - התמונות המקוריות המוטמעות בעמודי תרשים (חדות יותר מרינדור)
  packs/<report_id>/render/<file>_p<N>.jpg      - רינדור עמודי התרשים ב-200dpi

הרצה:  python work_pack.py --reports 1730567,1728200 [--pdf-dir DIR] [--out packs]
"""
import argparse
import gzip
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unicodedata

BIDI = re.compile("[‎‏‪-‮⁦-⁩]")


def norm(t):
    t = BIDI.sub("", unicodedata.normalize("NFKC", t or ""))
    # גופן שבו נ ממופה ל-"ð" (ווישור, אאורה) - רק בתוך / ליד אותיות עבריות
    t = re.sub(r"ð(?=[\u05d0-\u05ea\s\"'״])|(?<=[\u05d0-\u05ea])ð", "נ", t)
    # גופן שבו נ ממופה לתו פרטי (U+F8FF ודומיו באזור הפרטי) - ישרס "תק\uf8ffה - 26", איביאי "פתרו\uf8ffות"
    return re.sub(r"(?<=[\u05d0-\u05ea])[\ue000-\uf8ff]|[\ue000-\uf8ff](?=[\u05d0-\u05ea])", "נ", t)


def both(t):
    """טקסט + השורות בהיפוך (עברית בסדר חזותי בחלק מהקבצים)."""
    return t + "\n" + "\n".join(line[::-1] for line in t.splitlines())


def pdftotext_pages(path, layout):
    args = ["pdftotext", "-q"] + (["-layout"] if layout else []) + [path, "-"]
    out = subprocess.run(args, capture_output=True, timeout=600).stdout.decode("utf-8", "replace")
    parts = out.split("\f")
    if len(parts) > 1 and not parts[-1].strip():
        parts = parts[:-1]          # pdftotext מסיים כל עמוד ב-\f - האיבר האחרון ריק (עמוד מדומה: "עמוד תרשים" בלי render - 1736400)
    return [norm(p) for p in parts]


def garbled(raw):
    """שכבת טקסט שאינה ניתנת לפענוח (אנלייט: קידוד גופן לכל עמוד - תווי בקרה וספרות במקום אותיות)."""
    x = re.sub(r"\s", "", raw or "")
    if len(x) < 150:
        return False
    letters = len(re.findall(r"[A-Za-z\u05d0-\u05ea]", x))
    ctrl = len(re.findall(r"[\x00-\x08\x0b-\x1f\x7f-\x9f\xff]", x))
    # רק תווי בקרה - טבלה מספרית רגילה (מעט אותיות) אינה משובשת, ו-OCR היה מקלקל את הטקסט התקין שלה
    if ctrl / len(x) > 0.05 or (letters / len(x) < 0.1 and ctrl / len(x) > 0.01):
        return True
    # עמוד ארוך שנשארו בו כמעט רק ספרות ופיסוק (1731523_c0 עמ' 2-17: גופן עברי בלי מיפוי - האותיות נשמטו). טבלה כספית
    # רגילה - יש בה כותרות ושמות סעיפים באותיות (מעל 2%)
    return len(x) >= 300 and letters / len(x) < 0.02


def blank_page(path, p):
    """עמוד ריק (לבן) כשמציירים אותו ב-30dpi: פחות מ-0.3% פיקסלים כהים. שגיאה - נחשב לא ריק (עדיף OCR מיותר)."""
    try:
        from PIL import Image
        with tempfile.TemporaryDirectory() as td:
            base = os.path.join(td, "b")
            subprocess.run(["pdftoppm", "-f", str(p), "-l", str(p), "-r", "30", "-gray", "-png", "-singlefile", path, base],
                           capture_output=True, timeout=60)
            im = Image.open(base + ".png").convert("L")
            px = im.getdata()
            dark = sum(1 for v in px if v < 160)
            return dark / max(1, len(px)) < 0.003
    except Exception:
        return False


def ocr_pages(path, pages, max_pages=400):
    """OCR (tesseract heb+eng) לעמודים שהטקסט שלהם משובש: {page: text}. בלי tesseract - {}."""
    if not shutil.which("tesseract") or not pages:
        return {}
    from concurrent.futures import ThreadPoolExecutor
    # tesseract בתהליכון אחד: 4 עמודים במקביל עם OpenMP = 31 דקות ל-4 עמודים במקום 3 שניות (09/12: כל העמודים נפלו ב-timeout)
    env = {**os.environ, "OMP_THREAD_LIMIT": "1"}

    def one(p):
        # עמוד שנכשל (timeout / תמונה פגומה) - בלי OCR, ולא מפיל את כל ההרצה (06:36 29/11: הרצת v13 נפלה כאן)
        try:
            with tempfile.TemporaryDirectory() as td:
                base = os.path.join(td, "p")
                subprocess.run(["pdftoppm", "-f", str(p), "-l", str(p), "-r", "200", "-gray", "-png", "-singlefile", path, base],
                               capture_output=True, timeout=120)
                r = subprocess.run(["tesseract", base + ".png", "-", "-l", "heb+eng", "--psm", "3"], capture_output=True, timeout=180, env=env)
                return p, norm(r.stdout.decode("utf-8", "replace"))
        except Exception as ex_:
            try:      # ניסיון שני ב-150dpi (עמודים כבדים נכשלו ב-timeout - 1731767, 1731356)
                with tempfile.TemporaryDirectory() as td:
                    base = os.path.join(td, "p")
                    subprocess.run(["pdftoppm", "-f", str(p), "-l", str(p), "-r", "150", "-gray", "-png", "-singlefile", path, base],
                                   capture_output=True, timeout=240)
                    r = subprocess.run(["tesseract", base + ".png", "-", "-l", "heb+eng", "--psm", "3"], capture_output=True, timeout=300, env=env)
                    return p, norm(r.stdout.decode("utf-8", "replace"))
            except Exception:
                print(f"  OCR {os.path.basename(path)} p{p}: {type(ex_).__name__} - בלי OCR")
                return p, None
    with ThreadPoolExecutor(4) as ex:
        return {p: t for p, t in ex.map(one, pages[:max_pages]) if t and t.strip()}


ENT = re.compile(r'בע"?מ|בע״מ|שותפות|\bLtd\b|\bLimited\b|\bLLC\b|\bInc\b|\bB\.?V\b|\bGmbH\b|\bS\.?A\b|\bL\.?P\b|'
                 r'\bS\.?R\.?L\b|\bsp\.? z|\bPLC\b|\bCorp|\bAG\b|\behf\b|\bd\.o\.o|\bOy\b|\bApS\b|\bA/S\b|\bKft\b|\bS\.?à\.?r\.?l|\bPty\b|\bN\.?V\b', re.I)
REG11 = re.compile(r"Regulation[ \t]+11\b|תקנה[ \t]*[:\-–]?[ \t]*11(?!\d)|(?<![\d.])11[ \t]*:?[ \t]*תקנה|רשימת\s+(?:ה)?השקעות\s+בחברות|השקעות\s+בחברות[- ]בת\s+ו(?:ב)?חברות\s+כלולות", re.I)
REG12 = re.compile(r"תקנה[ \t]*[:\-–]?[ \t]*12(?!\d)|(?<![\d.])12[ \t]*:?[ \t]*תקנה|שינויים\s+בהשקעות\s+בחברות", re.I)
REG26 = re.compile(r"תקנה[ \t]*[:\-–]?[ \t]*26(?!\d)|(?<![\d.])26[ \t]*:?[ \t]*תקנה|הדירקטורים\s+של\s+התאגיד", re.I)
# "תרשים חברות מוחזקות עיקריות" (לאומי), "תרשים ההחזקות", "תרשים מבנה" - כל "תרשים" שאחריו מילה על החזקות / חברות / הקבוצה
CHART = re.compile(r"תרשים\s+(?:ה)?מתאר\s+את\s+(?:ה)?(?:מבנה|[אה]חזקות)|עץ\s+(?:ה)?[אה]חזקות|(?:תרשים|מבנה)\s+(?:של\s+)?(?:ה)?(?:[אה]חזקות|החזקות|אחזקות|הקבוצה|התאגיד|חברות|השקעות)|תרשים\s+(?:ה)?מבנה|"
                   # (23/12) "תרשים המבנה הארגוני" (1731798), "מבנה הפעילות של הקבוצה" (1732608), "להלן תרשים המפרט את
                   # אופן ההחזקה" (1733073)
                   r"מבנה\s+(?:ה)?פעילות\s+(?:של\s+)?(?:ה)?(?:קבוצה|חברה|תאגיד)|תרשים\s+(?:ה)?(?:מפרט|מציג)\s+את|"
                   r"Organi[sz]ational\s+(?:Structure|chart)|Holdings?\s+structure|Group\s+structure|Structure\s+chart|"
                   r"chart\s+of\s+(?:the\s+)?(?:holdings?|group|corporate)", re.I)
# תרשים שממשיך בעמוד הבא ("פירוט בעמוד הבא" - אשטרום, שיכון ובינוי)
CONT = re.compile(r"(?:פירוט|המשך|ראו|ראה|יפורט)\s+(?:ה?תרשים\s+)?ב?עמוד\s+הבא|בעמוד\s+הבא|continued\s+on\s+(?:the\s+)?next\s+page", re.I)
NOTE = re.compile(r"זכויות\s+בישויות\s+אחרות|ישויות\s+עיקריות\s+ב(?:ה)?קבוצה|מידע\s+בדבר\s+חברות\s+(?:ה)?(?:בנות|כלולות|מוחזקות)|(?:לשותפות|לחברה|לקבוצה)\s+החזקות\s+ב(?:מספר\s+)?(?:תאגידים|חברות)|טבלת\s+(?:ה)?[אה]חזקות|נספח\s+(?:ה)?[אה]חזקות|נספח\s+(?:ה)?חברות\s+(?:ה)?(?:מוחזקות|בנות|כלולות|מאוחדות)|רשימת\s+(?:ה)?תאגידים\s+(?:ה)?מוחזקים|"
                  r"רשימת\s+(?:ה)?(?:חברות|שותפויות)(?:\s+ו(?:ה)?(?:חברות|שותפויות))?\s+(?:ה)?מוחזקות|רשימת\s+(?:ה)?חברות\s+(?:ה|ב)?קבוצה|חברות\s+הקבוצה|חברות\s+מאוחדות|חברות\s+בנות\s+מהותיות|חברות\s+מוחזקות|ישויות\s+הקבוצה|השקע(?:ה|ות)\s+ב(?:חברות|ישויות)\s+(?:ה)?(?:מוחזקות|כלולות|בנות|מאוחדות)|פירוט\s+(?:ה)?ישויות\s+(?:ה)?מאוחדות|רשימת\s+(?:ה)?חברות\s+(?:ה)?בנות|פירוטים\s+בדבר\s+חברות\s+מאוחדות|מידע\s+נוסף\s+בדבר\s+חברות\s+(?:ה)?מאוחדות|הרכב\s+(?:ה)?קבוצה|הרכב\s+(?:ה)?השקעה\s+בחברות|השקעות\s+(?:ה)?מטופלות\s+בשווי\s+הוגן|פרטים\s+על\s+(?:ה)?חברות\s+(?:ה)?בנות|"
                  r"חברות\s+כלולות|חברות\s+(?:ה)?מוחזקות\s+(?:על\s+ידי\s+החברה\s+|ע\"י\s+החברה\s+)?במישרין|פירוט\s+החברות|רשימת\s+(?:ה)?חברות\s+(?:ה)?מאוחדות|נספח\s+לב(?:י)?אורים|פרטים\s+על\s+(?:ה)?חברות\s+(?:ה)?מוחזקות|"
                  r"השקעות?\s+(?:ב)?(?:נכסים\s+פיננסי?ים\s+)?(?:ה)?(?:נמדדים|נמדדות|מטופלות)\s+(?:ב|לפי\s+)(?:שווי\s+הוגן|שיטת\s+השווי\s+המאזני)|Principal\s+subsidiaries|List\s+of\s+(?:the\s+)?(?:group\s+entities|subsidiaries)|Significant\s+subsidiaries|Investments?\s+in\s+(?:subsidiaries|investees|associates)", re.I)
EXH = re.compile(r"Exhibit\s+(?:21|8)(?:\.1)?\b[^\n]{0,80}|List\s+of\s+(?:Significant\s+)?Subsidiaries|Subsidiaries\s+of\s+the\s+(?:Company|Registrant)", re.I)
PCT = re.compile(r"\d[\d.,]*\s*%|%\s*\d")
# ביטוי כללי שמופיע גם בגוף הטקסט (מדיניות חשבונאית, דוח סקירה): "כל אחת מחברות הקבוצה", "וחברות מאוחדות" - נחשב ביאור
# רק בכותרת העמוד (מישורים עמ' 144, ישרס דוח רבעון עמ' 26)
NOTE_GENERIC = re.compile(r"חברות\s+(?:ה|ב)?קבוצה|חברות\s+מאוחדות|חברות\s+כלולות|חברות\s+מוחזקות")
# דוח רואה החשבון (ביקורת / סקירה) - לא ביאור ולא רשימת החזקות
AUDIT = re.compile(r"דוח\s+(?:סקירה\s+של\s+)?רואה\s+החשבון|סקרנו\s+את\s+(?:ה)?מידע|ביקרנו\s+את\s+(?:ה)?(?:דוחות|מאזנים)|"
                   r"Report\s+of\s+Independent\s+Registered", re.I)
# רשימת ההחזקות מחוץ לתקנה 11 (תקנה 11 מפנה אליה): "27. חברות בנות וקשורות" בפרק א' (יוניברסל), "נספח ב' - השקעות
# בחברות הבת מהותיות" (אפריקה מגורים), "שיעור החזקות החברה בחברות בנות"
HOLD_LIST = re.compile(r"חברות\s+(?:ה)?(?:בנות|בת)\s+ו(?:ה)?(?:חברות\s+)?(?:ה)?(?:קשורות|כלולות)|שיעור\s+(?:ה)?החזקות\s+(?:ה)?חברה\s+בחברות|"
                       r"השקעות\s+בחברות\s+(?:ה)?(?:בת|בנות)\s+(?:ה)?מהותיות|"
                       # (23/12) בתשקיף: "פרטים בדבר חברות בנות וקשורות" (1767283 עמ' 510, 1745130 סעיף 6.21 עמ' 306),
                       # "ריכוז נתונים אודות חברות בנות"
                       r"פרטים\s+(?:בדבר|אודות|על)\s+(?:ה)?חברות\s+(?:ה)?(?:בת|בנות)|ריכוז\s+נתונים\s+(?:אודות|על|בדבר)\s+(?:ה)?חברות\s+(?:ה)?(?:בת|בנות)")
# הפניה מעמוד תקנה 11: "ראו נספח ב'" / "ראו סעיף 26 לפרק א'"
REF_APPX = re.compile(r"(?:ראו|ראה|מצורף|ב)\s*נספח\s+([א-ת])(?=['׳\s.,)])")
REF_SEC = re.compile(r"(?:ראו|ראה)\s+סעיף\s+(\d{1,2})\s*(?:ל|ב)?פרק\s+א")
# תת-כותרת ממוספרת של תרשים ("20.2 תרשים אחזקות מג'יק") - עמוד תרשים גם כשהתרשים באמצע עמוד מלא טקסט
CHART_SUB = re.compile(r"(?:^|\n)[ \t]*\.?\d{1,2}(?:\.\d{1,2}){0,3}\.?\s*(?:להלן[ \t]+)?(?:" + CHART.pattern + r")", re.I)
# כותרת "החזקות החברה" / "מבנה ההחזקות" בראש העמוד + הרבה אחוזים = תרשים בטקסט וקטורי (נתנאל: "4. החזקות החברה (100%)")
CHART_HOLD = re.compile(r"(?:^|\n)[ \t]*\.?\d{0,2}\.?[ \t]*(?:ה)?[אה]חזקות[ \t]+(?:ה)?(?:חברה|קבוצה|תאגיד)")
# טבלאות החזקות נוספות: "שם החברה / סכום ההשקעה" (השקעות בפרק א'), טבלת רכישות ("החברה/הפעילות הנרכשת")
TABLES = re.compile(r"שם\s+(?:ה)?חברה\s*/?\s*(?:ה)?סכום\s+(?:ה)?השקעה|(?:החברה|הפעילות|החברות)\s*/\s*(?:ה)?(?:פעילות|חברה)\s+(?:ה)?נרכשת|"
                    r"חברות\s+שנרכשו|טבלת\s+(?:ה)?רכישות|Subsidiaries\s+acquired|"
                    r"(?:ה)?מחזיקים\s+(?:ה)?נוספים\s+ב(?:חברות|תאגידים)|"     # (23/12) טבלת 6.1.7(ב) - 1744222 עמ' 191, 1726223 עמ' 11
                    r"שם\s+חברת\s+(?:ה)?נכס|שיעור\s+(?:ה)?החזקה\s+של\s+(?:ה)?חברה\s+(?:ה)?בת|פרטים\s+על\s+(?:ה)?חברות\s+(?:ה)?מוחזקות|"
                    r"השקעות\s+(?:ה)?מטופלות\s+לפי\s+שיטת\s+השווי\s+המאזני")
# כותרת ביאור (גם כשהשמות בטבלה קצרים, בלי בע"מ - אברא "ביאור 9 - זכויות בישויות אחרות")
NOTE_HEAD = re.compile(r"ב(?:י)?אור\s*[-–]?\s*\d{1,2}[א-ת]?\d?\s*[-–:]?\s*(?:" + NOTE.pattern + r"|חברות\s+(?:ה)?(?:בנות|בת)\b|מידע\s+בדבר\s+חברות)", re.I)
# תת-כותרת "2. חברות בת" בביאור הכללי (אברא ביאור 1א2) - שורה שכולה הכותרת
GROUP_LINE = re.compile(r"^[ \t.\d()א-ו]{0,6}חברות\s+(?:ה)?(?:מאוחדות|כלולות|מוחזקות)(?:\s+[^\n:]{0,30})?[ \t]*:[ \t]*$", re.M)
SUBS_LINE = re.compile(r"^[ \t.\d()א-ו]{0,6}חברות\s+(?:ה)?(?:בת|בנות)(?:\s+ו(?:חברות\s+)?(?:קשורות|כלולות))?[ \t]*:?[ \t]*$", re.M)
# ביאורים בדוח באנגלית (10-K / 20-F): הביאור הכללי, צירופי עסקים, השקעות, איחוד
NOTE_EN = re.compile(r"(?:\bNOTE\s+\d{1,2}|^[ \t]*\d{1,2}\.)\s*[-–:.]?\s*[^\n]{0,60}?(?:ORGANI[SZ]ATION|DESCRIPTION\s+OF\s+(?:THE\s+)?BUSINESS|"
                     r"BUSINESS\s+COMBINATIONS?|ACQUISITIONS?|PRINCIPLES\s+OF\s+CONSOLIDATION|SUBSIDIARIES|INVESTMENTS?\s+IN|SUBSEQUENT\s+EVENTS?)[^\n]{0,40}$", re.I | re.M)


def image_list(path, first, last):
    """תמונות מוטמעות בעמודים (pdfimages -list): [(page, num, w, h)]."""
    try:
        out = subprocess.run(["pdfimages", "-list", "-f", str(first), "-l", str(last), path],
                             capture_output=True, timeout=120).stdout.decode("utf-8", "replace")
    except subprocess.TimeoutExpired:
        return []
    res = []
    for line in out.splitlines()[2:]:
        f = line.split()
        if len(f) > 4 and f[0].isdigit():
            res.append((int(f[0]), int(f[1]), int(f[3]), int(f[4])))
    return res


def vector_chart(raw):
    """עמוד שנראה כמו תרשים החזקות וקטורי: לפחות 15 שורות לא ריקות, רובן קצרות (תיבות), ולפחות 3 אחוזים / מספרים עשרוניים."""
    lines = [x.strip() for x in raw.splitlines() if x.strip()]
    if len(lines) < 15:
        return False
    short = sum(1 for x in lines if len(x) <= 14)
    nums = len(re.findall(r"\d\s*%|%\s*\d|\b\d{1,3}\.\d{1,2}\b", raw))
    words = sum(1 for x in lines if re.search(r"[א-תA-Za-z]{2,}", x))           # תיבות = שמות; טבלה כספית = מספרים
    pct = len(re.findall(r"%", raw))
    big = len(re.findall(r"\d{1,3}(?:,\d{3})+", raw))                           # סכומים (1,234,567) - טבלה כספית
    return short / len(lines) >= 0.65 and nums >= 3 and words / len(lines) >= 0.55 and pct >= 2 and big <= 3


HOLD_CHG = re.compile(r"שיעור\s+(?:ה)?החזק|חברה\s+כלולה|הגדיל[הו]?\s+את\s+(?:שיעור\s+)?(?:ה)?החזק|השלמת\s+(?:ה)?(?:רכישה|עסקה|מיזוג)|"
                      r"(?:מכר|רכש)(?:ה|ו)?\s+(?:את\s+)?(?:מלוא\s+|כל\s+)?(?:ה)?(?:החזק|זכויות|מניות)|צירו(?:ף|פי)\s+עסקים")


def small_vector_chart(raw):
    """תרשים וקטורי קטן (תעוזה עמ' 8: 6 תיבות) - עמוד קצר, רוב השורות קצרות, לפחות 3 אחוזים."""
    lines = [x.strip() for x in raw.splitlines() if x.strip()]
    if not 6 <= len(lines) < 15 or len(raw.strip()) > 900:
        return False
    short = sum(1 for x in lines if len(x) <= 30)
    return short / len(lines) >= 0.6 and len(re.findall(r"%", raw)) >= 3


def chart_like(raw):
    """עמוד שכולו תיבות תרשים: הרבה אחוזים וישויות, רוב השורות קצרות (1735693 עמ' 121-122, 1733073 עמ' 13 / 21)."""
    lines = [x.strip() for x in raw.splitlines() if x.strip()]
    if len(lines) < 8:
        return False
    t = both(raw)
    short = sum(1 for x in lines if len(x) <= 40) / len(lines)
    big = len(re.findall(r"\d{1,3}(?:,\d{3})+", raw))
    # (23/12, הבעלים: "עדיף לקחת סיכון להוסיף דפים לא קשורים, מאשר לפספס דף חשוב") - בלי סינון נוסף; טבלת מחזיקים /
    # פרויקטים עם אחוזים שאחרי תרשים נכנסת גם היא
    return vector_chart(raw) or small_vector_chart(raw) or (
        short >= 0.75 and len(re.findall(r"%", raw)) >= 4 and len(ENT.findall(t)) >= 3 and big <= 3)


def locate(pages):
    """pages: [(raw, layout)] -> {section: [page numbers 1-based]}."""
    n = len(pages)
    sec = {k: set() for k in ("reg11", "reg12", "reg26", "charts", "fs_notes", "exhibit21", "tables")}
    for i, (raw, lay) in enumerate(pages):
        t = both(raw + "\n" + lay)
        ent = len(ENT.findall(t))
        pct = len(PCT.findall(t))
        head = "\n".join(raw.strip().splitlines()[:12])            # כותרת העמוד
        headb = both(head)
        audit = bool(AUDIT.search(both("\n".join(raw.strip().splitlines()[:25]))))
        # עמוד שבראשו תקנה 12 / 13 ("שינויים בהשקעות בחברות בת ובחברות כלולות", "הכנסות של חברות בת וחברות כלולות") אינו
        # תקנה 11, אלא אם גם תקנה 11 בראשו במפורש (ניו-מד עמ' 471)
        not11 = bool(REG12.search(headb) or re.search(r"תקנה[ \t]*[:\-–]?[ \t]*13(?!\d)", headb)) and \
            not re.search(r"תקנה[ \t]*[:\-–]?[ \t]*11(?!\d)", headb)
        if not11:
            pass
        elif REG11.search(t) and (ent >= 3 or pct >= 3):
            sec["reg11"].add(i)
        elif REG11.search(headb) and not REG12.search(headb):
            # כותרת תקנה 11 בראש העמוד, והטבלה תמונה / טקסט מפורק (ישרוטל עמ' 161) - העמוד וההמשך שלו
            sec["reg11"].add(i)
            for j in range(i + 1, min(n, i + 4)):
                if len(pages[j][0].strip()) < 700 or len(ENT.findall(both(pages[j][0]))) >= 4:
                    sec["reg11"].add(j)
                else:
                    break
        # כותרת תקנה 11 בתחתית העמוד והטבלה בעמוד הבא (1736197 עמ' 307-310) - העמוד, וההמשך נוסף בלולאת "המשך טבלה"
        if i not in sec["reg11"] and not not11 and i + 1 < n:
            tail = [ln for ln in raw.strip().splitlines()[-8:] if ln.strip()]
            if any(REG11.search(both(ln)) and len(ln.strip()) < 200 and not re.search(r"ראו|ראה|כאמור|בהתאם\s+ל", ln) for ln in tail):
                nxt = both(pages[i + 1][0] + "\n" + pages[i + 1][1])
                if len(ENT.findall(nxt)) >= 3 or len(PCT.findall(nxt)) >= 3 or re.search(r"שם\s+(?:ה)?חברה", nxt):
                    sec["reg11"].update((i, i + 1))
        if REG12.search(headb) or (REG12.search(t) and ent >= 2):
            sec["reg12"].add(i)
        if any(re.match(r"\s*[\d.()]{0,6}\s*(?:" + REG26.pattern + r")", ln) for ln in headb.splitlines()) or \
                re.search(r"תק(?:נ)?ה\s*[:\-–]?\s*26(?!\d)\s*[:\-–]?\s*הדירקטורים", headb):
            sec["reg26"].add(i)
        # כותרת תרשים בראש העמוד - עמוד תרשים גם כשיש בו עוד טקסט (דיסקונט עמ' 303: "תרשים מבנה האחזקות של בנק דיסקונט"
        # ואחריו פרק על השליטה בבנק; התרשים יכול להיות וקטורי - בלי תמונה מוטמעת)
        if CHART.search(t) and (ent >= 3 or len(raw.strip()) < 400 or CHART.search(headb) or pct >= 3) :
            sec["charts"].add(i)
        nums = len(re.findall(r"(?<![\d.,])(?:100(?:\.0+)?|[1-9]\d(?:\.\d+)?)(?![\d,])", t))   # טבלת אחוזים בלי % ליד כל מספר
        specific = any(not NOTE_GENERIC.fullmatch(m.group(0)) for m in NOTE.finditer(t))
        if audit:
            pass
        elif specific and ent >= 5 and (pct >= 3 or ("%" in t and nums >= 8)):
            sec["fs_notes"].add(i)
        elif any(not NOTE_GENERIC.fullmatch(m.group(0)) for m in NOTE.finditer(headb)) and ent >= 3 and not audit:
            sec["fs_notes"].add(i)      # כותרת הביאור / הנספח בראש העמוד (ישרוטל "זכויות בישויות אחרות", סקופ "רשימת חברות הקבוצה")
        if EXH.search(t) and ent >= 8:
            sec["exhibit21"].add(i)
        if CHART_SUB.search(raw) or (CHART_HOLD.search(head) and pct >= 5):
            sec["charts"].add(i)
        if TABLES.search(t) and (ent >= 2 or pct >= 2 or len(re.findall(r"20\d\d", t)) >= 4):
            sec["tables"].add(i)
        hold_head = any(re.match(r"\s*[\d.()א-ת']{0,6}\s*(?:" + HOLD_LIST.pattern + r")", ln) for ln in headb.splitlines())
        if hold_head and (ent >= 2 or pct >= 3) and not not11 and not audit:
            sec["reg11"].add(i)
        # ביאור 1 "כללי" / צירופי עסקים / אירועים מהותיים בראש העמוד (דוח רבעוני: גוטו c0 עמ' 30 "באור - :1 / כללי") - שם החברות
        # הבנות והרכישות של התקופה; לא בעמוד דוח הסקירה של רואה החשבון
        h6 = [x.strip() for x in raw.strip().splitlines()[:7]]
        if not audit and any(re.search(r"ב(?:י)?אור", x) for x in h6) and any(
                len(x) <= 70 and re.match(r"(?:[א-ו\d]{1,2}[ .)]\s*)?(?:כללי\s*(?:\(המשך\))?\s*:?$|צירו(?:ף|פי)\s+עסקים|"
                                         r"אירועים\s+(?:מהותיים|משמעותיים)|רכיש(?:ת|ות)\s+(?:חבר|פעילות|שליטה))", x)
                for x in h6):
            sec["fs_notes"].add(i)
        if audit:
            pass
        elif NOTE_HEAD.search(t) or (SUBS_LINE.search(raw) and "ביאור" in t and ent >= 3) or (NOTE_EN.search(raw) and ent >= 2) or \
                (GROUP_LINE.search(raw) and ent >= 8):      # (23/12) "חברות מאוחדות :" ומתחת רשימה (נספח בלי אות נ, 1744222)
            sec["fs_notes"].add(i)
    # ביאור באנגלית (10-K / 20-F) נמשך עד כותרת הביאור הממוספר הבא (פאלו אלטו: ביאור 8 Acquisitions בעמ' 125-135)
    NEXT_NOTE = re.compile(r"^[ \t]*(?:NOTE\s+)?\d{1,2}\.\s+[A-Z][A-Za-z ,&'-]{3,60}$", re.M)
    for i in sorted(p for p in sec["fs_notes"] if NOTE_EN.search(pages[p][0])):
        for j in range(i + 1, min(n, i + 12)):
            if NEXT_NOTE.search(pages[j][0]):
                break
            sec["fs_notes"].add(j)
    # הפניה מתקנה 11 לנספח / לסעיף בפרק א': העמוד שבכותרתו הנספח / הסעיף
    for i in sorted(sec["reg11"]):
        t = both(pages[i][0])
        for m in REF_APPX.finditer(t):
            hdr = re.compile(r"^\s*נספח\s+" + m.group(1) + r"\b", re.M)
            for j in range(n):
                if j != i and hdr.search("\n".join(pages[j][0].strip().splitlines()[:4])) and len(ENT.findall(both(pages[j][0]))) >= 3:
                    sec["reg11"].add(j)
        for m in REF_SEC.finditer(t):
            num = m.group(1)
            hdr = re.compile(r"(?:^|\n)\s*\.?\s*" + num + r"\s*\.?\s*[א-ת]")
            for j in range(min(i, n)):
                if hdr.search("\n".join(pages[j][0].strip().splitlines()[:6])) and len(ENT.findall(both(pages[j][0]))) >= 3:
                    sec["reg11"].add(j)
    # המשך טבלה: עמוד אחרי תקנה 11 / ביאור / exhibit עם הרבה ישויות - עד 4 עמודים
    for k in ("reg11", "fs_notes", "exhibit21", "tables"):
        for i in sorted(sec[k]):
            for j in range(i + 1, min(n, i + 5)):
                raw, lay = pages[j]
                t = both(raw + "\n" + lay)
                h8 = both("\n".join(raw.strip().splitlines()[:8]))
                if len(ENT.findall(t)) >= 4 and not (k == "reg11" and (REG12.search(h8) or REG26.search(h8) or
                                                                       re.search(r"^\s*נספח\s+[א-ת]", h8, re.M))):
                    sec[k].add(j)
                else:
                    break
    # תרשים: עמוד הכותרת + עמודים סמוכים כמעט בלי טקסט (תמונה) + העמוד שאחרי (הערות התרשים)
    for i in sorted(sec["charts"]):
        for j in (i - 1, i + 1, i + 2):
            if 0 <= j < n and (len(pages[j][0].strip()) < 400 or CHART.search(both(pages[j][0]))):
                sec["charts"].add(j)
    # (23/12) תרשים וקטורי שנמשך כמה עמודים אחרי עמוד השער / הכותרת ("נספח מבנה ההחזקות" ואחריו 2 עמודי תרשים, 1735693)
    for i in sorted(sec["charts"]):
        for j in range(i + 1, min(n, i + 8)):
            if j in sec["charts"]:
                continue
            if chart_like(pages[j][0]):
                sec["charts"].add(j)
            else:
                break
    return {k: sorted(p + 1 for p in v) for k, v in sec.items()}


# חברה דואלית (מדווחת גם ל-SEC): רשימת החברות הבנות שלה ב-EDGAR (Exhibit 21 / 8) - הסוכן משווה אליה
SEC_DUAL = re.compile(r"נאסד\"?ק|NASDAQ|NYSE|New\s+York\s+Stock\s+Exchange|Form\s+(?:20|10)-?[FK]\b|\b(?:20|10)-?[FK]\b|"
                      r"רשות\s+ניירות\s+ערך\s+האמריקאית|\bSEC\b|EDGAR", re.I)
SEC_FORM = re.compile(r"\b(?:20|10)[- ]?[FK]\b|\bF[- ]?20\b|\b6[- ]?K\b|Form\s+(?:20|10|6)", re.I)
TRANSL = re.compile(r"translat|תרגום|מתורגם", re.I)
PROSP = re.compile(r"תשקיף|prospectus", re.I)
NOTICE_TXT = re.compile(r"Publication\s+of\s+(?:the\s+)?Annual\s+Report|הודעה\s+על\s+פרסום\s+(?:ה)?דוח|has\s+been\s+published\s+today", re.I)
# (24/12) כותרת שאומרת שהדוח פורסם במקום אחר (אנרג'יאן 1736259: "הדוח הכספי לשנת 2025 ... פורסם באתר החברה"); מצגת למשקיעים (1741853)
NOTICE_TITLE = re.compile(r"פורס(?:ם|מו|מה)\s+באתר|published\s+on\s+the\s+(?:company'?s\s+)?website", re.I)
PRESENT = re.compile(r"^\s*מצגת|מצגת\s+(?:ל)?(?:שוק\s+ההון|משקיעים|למשקיעים)|investor\s+presentation", re.I)


def doc_kind(title, man, pack_dir=None):
    """סוג המסמך שבחבילה, לסוכן:
      "translation"  - תרגום (בדרך כלל חלקי) ולא הדוח המקורי (או.פי.סי: "Unofficial English translation of certain sections")
      "sec_notice"   - הודעה בלבד על הגשה ל-SEC (20-F / 10-K / 6-K), בלי רשימת החברות - הרשימה מ-EDGAR (Exhibit 8 / 21)
      "sec_filing"   - הטופס עצמו (20-F / 10-K) - רשימת החברות ב-Exhibit 8 / 21, לרוב רק הפניה אליו
      "notice"       - הודעה על פרסום הדוח במקום אחר
      "presentation" - מצגת למשקיעים
      "periodic"     - דוח תקופתי רגיל"""
    t = title or ""
    # עמודי המסמך הראשי בלבד (files[0]) - דוחות שינוי / תיקונים מצורפים לא הופכים הודעה של עמוד אחד ל"דוח" (1736259: 1 + 49)
    pages = ((man.get("files") or [{}])[0].get("pages") or 0) if man.get("files") else 0
    if TRANSL.search(t):
        return "translation"
    if SEC_FORM.search(t):
        return "sec_notice" if pages <= 15 else "sec_filing"
    if NOTICE_TITLE.search(t) and pages <= 5:
        return "notice"
    if PRESENT.search(t):
        return "presentation"    # מצגת למשקיעים ולא דוח (1741853 קבוצת נגב - הפכה למדווחת רק עם הנפקת אג"ח)
    if PROSP.search(t):
        return "prospectus"      # חברה חדשה בבורסה: התשקיף הוא המסמך היחיד עד הדוח התקופתי הראשון (1745109, 1745209)
    first = ""
    if pages <= 3 and pack_dir and man.get("files"):
        import gzip
        try:
            first = gzip.open(os.path.join(pack_dir, "text", man["files"][0]["name"] + ".txt.gz"), "rt", encoding="utf-8").read(5000)
        except OSError:
            pass
    if pages <= 3 and NOTICE_TXT.search(first):
        return "notice"          # הודעה על פרסום הדוח במקום אחר (LSE / אתר החברה) - בלי הדוח עצמו (1736433 באטמ, 1736259 אנרג'יאן)
    return "periodic"



IMG_MAX_PNG = 1_500_000      # PNG גדול מזה (תמונת שער / צילום) -> JPEG איכותי; תרשים קטן נשאר PNG חד
IMG_MAX_SIDE = 4000


def save_image(src, dst_base, seen):
    """שמירת תמונה מוטמעת בחבילה. מחזיר את הנתיב שנשמר. זהה לתמונה שכבר נשמרה (לפי hash) - מחזיר את הקודמת.
    PNG כבד -> JPEG q90 (ובצד הארוך עד 4000 פיקסל): חבילה אחת שקלה 105MB בגלל צילומי שער ב-PNG של 34MB."""
    import hashlib
    from PIL import Image
    h = hashlib.md5(open(src, "rb").read()).hexdigest()
    if h in seen:
        return seen[h]
    if os.path.getsize(src) <= IMG_MAX_PNG:
        dst = dst_base + ".png"
        shutil.copy(src, dst)
    else:
        im = Image.open(src)
        if im.mode not in ("RGB", "L"):
            im = im.convert("RGB")
        if max(im.size) > IMG_MAX_SIDE:
            im.thumbnail((IMG_MAX_SIDE, IMG_MAX_SIDE), Image.LANCZOS)
        dst = dst_base + ".jpg"
        im.save(dst, "JPEG", quality=90, optimize=True)
    seen[h] = dst
    return dst


BUILDER_VERSION = 21   # להעלות בכל שיפור בזיהוי - חבילות בלי תוצאה נבנות מחדש (work_pack_queue --rebuild-old)


# נספח שומה / הערכת שווי שמצורף לדוח שינוי (P...-01.pdf) - מאות עמודים של תשריטים ותמונות, בלי מידע על החזקות.
# מאט את הסוכן (כל "תרשים" בו - תמונה לבדיקה) בלי תועלת. מזוהה רק בקבצים הנוספים של דוח שינוי (optional), לפי העמודים הראשונים
APPRAISAL = re.compile(r"שומת\s+מקרקעין|שומה\s+מקרקעין|הערכת\s+שווי|חוות\s+דעת\s+(?:שמאי|כלכלית)|דו\"?ח\s+שמאי|שמאי\s+מקרקעין|"
                       r"\b(?:appraisal|valuation\s+report|fair\s+value\s+(?:measurement|valuation))\b", re.I)
HOLD_HINT = re.compile(r"חברות?\s+(?:בנות|מוחזקות|כלולות)|דוח\s+(?:הדירקטוריון|רבעוני)|דוחות\s+כספיים\s+(?:ביניים|מאוחדים)", re.I)


def build_pack(rid, files, out_dir, extra=None, optional=()):
    """files: [(name, local_pdf_path)]. extra: {file_name: [pages]} - עמודים שסוכן ביקש (pack-requests): רינדור 200dpi.
    optional: שמות קבצים נוספים (לא הקובץ הראשי) - נספח שומה / הערכת שווי מהם לא נכנס לחבילה (man["skipped_files"])."""
    root = os.path.join(out_dir, str(rid))
    for d in ("pages", "text", "images", "render"):
        os.makedirs(os.path.join(root, d), exist_ok=True)
    seen_imgs = {}   # תמונה זהה (רקע / לוגו שחוזר בכל עמוד) נשמרת פעם אחת
    man = {"report_id": str(rid), "files": [], "built": time.strftime("%Y-%m-%d %H:%M"), "builder": BUILDER_VERSION}
    for name, path in files:
        raw = pdftotext_pages(path, False)
        if name in optional:
            head = " ".join(raw[:4])
            if APPRAISAL.search(head) and not HOLD_HINT.search(head):
                man.setdefault("skipped_files", []).append({"name": name, "pages": len(raw), "reason": "נספח שומה / הערכת שווי"})
                print(f"  {name}: נספח שומה / הערכת שווי ({len(raw)} עמ') - לא נכנס לחבילה")
                continue
        lay = pdftotext_pages(path, True)
        n = min(len(raw), len(lay))
        # עמודים בלי שכבת טקסט שמישה - OCR, והטקסט שלו במקום (במצב raw וגם layout)
        bad = [p + 1 for p in range(n) if garbled(raw[p])]
        # עמוד סרוק: בלי שכבת טקסט בכלל, ותמונה גדולה שמכסה אותו (1729852_c2 עמ' 43-83 - הדוחות הכספיים ביניים) - גם OCR
        empty = {p + 1 for p in range(n) if len(re.sub(r"\s", "", raw[p])) < 40}
        if empty:
            scans = {p for p, _, w, h in image_list(path, min(empty), max(empty)) if w >= 800 and h >= 800}
            # (23/12) עמוד בלי טקסט שאינו ריק כשמציירים אותו - תמונה קטנה / כמה אריחים / טקסט שהומר לקווים (1732551 עמ' 198-213:
            # דוחות כספיים של חברה כלולה, בלי OCR). עמוד ריק באמת (מפריד) - לא
            scans |= {p for p in sorted(empty - scans)[:300] if not blank_page(path, p)}
            bad = sorted(set(bad) | set(sorted(empty & scans)[:150]))
        if n >= 5 and sum(len(re.sub(r"\s", "", x)) for x in raw[:n]) < 40 * n:
            bad = sorted(set(bad) | set(range(1, min(n, 150) + 1)))     # קובץ בלי שכבת טקסט בכלל - OCR לכל הקובץ
            print(f"  {name}: אין שכבת טקסט - OCR ל-{min(n, 150)} עמודים")
        ocr = ocr_pages(path, bad)
        for p, txt in ocr.items():
            raw[p - 1] = lay[p - 1] = txt
        pages = list(zip(raw[:n], lay[:n]))
        loc = locate(pages)
        # עמודים עם תמונה גדולה בתחילת הדוח (תרשים שאין לידו כותרת שזוהתה) - מועמדי תרשים
        imgs = image_list(path, 1, n)
        from collections import Counter as _C
        _sz = _C((w, h) for _, _, w, h in imgs)
        _rep = {sz for sz, c in _sz.items() if c >= max(5, n * 0.3)}      # אותה תמונה בכל עמוד (סמל נגישות 540x540) - לא תרשים
        big = {p for p, _, w, h in imgs if w >= 300 and h >= 200 and (w, h) not in _rep}
        for p in big:
            raw_p = pages[p - 1][0]
            # כותרת תרשים + תמונה גדולה = תרשים, גם כשבעמוד יש עוד טקסט (נספח דסק"ש במגה אור: 923 תווים, הסעיף הבא
            # מתחיל באותו עמוד). בלי כותרת - רק עמוד כמעט ריק בתחילת הדוח
            if CHART.search(both(raw_p)) or (len(raw_p.strip()) < 600 and p <= 40):
                if p not in loc["charts"]:
                    loc["charts"].append(p)
        # תרשים וקטורי (בלי תמונה ובלי כותרת): הרבה שורות קצרות עם אחוזים (דלק עמ' 7 - "דלק / פטרוליום / 1 %")
        for p in range(1, min(n, 80) + 1):
            if p not in loc["charts"] and (vector_chart(pages[p - 1][0]) or (p <= 40 and small_vector_chart(pages[p - 1][0]))):
                loc["charts"].append(p)
        # כותרת תרשים בשורה קצרה בכל מקום בעמוד ("GROUP STRUCTURE" - 1734136 עמ' 56, תרשים וקטורי) + אחוזים
        for p in range(1, n + 1):
            r_ = pages[p - 1][0]
            if p not in loc["charts"] and len(PCT.findall(r_)) >= 3 and any(
                    len(ln.strip()) <= 60 and CHART.search(ln) for ln in r_.splitlines()):
                loc["charts"].append(p)
        for p in list(loc["charts"]):
            tail = "\n".join(pages[p - 1][0].strip().splitlines()[-10:])   # כותרת + הערות שוליים / מספר עמוד (1733044, 1731066)
            # "להלן תרשים ..." בסוף העמוד - התרשים בעמוד הבא (1733108 עמ' 247-248)
            if p < n and (CONT.search(both(pages[p - 1][0])) or re.search(r"להלן\s+(?:ה)?תרשים", both(tail)) or
                          (re.search(r"להלן\s+(?:ה)?תרשים", both(pages[p - 1][0])) and len(PCT.findall(pages[p - 1][0])) < 3) or
                          (CHART.search(both(tail)) and len(PCT.findall(pages[p - 1][0])) < 3)) and (p + 1) not in loc["charts"]:
                loc["charts"].append(p + 1)
        # (24/12) עמוד שמסתיים ב"כדלקמן:" / "להלן:" והעמוד הבא כמעט בלי טקסט - העמוד הבא הוא תמונה (תרשים / טבלה) של
        # מה שהוצג (1732651 עמ' 24-25: "מבנה ההחזקות ב-IPM ... נכון למועד הדוח הינו כדלקמן:", ובעמ' 25 תרשים כתמונה)
        for p in range(1, n):
            last = [ln.strip() for ln in pages[p - 1][0].splitlines() if ln.strip()][-6:]     # כולל שורות כותרת תחתונה ("20", "פרק א")
            # תחילת העמוד הבא עד כותרת הסעיף הבא ("9.2.3") - כמעט בלי טקסט = תמונה (בעמ' 25: רק "קיסטון פאוור בע"מ" לפני 9.2.3)
            head = re.split(r"\n\s*\d{1,2}(?:\.\d{1,2}){1,3}\.?\s*\n", "\n" + pages[p][0], maxsplit=1)[0]
            if (p + 1) not in loc["charts"] and any(re.search(r"(?:כדלקמן|להלן)\s*:?\s*$", ln) or re.match(r"\s*:?\s*(?:ןמקלדכ|ןלהל)", ln) for ln in last) \
                    and len(re.sub(r"\s", "", head)) < 200 and not blank_page(path, p + 1):
                loc["charts"].append(p + 1)
        # עמוד עם תמונה גדולה צמוד לעמוד תרשים - המשך התרשים (אשטרום עמ' 10: התרשים ממשיך בעמוד הבא, בלי כותרת)
        for p in sorted(big):
            if p not in loc["charts"] and ((p - 1) in loc["charts"] or (p + 1) in loc["charts"]) and len(pages[p - 1][0].strip()) < 1500:
                loc["charts"].append(p)
        loc["charts"] = sorted(set(loc["charts"]))
        with gzip.open(os.path.join(root, "text", f"{name}.txt.gz"), "wt", encoding="utf-8") as f:
            f.write("\f".join(raw[:n]))
        keep = sorted({q for v in loc.values() for p in v for q in (p - 1, p, p + 1) if 1 <= q <= n})
        for p in keep:
            with open(os.path.join(root, "pages", f"{name}_p{p}.txt"), "w", encoding="utf-8") as f:
                f.write("=== layout ===\n" + pages[p - 1][1] + "\n=== raw ===\n" + pages[p - 1][0])
        chart_imgs = []
        for p in loc["charts"]:
            with tempfile.TemporaryDirectory() as td:
                subprocess.run(["pdfimages", "-png", "-f", str(p), "-l", str(p), path, os.path.join(td, "i")],
                               capture_output=True, timeout=120)
                k = 0
                for fn in sorted(os.listdir(td)):
                    fp = os.path.join(td, fn)
                    try:
                        from PIL import Image
                        w, h = Image.open(fp).size
                    except Exception:
                        continue
                    if w >= 300 and h >= 150:
                        dst = save_image(fp, os.path.join(root, "images", f"{name}_p{p}_{k}"), seen_imgs)
                        chart_imgs.append({"page": p, "file": os.path.basename(dst), "size": [w, h]})
                        k += 1
            subprocess.run(["pdftoppm", "-f", str(p), "-l", str(p), "-r", "200", "-jpeg", "-jpegopt", "quality=88", "-singlefile", path,
                            os.path.join(root, "render", f"{name}_p{p}")], capture_output=True, timeout=180)
        # עמודי הטבלאות (תקנה 11/12, ביאור המוחזקות, Exhibit 21) גם כתמונה, ברזולוציה קלה: לקריאה כשעמודות הטקסט מתפרקות
        # (נספח דלק / דוראל), ולתמונה לשאלות. הסוכן לא יכול להוריד את ה-PDF בעצמו (מאיה חוסמת - 403)
        table_pages = sorted({int(p) for k in ("reg11", "reg12", "fs_notes", "exhibit21", "tables") for p in loc.get(k) or []}
                             - set(loc["charts"]))[:60]
        # גופן שמשמיט את האות נ ("פתרוות", "טכולוגיה" - איביאי): עמוד עברי ארוך בלי אף נ - הטקסט לא אמין, מוסיפים רינדור
        no_nun = [p for p in range(1, n + 1) if len(re.findall(r"[א-ת]", raw[p - 1])) > 800 and "נ" not in raw[p - 1]
                  and "ן" not in raw[p - 1]]
        if no_nun:
            table_pages = sorted(set(table_pages) | {p for p in no_nun if p in {q for v in loc.values() for q in v}})[:80]
        # דוח שינוי (רבעוני / מיידי): עמודים שמזכירים שינוי בשיעור החזקה / חברה כלולה / רכישה / מכירה - רינדור קל לתמונת שאלה
        # (1728684_c3 עמ' 11: "חברה כלולה ... 49%" בלי render)
        if "_c" in name:
            chg = [p for p in range(1, n + 1) if "%" in raw[p - 1] and HOLD_CHG.search(both(raw[p - 1]))]
            table_pages = sorted(set(table_pages) | set(chg[:30]))[:110]
        for p in table_pages:
            subprocess.run(["pdftoppm", "-f", str(p), "-l", str(p), "-r", "110", "-jpeg", "-jpegopt", "quality=80", "-singlefile", path,
                            os.path.join(root, "render", f"{name}_p{p}")], capture_output=True, timeout=180)
        still_bad = [p for p in bad if p not in ocr]                  # עמוד משובש ש-OCR לא תיקן - רינדור לקריאה מהתמונה
        if still_bad:
            cap = 150 if len(bad) >= 0.8 * n else 40      # קובץ שכולו משובש - כל העמודים, אחרת הביאורים לא נמצאים (1731767)
            table_pages = sorted(set(table_pages) | set(still_bad[:cap]))
            for p in still_bad[:cap]:
                subprocess.run(["pdftoppm", "-f", str(p), "-l", str(p), "-r", "130", "-jpeg", "-jpegopt", "quality=82", "-singlefile", path,
                                os.path.join(root, "render", f"{name}_p{p}")], capture_output=True, timeout=180)
        req = sorted({int(p) for p in (extra or {}).get(name) or [] if 1 <= int(p) <= n})
        for p in req:
            subprocess.run(["pdftoppm", "-f", str(p), "-l", str(p), "-r", "200", "-jpeg", "-jpegopt", "quality=88", "-singlefile", path,
                            os.path.join(root, "render", f"{name}_p{p}")], capture_output=True, timeout=180)
            with open(os.path.join(root, "pages", f"{name}_p{p}.txt"), "w", encoding="utf-8") as f:
                f.write("=== layout ===\n" + pages[p - 1][1] + "\n=== raw ===\n" + pages[p - 1][0])
        man["files"].append({"name": name, "pages": n, "sections": loc, "chart_images": chart_imgs,
                             "table_renders": table_pages, "requested_pages": req, "no_nun_pages": no_nun[:200],
                             "ocr_pages": sorted(ocr)[:400], "garbled_pages": len(bad),
                             "sec_mentions": sum(1 for x in raw[:n] if SEC_DUAL.search(x)),
                             "text_chars": sum(len(r.strip()) for r in raw[:n])})
    # 3 עמודים ומעלה שמזכירים נאסד"ק / NYSE / 20-F / 10-K / SEC = חברה דואלית (אזכור בודד - לרוב השוואה או חברה אחרת)
    man["sec_dual"] = sum(f.get("sec_mentions") or 0 for f in man["files"] if "_c" not in f["name"]) >= 3
    with open(os.path.join(root, "manifest.json"), "w", encoding="utf-8") as f:
        json.dump(man, f, ensure_ascii=False, indent=1)
    return man


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--reports", required=True, help="report_id מופרדים בפסיק (מתוך selection_plan.json)")
    ap.add_argument("--plan", default="selection_plan.json")
    ap.add_argument("--pdf-dir", default="", help="קבצי PDF קיימים בשם <report_id>_<i>.pdf (בלי הורדה)")
    ap.add_argument("--out", default="packs")
    a = ap.parse_args()
    plan = json.load(open(a.plan, encoding="utf-8"))
    by = {str(e["snapshot"]["report_id"]): (cid, e) for cid, e in plan.items() if e.get("snapshot")}
    for rid in [r.strip() for r in a.reports.split(",") if r.strip()]:
        cid, e = by[rid]
        amend = e["snapshot"].get("amendments") or []
        urls = [e["snapshot"]["pdf_url"]] + list(e["snapshot"].get("extra_pdfs") or []) + \
            [u for x in amend for u in [x["pdf_url"]] + list(x.get("extra_pdfs") or [])]
        files = []
        with tempfile.TemporaryDirectory() as td:
            for i, u in enumerate(urls):
                local = os.path.join(a.pdf_dir, f"{rid}_{i}.pdf") if a.pdf_dir else ""
                if not (local and os.path.exists(local)):
                    import maya_reports_client as mrc
                    local = os.path.join(td, f"{rid}_{i}.pdf")
                    for attempt in range(6):
                        try:
                            open(local, "wb").write(mrc.download_report_file(u))
                            break
                        except Exception as ex:
                            print(f"  {rid}_{i}: הורדה נכשלה ({type(ex).__name__}) - ניסיון {attempt + 1}")
                            time.sleep(15)
                    time.sleep(5)
                files.append((f"{rid}_{i}", local))
            man = build_pack(rid, [(n, p) for n, p in files if os.path.exists(p)], a.out)
        man.update({"title": e["snapshot"].get("title"), "doc_kind": doc_kind(e["snapshot"].get("title"), man, os.path.join(a.out, str(rid)))})
        man.update({"company": e.get("company_name"), "company_id": cid, "publish_date": e["snapshot"].get("publish_date"),
                    "urls": {f"{rid}_{i}": u for i, u in enumerate(urls)}})
        if amend:   # תיקון דוח שפורסם אחרי הדוח: הקבצים האחרונים בחבילה (הסוכן - "יום הדוח" = מועד פרסום התיקון)
            k = len(urls) - sum(1 + len(x.get("extra_pdfs") or []) for x in amend)
            man["amendments"] = []
            for x in amend:
                n_f = 1 + len(x.get("extra_pdfs") or [])
                man["amendments"].append(dict(x, files=[f"{rid}_{k + j}" for j in range(n_f)]))
                k += n_f
        with open(os.path.join(a.out, rid, "manifest.json"), "w", encoding="utf-8") as f:
            json.dump(man, f, ensure_ascii=False, indent=1)
        print(f"PACK {rid} ({e.get('company_name')}): " + "; ".join(
            f"{f['name']} {f['pages']}p " + " ".join(f"{k}={v}" for k, v in f["sections"].items() if v) +
            f" images={len(f['chart_images'])}" for f in man["files"]))


if __name__ == "__main__":
    sys.exit(main())
