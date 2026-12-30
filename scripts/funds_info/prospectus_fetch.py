# -*- coding: utf-8 -*-
"""
prospectus_fetch.py - התשקיפים של כל קרנות הנאמנות והסל מ-Maya, כטקסט (בלי ה-PDF).

ק121  דוח שנתי של קרן - לכל קרן; כולל את מדיניות ההשקעות המלאה והמעודכנת (וגם את נוסח הכשרות). נשמר האחרון.
ק131  תשקיף קרן חדשה (מיום ההקמה) - מפורט יותר: פרק "אישור הלכתי", יועצים. נשמרים כל קובצי הדוח.
ק141  תשקיף מנהל קרן - התשקיף השנתי הארוך של כל מנהל: טבלאות כל הקרנות, גופי הפיקוח שהמנהל התקשר איתם. האחרון לכל מנהל.
ק125  שינוי בהסכם קרן - נשמר רק כשהוא מאוחר מהדוח השנתי של הקרן.

פלט: data/funds_info/prospectus/
  index.json                      {reports: {id: {form, pub, title, mgr, funds:[..], files:[{url, text, chars}]}}}
  text/NN/<id>-<k>.txt.gz          הטקסט של כל PDF (NN - שתי הספרות האחרונות של מזהה הדוח)
ה-PDF עצמם לא נשמרים (~1.3GB לשנה, לעומת ~25MB טקסט); הקישור המקורי נמצא ב-index.
דוח שכבר ב-index לא יורד שוב.

שימוש: python prospectus_fetch.py [ק121 ק131 ק141 ק125] [--from 2025-10-01] [--minutes 300]
       python prospectus_fetch.py ק131 --ids kosher --from 2015-01-01    רק תשקיפי הקמה של הקרנות הכשרות (או רשימת מספרים)
צריך: requests, pdftotext (poppler-utils); pypdfium2 - גיבוי לקבצים שהגופן בהם פגום.
"""
import argparse, gzip, html, json, os, re, subprocess, sys, tempfile, threading, time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta

import requests

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import creation_limits as cl   # noqa: E402  (כותרות וכתובות משותפות)

OUT = os.path.join(cl.ROOT, "data", "funds_info", "prospectus")
INDEX = os.path.join(OUT, "index.json")
KINDS = ("mutual-funds", "etfs")
FUND_RE = re.compile(r"מספר\s*(?:קרן|נייר|בורסה)[^\d]{0,12}(\d{6,8})")
PAUSE = 0.35
SESSION = requests.Session()
_lock = threading.Lock()


class Blocked(Exception):
    pass


def req(method, url, what, **kw):
    """session אחד לכל הריצה. 403 של Incapsula הוא רגעי ותלוי בחיבור - המתנה, חיבור חדש, ואחרי 5 ניסיונות ויתור."""
    last = ""
    for wait in (2, 8, 30, 60, 0):
        try:
            r = SESSION.request(method, url, timeout=60, **kw)
            time.sleep(PAUSE)
            if r.status_code == 200:
                return r
            last = f"HTTP {r.status_code}"
            if r.status_code in (400, 404):
                break
            SESSION.close()                          # החיבור הבא נפתח מחדש
        except requests.RequestException as e:
            last = type(e).__name__
        if wait >= 8:
            print(f"  המתנה {wait}s: {what} ({last})", flush=True)
        time.sleep(wait)
    raise Blocked(f"{what}: {last}")


# ── טקסט ──────────────────────────────────────────────────────────────────────
MARKS = re.compile("[\u200e\u200f\u202a-\u202e\u2066-\u2069]")
LTR = re.compile("[\u202a\u202d]([^\u202a-\u202e]*)\u202c")
NEUT = " .,:;()[]{}\"'-–—/*!?|"


def _fix_ltr(m):
    """pdftotext מצמיד לקטע מספרי (LTR) את סימני הפיסוק שסביבו בסדר הפוך: ")00" במקום "00)". מחזיר לסדר הקריאה."""
    s = m.group(1)
    core = s.strip(NEUT)
    if not core:
        return s[::-1]
    i = s.index(core)
    return s[i + len(core):][::-1] + core + s[:i][::-1]


def restore_letter(t):
    """בחלק מהקבצים אות אחת (נ) ממופה בגופן לתו פרטי (U+F8FF וכד'). אם בדיוק אות נפוצה אחת חסרה - מחזיר אותה."""
    n = len(re.findall("[א-ת]", t)) or 1
    miss = [c for c in "אבהוילמנערשת" if t.count(c) / n < 0.004]
    pua = Counter(re.findall("[\ue000-\uf8ff]", t)).most_common(1)
    if n > 1000 and len(miss) == 1 and pua and pua[0][1] / n > 0.01:
        ch = re.escape(pua[0][0])
        t = re.sub("[\u202a\u202d]( *)" + ch + "( *)\u202c", lambda m: m.group(2) + miss[0] + m.group(1), t)
        t = t.replace(pua[0][0], miss[0])
    return t


def tidy(t):
    t = LTR.sub(_fix_ltr, t)
    t = MARKS.sub("", t).replace("\u00a0", " ")
    t = re.sub(r"[\ue000-\uf8ff\u0000-\u0008\u000e-\u001f]", "", t)
    return "\n".join(re.sub(r"[ \t]+", " ", l).strip() for l in t.split("\n"))


def broken(t):
    """גופן פגום: אות נפוצה חסרה (בחלק מהקבצים "נ" יוצאת ריקה), או שאין עברית."""
    heb = re.findall("[א-ת]", t)
    if len(heb) < 200:
        return True
    n = len(heb)
    return any(heb.count(c) / n < 0.004 for c in "נלמיור")


def pdf_text(data):
    with tempfile.TemporaryDirectory() as d:
        p = os.path.join(d, "a.pdf")
        open(p, "wb").write(data)
        r = subprocess.run(["pdftotext", "-layout", p, "-"], capture_output=True)
    t = tidy(restore_letter(r.stdout.decode("utf-8", "replace")))
    if broken(t):
        try:
            import pypdfium2 as pdfium
            doc = pdfium.PdfDocument(data)
            t2 = "\n\f".join(doc[i].get_textpage().get_text_range() for i in range(len(doc)))
            t2 = "\n".join(re.sub(r"[ \t]+", " ", MARKS.sub("", l)).strip() for l in t2.splitlines())
            if not broken(t2) or len(re.findall("[א-ת]", t2)) > 1.05 * len(re.findall("[א-ת]", t)):
                return t2, "pdfium"
        except Exception as e:
            print(f"  pdfium: {type(e).__name__}")
        return t, "פגום"
    return t, ""


def text_path(rid, k):
    return os.path.join(OUT, "text", str(rid)[-2:], f"{rid}-{k}.txt.gz")


def read_text(rid, k):
    with gzip.open(text_path(rid, k), "rt", encoding="utf-8") as f:
        return f.read()


def write_text(rid, k, t):
    p = text_path(rid, k)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "wb") as f:                         # mtime=0 - אותו טקסט נותן אותו קובץ
        with gzip.GzipFile(fileobj=f, mode="wb", mtime=0, filename="") as g:
            g.write(t.encode("utf-8"))


# ── רשימות ────────────────────────────────────────────────────────────────────
def all_funds():
    """כל הקרנות הפעילות במאיה (בלי קרנות חוץ) -> funds.json: שם, מנהל, סוג, והסימון "קרן כשרה" של מאיה."""
    r = req("POST", cl.FUNDS_URL, "funds/all", headers=dict(cl.HEADERS, referer=cl.BASE + "/he/funds/all"),
            data=json.dumps({"pageSize": 5000, "pageNumber": 1}))
    out = {}
    for f in r.json():
        if f.get("fundId"):
            out[str(f["fundId"])] = {"name": f.get("longName") or f.get("name") or "", "mgr": (f.get("managerName") or "").strip(),
                                     "type": f.get("fundType") or "", "isin": f.get("isin") or "",
                                     "kosher": any(x["title"] == "קרן כשרה" and x["enabled"] for x in f.get("features") or [])}
    os.makedirs(OUT, exist_ok=True)
    with open(os.path.join(OUT, "funds.json"), "w", encoding="utf-8") as f:
        json.dump(dict(sorted(out.items())), f, ensure_ascii=False, indent=0)
    return out


def windows(frm, to):
    a = frm
    while a < to:
        b = min(a + timedelta(days=45), to)
        yield a, b
        a = b


def list_form(kind, form, frm, to):
    out, seen = [], set()
    for page in range(1, 200):
        body = {"pageNumber": page, "fromDate": f"{frm - timedelta(days=1)}T21:00:00.000Z", "toDate": f"{to}T21:00:00.000Z",
                "noMeetings": False, "isPriority": False, "isSingle": False, "isIntendToTaseMember": False,
                "by": "company", "formId": form, "freeText": "", "limit": 30, "offset": (page - 1) * 30}
        data = req("POST", f"{cl.BASE}/api/v1/reports/{kind}", f"רשימה {form} {frm} {page}",
                   headers=dict(cl.HEADERS, referer=f"{cl.BASE}/he/reports/{kind}"), data=json.dumps(body)).json() or []
        new = [x for x in data if x["id"] not in seen]
        seen.update(x["id"] for x in new)
        out += new
        if len(data) < 30 or not new:
            break
    return out


def list_all(form, frm, to):
    jobs = [(k, form, a, b) for k in KINDS for a, b in windows(frm, to)]
    with ThreadPoolExecutor(2) as p:
        parts = list(p.map(lambda j: list_form(*j), jobs))
    return {x["id"]: x for part in parts for x in part}


def atts(rep, pdf=True):
    return [a for a in rep.get("attachments") or [] if (a.get("fileType") or "").startswith("pdf") == pdf
            and (pdf or a.get("fileType") == "htm")]


def htm_funds(rep):
    a = atts(rep, pdf=False)
    if not a:
        return []
    raw = req("GET", cl.FILES_BASE + a[0]["url"], f"htm {rep['id']}", headers=cl.GET_HEADERS).content
    t = html.unescape(re.sub(r"<[^>]+>", " ", re.sub(r"(?is)<(style|script).*?</\1>", " ", raw.decode("cp1255", "replace"))))
    return list(dict.fromkeys(str(int(x)) for x in FUND_RE.findall(MARKS.sub("", t))))


# ── הורדה ─────────────────────────────────────────────────────────────────────
def fetch(rep, known, need_htm, only=None):
    form = rep["formId"]
    rec = {"form": form, "pub": (rep.get("publishDate") or "")[:10], "title": rep.get("title") or "",
           "mgr": ((rep.get("companies") or [{}])[0].get("name") or "").strip(), "funds": [], "files": []}
    if need_htm:
        rec["funds"] = htm_funds(rep)
        if only is not None and not (set(rec["funds"]) & only):
            return dict(rec, skipped=1)               # נרשם, כדי לא לפתוח שוב; ירד אם הקרן תתבקש
    for k, a in enumerate(atts(rep)):
        data = req("GET", cl.FILES_BASE + a["url"], f"pdf {rep['id']}-{k}", headers=cl.GET_HEADERS).content
        if data[:4] != b"%PDF":
            raise Blocked(f"pdf {rep['id']}-{k}: לא PDF")
        t, note = pdf_text(data)
        write_text(rep["id"], k, t)
        rec["files"].append({"url": a["url"], "name": a.get("fileName") or "", "chars": len(t), **({"note": note} if note else {})})
        if not need_htm and form in ("ק121", "ק125") and not rec["funds"]:
            head = t[:3000] + " " + (a.get("fileName") or "")
            rec["funds"] = [x for x in dict.fromkeys(re.findall(r"(?<!\d)((?:1|5)\d{6})(?!\d)", head)) if x in known][:1]
    if not rec["funds"]:
        rec["funds"] = htm_funds(rep)
    return rec


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("forms", nargs="*", default=["ק121", "ק131", "ק141", "ק125"])
    ap.add_argument("--from", dest="frm", default="")
    ap.add_argument("--ids", default="")
    ap.add_argument("--minutes", type=float, default=300)
    a = ap.parse_args()
    t0 = time.time()
    idx = json.load(open(INDEX, encoding="utf-8")) if os.path.exists(INDEX) else {"reports": {}}
    R = idx["reports"]
    known = set(all_funds())
    only = {x for x in a.ids.split(",") if x} or None
    if a.ids == "kosher":                            # הקרנות הכשרות לפי מאיה + לפי הטקסט (prospectus_kashrut.py)
        only = {k for k, f in json.load(open(os.path.join(OUT, "funds.json"), encoding="utf-8")).items() if f["kosher"]}
        hits = os.path.join(OUT, "kashrut_hits.json")
        if os.path.exists(hits):
            only |= set(json.load(open(hits, encoding="utf-8")))
    to = date.today()
    frm = date.fromisoformat(a.frm) if a.frm else to - timedelta(days=480)
    fails = 0

    def save():
        with _lock:
            os.makedirs(OUT, exist_ok=True)
            with open(INDEX + ".tmp", "w", encoding="utf-8") as f:
                json.dump({"reports": dict(sorted(R.items(), key=lambda kv: int(kv[0])))}, f, ensure_ascii=False, indent=0)
            os.replace(INDEX + ".tmp", INDEX)

    for form in a.forms:
        reps = list_all(form, frm, to)
        todo = []
        for rid, rep in sorted(reps.items(), reverse=True):
            old = R.get(str(rid))
            if old and not (old.get("skipped") and (only is None or set(old["funds"]) & only)):
                continue
            todo.append(rep)
        print(f"[{form}] {len(reps)} דוחות, {len(todo)} להורדה", flush=True)
        done = [0]

        def one(rep):
            nonlocal fails
            if time.time() - t0 > a.minutes * 60 or fails > 40:
                return
            try:
                rec = fetch(rep, known, need_htm=form in ("ק131", "ק141"), only=only)
                with _lock:
                    R[str(rep["id"])] = rec
            except Exception as e:
                with _lock:
                    fails += 1
                print(f"  ! {rep['id']}: {e}", flush=True)
            done[0] += 1
            if done[0] % 100 == 0:
                print(f"  {done[0]}/{len(todo)}  {int(time.time() - t0)}s  כשלונות {fails}", flush=True)
                save()

        with ThreadPoolExecutor(2) as p:
            list(p.map(one, todo))
        save()
    have = {f for r in R.values() if r["form"] in ("ק121", "ק131") and r["files"] for f in r["funds"]}
    print(f"סה\"כ {len(R)} דוחות; קרנות עם תשקיף/דוח שנתי: {len(have & known)}/{len(known)}; כשלונות: {fails}")
    if fails > 40:
        sys.exit("יותר מדי כשלונות - נעצר")


if __name__ == "__main__":
    main()
