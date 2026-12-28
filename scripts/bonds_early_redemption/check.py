"""
בדיקה: באילו סדרות אג"ח סחירות יש סעיף פדיון מוקדם (ביוזמת החברה / ביוזמת הבורסה), לפי מסמכי ההנפקה במאיה.
בלי AI - חיפוש ביטויים בטקסט של ה-PDF. לכל קביעה נשמר קטע מהמסמך לבדיקה ידנית. התוצאה ראשונית.
ריצה נמשכת מהמקום שבו נעצרה (results.json). מאיה חוסמת (403) -> עוצרים, לא מנסים לעקוף.
"""
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from collections import Counter
from datetime import date

import requests

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "company_ownership"))
from maya_reports_client import FILE_DOWNLOAD_HEADERS, HEADERS, MAYA_FILES_BASE_URL, MAYA_REPORTS_URL  # noqa: E402

DATA = sys.argv[1] if len(sys.argv) > 1 else "" # תיקיית data/bonds_list של Revach
OUT = os.path.join(HERE, "..", "..", "results", "bonds_early_redemption")
FIRST_YEAR = 2010
MAX_DOCS_PER_SERIES = 8
DEADLINE = time.time() + 320 * 60
EARLY = r"(?:פדיון|פרעון|פירעון) (?:ה)?מוקדם"


class Blocked(Exception):
    pass


def call(method, url, **kw):
    for attempt in range(3):
        time.sleep(1.0)
        try:
            r = requests.request(method, url, timeout=90, **kw)
        except requests.RequestException as e:
            print("  network:", e)
            continue
        if r.status_code == 200:
            return r
        print("  HTTP", r.status_code, url, r.text[:300].replace("\n", " "))
        if r.status_code == 400:
            break
        if r.status_code == 403 and attempt == 2:
            raise Blocked(url)
        time.sleep(10 * (attempt + 1))
    return None


def year_reports(company_id, year):
    out = []
    for page in range(1, 34):
        body = {"pageNumber": page, "fromDate": f"{year}-01-01T00:00:00.000Z", "toDate": min(f"{year}-12-31", date.today().isoformat()) + "T00:00:00.000Z",
                "isPriority": False, "isTradeHalt": False, "by": "company", "companyId": int(company_id),
                "limit": 30, "offset": (page - 1) * 30}
        r = call("POST", MAYA_REPORTS_URL, headers=HEADERS, json=body)
        if r is None:
            raise RuntimeError("report search failed")
        d = r.json()
        items = d if isinstance(d, list) else (d.get("reports") or [])
        out.extend(items)
        if len(items) < 30:
            break
    return out


def doc_rank(title):
    if "תוצאות" in title or "דירוג" in title:
        return None
    for rank, key in enumerate(("שטר נאמנות", "שטר הנאמנות", "הצעת מדף", "תשקיף")):
        if key in title:
            return rank + (10 if "טיוט" in title else 0)
    return None


def normalize(text):
    text = re.sub(r"[\u200e\u200f\u202a-\u202e\u2066-\u2069\"'׳״”“’‘]", "", text)
    return re.sub(r"\s+", " ", text)


def pdf_text(url, cache):
    if url not in cache:
        r = call("GET", MAYA_FILES_BASE_URL + url, headers=FILE_DOWNLOAD_HEADERS)
        text = ""
        if r is not None and r.content[:4] == b"%PDF":
            with tempfile.TemporaryDirectory() as tmp:
                p = os.path.join(tmp, "d.pdf")
                open(p, "wb").write(r.content)
                res = subprocess.run(["pdftotext", "-layout", p, "-"], capture_output=True, timeout=300)
                text = normalize(res.stdout.decode("utf-8", "replace"))
        cache[url] = text
    return cache[url]


def series_of(name):
    m = re.search(r"(?:אגח|אג\"ח|אג ח|אג(?= ))\s*([א-ת\"']{1,4}|\d{1,3})(?![א-ת\d])", name or "")
    return re.sub(r"[\"']", "", m.group(1)) if m else None


def is_own_document(series, title, text):
    """המסמך שייך לסדרה: היא בכותרת, או שהיא מהסדרות המוזכרות בו הכי הרבה (ולא רק אזכור אגבי של סדרה אחרת)."""
    pattern = r"סדר(?:ה|ות|ת)[ ()\-]*"
    if re.search(pattern + series + r"(?![א-ת\d])", title):
        return True
    counts = Counter(x for x in re.findall(pattern + r"([א-ת]{1,3}|\d{1,3})(?![א-ת\d])", text)
                     if x not in ("של", "זו", "את", "על", "או", "עם", "לא", "כל", "אשר"))
    return counts[series] >= 3 and counts[series] >= 0.5 * max(counts.values())


def snippet(text, m):
    return text[max(0, m.start() - 120): m.end() + 200]


def classify(text):
    """-> (company, tase, snippets). ערכים: yes / no / unclear / not_found."""
    pos, neg, tase = [], [], []
    for m in re.finditer(EARLY, text):
        before, after = text[max(0, m.start() - 110):m.start()], text[m.end():m.end() + 90]
        if re.search(r"^.{0,40}בורסה", after) or re.search(r"בורסה.{0,60}$", before):
            tase.append(m)
        by_company = re.search(r"^.{0,30}(?:ביוזמת|על ידי|עי) ה?חברה", after) or re.search(
            r"החברה (?:תהיה |תהא )?(?:רשאית|זכאית).{0,80}$", before)
        negated = re.search(r"(?:לא תהיה|לא תהא|אינה|לא תוכל|לא יהיה).{0,80}$", before)
        if negated and re.search(r"החברה|רשאית|זכאית", before + after[:40]):
            # "לא לפני 60 יום", "לא בסכום נמוך מ..." - מגבלה על הזכות, לא שלילה שלה (אלא אם נאמר "בכל מקרה" / "ביוזמתה")
            absolute = "בכל מקרה" in before or re.search(r"^.{0,80}ביוזמתה", after)
            limited = re.search(r"^.{0,140}(?:לפני|אלא|פחות|נמוך|סכום|שיעור|חלקי)", after) or "נמחק" in before
            if absolute or not limited:
                neg.append(m)
        elif by_company:
            pos.append(m)
    company = "unclear" if pos and neg else "yes" if pos else "no" if neg else "not_found"
    snips = {k: snippet(text, v[0]) for k, v in (("company_yes", pos), ("company_no", neg), ("tase", tase)) if v}
    return company, ("yes" if tase else "not_found"), snips


def check_company(company_id, bonds):
    cache, seen, docs, found = {}, set(), [], {}
    for year in range(date.today().year, FIRST_YEAR - 1, -1):
        for rep in year_reports(company_id, year):
            rank = doc_rank(rep.get("title") or "")
            if rank is None or rep["id"] in seen:
                continue
            seen.add(rep["id"])
            pdfs = sorted((a for a in rep.get("attachments") or [] if str(a.get("fileType", "")).startswith("pdf")),
                          key=lambda a: -(a.get("fileSize") or 0))
            docs += [(rank, rep, a["url"]) for a in pdfs[:3]]
        docs.sort(key=lambda d: d[0])
        for b in bonds:
            sid = str(b["security_id"])
            if found.get(sid, {}).get("strong"):
                continue
            s = series_of(b["security_name"])
            tried = found.get(sid, {}).get("tried", set())
            for rank, rep, url in docs:
                if found.get(sid, {}).get("matched", 0) >= MAX_DOCS_PER_SERIES:
                    break
                if url in tried:
                    continue
                tried.add(url)
                text = pdf_text(url, cache)
                title = normalize(rep.get("title") or "")
                if s and not is_own_document(s, title, text):
                    continue
                entry = found.setdefault(sid, {})
                entry["matched"] = entry.get("matched", 0) + 1       # נספרים רק מסמכים של הסדרה הזו
                if "שטר נאמנות" not in text and "שטר הנאמנות" not in text:
                    continue
                company, tase, snips = classify(text)
                if company == "not_found" and tase == "not_found":
                    continue
                strong = bool(s) and company != "not_found"
                if sid not in found or "company" not in found[sid] or strong:
                    found[sid] = {"matched": entry["matched"], "company": company, "tase": tase, "snippets": snips, "strong": strong,
                                  "series": s, "report_id": rep["id"], "title": rep.get("title"),
                                  "pdf": MAYA_FILES_BASE_URL + url}
                if strong:
                    break
            found.setdefault(sid, {})["tried"] = tried
        if all(found.get(str(b["security_id"]), {}).get("strong") for b in bonds):
            break
        if all(found[str(b["security_id"])].get("matched", 0) >= MAX_DOCS_PER_SERIES for b in bonds):
            break
    for v in found.values():
        v.pop("tried", None)
    return found


def save(results, errors):
    os.makedirs(OUT, exist_ok=True)
    with open(os.path.join(OUT, "results.json"), "w", encoding="utf-8") as f:
        json.dump({"results": results, "errors": errors}, f, ensure_ascii=False, indent=1)
    rows = list(results.values())
    lines = ["# פדיון מוקדם - תוצאה ראשונית (חיפוש ביטויים, לא אומת ידנית)", "", f"סדרות שנבדקו: {len(rows)}", ""]
    for kind in sorted({r["type"] for r in rows}):
        group = [r for r in rows if r["type"] == kind]
        count = lambda key, val: sum(r.get(key) == val for r in group)
        lines.append(f"- {kind} ({len(group)}): ביוזמת החברה - כן {count('company', 'yes')}, לא {count('company', 'no')}, "
                     f"לא ברור {count('company', 'unclear')}, לא נמצא {count('company', 'not_found') + count('company', None)}; "
                     f"ביוזמת הבורסה - כן {count('tase', 'yes')}")
    lines += ["", f"חברות עם שגיאה: {len(errors)}"]
    open(os.path.join(OUT, "summary.md"), "w", encoding="utf-8").write("\n".join(lines) + "\n")


def publish(count):
    """פרסום ביניים לענף (רק ב-GitHub Actions). כשל לא עוצר את הסריקה - ננסה שוב בפעם הבאה."""
    if not os.environ.get("GITHUB_REF_NAME"):
        return
    root, branch = os.path.join(HERE, "..", ".."), os.environ["GITHUB_REF_NAME"]
    git = ["git", "-C", root, "-c", "user.name=github-actions", "-c", "user.email=github-actions@users.noreply.github.com"]
    for cmd in (["add", "results/bonds_early_redemption"], ["commit", "-q", "-m", f"bonds early redemption: {count} series"],
                ["pull", "-q", "--rebase", "origin", branch], ["push", "-q", "origin", f"HEAD:{branch}"]):
        if subprocess.run(git + cmd).returncode:
            print("publish failed at git", cmd[0])
            return
    print(f"published: {count} series", flush=True)


def main():
    rows = json.load(open(os.path.join(DATA, "bonds_all.json"), encoding="utf-8"))["rows"]
    ids = json.load(open(os.path.join(DATA, "maya_company_ids.json"), encoding="utf-8"))["ids"]
    limit = json.load(open(os.path.join(HERE, "config.json")))["max_companies"]   # 0 = הכול
    by_company = {}
    for b in rows:
        if b["is_tradable"] and b["chp_number"] in ids:
            by_company.setdefault(ids[b["chp_number"]], []).append(b)
    results = {}
    try:
        results = json.load(open(os.path.join(OUT, "results.json"), encoding="utf-8"))["results"]
    except FileNotFoundError:
        pass
    todo = [(c, bs) for c, bs in sorted(by_company.items()) if any(str(b["security_id"]) not in results for b in bs)]
    if limit:
        todo = todo[:limit]
    errors = {}
    published = len(results)
    for n, (company_id, bonds) in enumerate(todo, 1):
        if time.time() > DEADLINE:
            print("time budget reached")
            break
        print(f"[{n}/{len(todo)}] company {company_id}: {len(bonds)} series", flush=True)
        try:
            found = check_company(company_id, bonds)
        except Blocked as e:
            errors[str(company_id)] = f"blocked: {e}"
            save(results, errors)
            sys.exit("Maya blocked the requests (403) - stopping")
        except Exception as e:  # noqa: BLE001
            errors[str(company_id)] = str(e)
            print("  error:", e)
            save(results, errors)
            continue
        for b in bonds:
            v = found.get(str(b["security_id"]), {})
            results[str(b["security_id"])] = {"name": b["security_name"], "type": b["security_type"],
                                              "issuer": b["issuer_name"], **v}
            print("  ", b["security_name"], v.get("company"), v.get("tase"), v.get("matched"))
        save(results, errors)
        if len(results) - published >= 10:
            publish(len(results))
            published = len(results)
    save(results, errors)


if __name__ == "__main__":
    main()
