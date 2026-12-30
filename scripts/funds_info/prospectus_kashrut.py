# -*- coding: utf-8 -*-
"""
prospectus_kashrut.py - גופי הכשרות שבתשקיפי הקרנות, מתוך הטקסטים של prospectus_fetch.py (בלי רשת).

שלושה מקורות לכל קרן:
  1. הדוח השנתי של הקרן (ק121) / שינוי הסכם מאוחר ממנו (ק125) - הנוסח שבמדיניות ההשקעות.
  2. תשקיף ההקמה (ק131) - לרוב מפורט יותר (פרק "אישור הלכתי").
  3. התשקיף השנתי של מנהל הקרן (ק141) - סעיף "ייעוץ הלכתי": איזה גוף מפקח על אילו קרנות.
     מנהל שמזכיר את הגופים בלי לפרט קרנות - הנוסח נכנס לעמודה נפרדת, ולא נחשב כפיקוח על הקרן.

פלט: data/funds_info/prospectus/kashrut.csv       שורה לכל קרן, עמודה לכל גוף, ובה הציטוט המדויק ומקורו
     data/funds_info/prospectus/kashrut_hits.json  {מספר קרן: [גופים]} - הקרנות שיש בהן אזכור כשרות כלשהו
"""
import csv, json, os, re, sys
from collections import Counter, defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import prospectus_fetch as pf   # noqa: E402

G = '["״”“]'
BODIES = [
    ("העדה החרדית", re.compile(rf"בד{G}[צץ]|העדה החרדית|ועד הפיקוח ההלכתי")),
    ("גלאט הון", re.compile(r"ואזנר|קרליץ|גלאט|ועד ההלכה (?:להשקעות|של)")),
    ("הרב דביר", re.compile(rf"דביר|מכון ל?כלכלה|כלכלה (?:על[- ]*פי|ע{G}פ) ה?הלכה|י?יעוץ הלכתי,? כספים")),
    ("ועד הרבנים לחיסכון ופנסיה כהלכה", re.compile(r"ועד הרבנים|חיסכון ופנסיה|(?:פנסיה|תשואה) כהלכה")),
]
NAMES = [b for b, _ in BODIES]
GENERAL = "אזכור כשרות בלי שם גוף"
# "כשרה" בתקנות = קרן שמותר להחזיק (לא כשרות הלכתית); "הכשרה", "הוכשר" - לא
KEY = re.compile(r"הלכתי|הלכתית|קרן כשרה|כשר(?:ה|ות)? (?:מבחינה|למהדרין)|(?:על[- ]*פי|לפי|בדרישות) ה?הלכה|איסורי? (?:שבת|ריבית|תורה)|חילול שב|תעודת כשרות|פיקוח הלכ|"
                 rf"ועד הרבנים|קרליץ|ואזנר|העדה החרדית|בד{G}[צץ]|הרב (?:אריה )?דביר|גלאט|כהלכה|אישור כשרות|גורם רבני|סמכות רבנית")
NOT_KEY = re.compile(r"כמשמעותה? בתקנ|כהגדרתה? בתקנ|קרן כשרה או|בקרן כשרה|אחזקה כשרה|השריעה|שריעה|איסלאמ|הלכתי מוסלמי")
MARK = re.compile(r"^(?:\(?\s?\d{1,2}(?:\.\d{1,2}){0,4}\s?[).]\s|\(\s?\d{1,2}\s?\)|\.\s?\d{1,2}\s|\d{1,2}\s\.\s|\(?[א-ת]\)\s|\([א-ת]\)|[א-ת]\.\s|[•·*-]\s|\d{1,2}\s(?=[א-ת]))")
PAGE = re.compile(r"^(?:-?\s?\d{1,3}\s?-?|[_\s]+|עמוד \d+.*)$")
RUNNING = re.compile(r"(?:בורסה|קרן).{0,4}\d{7}\s?\)?:?$")       # כותרת עליונה שחוזרת בכל עמוד: "שם הקרן (מס' בורסה: N)"


def lines_of(t):
    L = [l for l in (x.replace("\f", "").strip() for x in t.split("\n")) if l and not PAGE.match(l)]
    c = Counter(L)
    return [l for l in L if not (c[l] > 2 and RUNNING.search(l))]


def heading(l):
    return len(l) < 90 and l.endswith(":")


def passages(t):
    """הסעיפים השלמים שבהם יש אזכור כשרות. סעיף = מסימון / כותרת / סוף משפט ועד הסימון הבא."""
    L = lines_of(t)
    hit = [i for i, l in enumerate(L) if KEY.search(l) and not NOT_KEY.search(l)]
    spans = []
    for i in hit:
        if spans and i <= spans[-1][1]:
            continue
        if re.match(r"^(?:ה?קרן|[-•]?\s?הקרן) .{0,40}כשר", L[i]) and len(L[i]) < 150 and not bodies_of(L[i]):
            b = i                                    # שורת מאפיינים: "הקרן הינה קרן כשרה ..."
            while b - i < 3 and b + 1 < len(L) and L[b].count("(") > L[b].count(")") and ")" not in L[b]:
                b += 1
            spans.append([i, b])
            continue
        a = i
        while a > 0 and i - a < 14 and not MARK.match(L[a]) and not heading(L[a - 1]) and not (
                L[a - 1].endswith(".") and len(L[a - 1]) < 75):
            a -= 1
        if a > 0 and heading(L[a - 1]) and KEY.search(L[a - 1]):
            a -= 1
        b = i
        while b + 1 < len(L) and b - i < 22 and not MARK.match(L[b + 1]) and not heading(L[b + 1]):
            if L[b].endswith((".", ";")) and len(L[b]) < 75 and not KEY.search(L[b + 1]):
                break
            b += 1
        if spans and a <= spans[-1][1]:
            a = spans[-1][1] + 1
        spans.append([a, b])
    out = []
    for a, b in spans:
        s = re.sub(r"\s+", " ", " ".join(L[a:b + 1])).strip()
        if s and s not in out:
            out.append(s)
    return out


def bodies_of(s):
    return [n for n, r in BODIES if r.search(s)]


def norm(s):
    return re.sub(r"[^א-תa-zA-Z0-9]", "", s)


def nums_in(l, known):
    return [x for x in re.findall(r"(?<!\d)([15]\d{6})(?!\d)", l) if x in known]


def manager_section(t, known):
    """[(גוף, הנוסח, {קרנות})] מסעיף הייעוץ ההלכתי בתשקיף מנהל הקרן."""
    L = lines_of(t)
    start = [i for i, l in enumerate(L) if any(r.search(l) for _, r in BODIES)
             and not re.search(r"%|\d{2}/\d{4}|אג\"ח גלאט", l) and re.search(
                 r"מכון|ועד|הרב |ייעוץ|יעוץ|שם נותן|אישור", l)]
    out, used = [], -1
    for i in start:
        if i <= used:
            continue
        names = bodies_of(L[i])
        # משפט אחד עם כמה גופים - כולם מקבלים אותו נוסח
        b, funds, last = i, [], i
        while b + 1 < len(L):
            nx = L[b + 1]
            if re.match(r"^\d{1,2}\.\d{1,2}(?:\.\d{1,2})*\.?\s", nx):      # סעיף חדש
                break
            if b + 1 in start and set(bodies_of(nx)) - set(names):
                break
            nums = [x for x in re.findall(r"(?<!\d)([15]\d{6})(?!\d)", nx) if x in known]
            if nums:
                last = b + 1
            elif b + 1 - last > 6:
                break
            if not nums and re.match(r"^\(?\d{1,2}(?:\.\d{1,2}){0,3}\.?\)?\s", nx) and not bodies_of(nx):
                break
            b += 1
        block = L[i:b + 1]
        for l in block:
            funds += [x for x in re.findall(r"(?<!\d)([15]\d{6})(?!\d)", l) if x in known]
        # "קבלת הכשר עבור הקרן X (מס' בורסה: N):" ואחריה כמה גופים, כל אחד בשורה
        pre = []
        for j in range(i - 1, max(i - 8, -1), -1):
            if nums_in(L[j], known) and L[j].endswith(":") and re.search("הכשר|כשרות|הלכתי", L[j]):
                pre, funds = [L[j]], funds + nums_in(L[j], known)
                break
            if MARK.match(L[j]):
                break
        used = b
        e = b                                        # כמה גופים באותו משפט: הנוסח נמשך עד סופו
        while e + 1 < len(L) and e - b < 4 and not nums_in(L[e], known) and not re.search(r"[.:]\)?$|[.;]\s*$", L[e]):
            e += 1
        block = block + L[b + 1:e + 1]
        # הנוסח: בלי שורות הטבלה
        txt = [l for l in (pre or [L[i - 1]] if i and (pre or re.search(r"הלכתי|כשרות|השירות", L[i - 1])) else []) + block
               if not re.search(r"^\d{7}\s|\s\d{7}$|\s\d{1,3}\.$|^מספר קרן|^מס'$|^בורסה שם", l)][:14]
        out.append((names, re.sub(r"\s+", " ", " ".join(txt)).strip(), set(funds)))
    return out


def he(d):
    return f"{d[8:10]}/{d[5:7]}/{d[:4]}"


LABEL = {"ק121": "דוח שנתי", "ק131": "תשקיף הקמה", "ק125": "שינוי הסכם קרן", "ק141": "תשקיף מנהל הקרן"}


def main():
    R = json.load(open(pf.INDEX, encoding="utf-8"))["reports"]
    funds = json.load(open(os.path.join(pf.OUT, "funds.json"), encoding="utf-8"))
    by = defaultdict(lambda: defaultdict(list))
    mgr = {}
    for rid, r in sorted(R.items(), key=lambda kv: (kv[1]["pub"], int(kv[0]))):
        if not r["files"]:
            continue
        if r["form"] == "ק141":
            mgr.setdefault(r["mgr"], []).append((rid, r))
        elif len(r["funds"]) <= 6:
            for f in r["funds"]:
                by[f][r["form"]].append((rid, r))

    def text(rid, r):
        return "\n".join(pf.read_text(rid, k) for k in range(len(r["files"])))

    mq = defaultdict(list)          # קרן -> [(גופים, נוסח, תווית)]
    mgen = defaultdict(list)        # מנהל -> נוסח כללי שאינו משויך לקרנות
    for m, reps in mgr.items():
        # רק התשקיף האחרון (ותיקון שלו מאותו תאריך)
        rid, r = reps[-1]
        for names, s, fs in manager_section(text(rid, r), funds):
            lab = f"[{LABEL['ק141']} {he(r['pub'])}] {s}"
            for f in fs:
                mq[f].append((names, lab))
            if not fs and lab not in mgen[m]:
                mgen[m].append(lab)

    rows, hits, cnt = [], {}, Counter()
    for fid, f in funds.items():
        cols, seen, src, docs = defaultdict(list), [], [], by.get(fid, {})
        use = []
        if docs.get("ק121"):
            use.append(docs["ק121"][-1])
        use += [x for x in docs.get("ק125", []) if not use or x[1]["pub"] > use[0][1]["pub"]]
        use += docs.get("ק131", [])[-2:]
        for rid, r in use:
            src.append(f"{LABEL[r['form']]} {he(r['pub'])}: https://maya.tase.co.il/he/reports/{rid}")
            for s in passages(text(rid, r)):
                k = norm(s)
                if any(k in x for x in seen):
                    continue
                seen.append(k)
                for n in bodies_of(s) or [GENERAL]:
                    cols[n].append(f"[{LABEL[r['form']]} {he(r['pub'])}] {s}")
        own = [n for n in NAMES if cols[n]]
        listed = []
        for names, lab in mq.get(fid, []):
            for n in names:
                listed.append(n)
                if lab not in cols[n]:
                    cols[n].append(lab)
        all_b = [n for n in NAMES if cols[n]]
        status = "" if use else "לא נמצא תשקיף"
        if all_b or cols[GENERAL] or f["kosher"]:
            hits[fid] = all_b
        for n in all_b:
            cnt[n] += 1
        rows.append([fid, f["name"], f["mgr"], f["type"], "כן" if f["kosher"] else "", " + ".join(all_b),
                     " + ".join(own), " + ".join(n for n in NAMES if n in listed)]
                    + ["\n\n".join(cols[n]) for n in NAMES] + ["\n\n".join(cols[GENERAL])]
                    + ["\n\n".join(mgen.get(f["mgr"], [])) if (all_b or cols[GENERAL] or f["kosher"]) else "", status, "\n".join(src)])
    rows.sort(key=lambda r: (r[2], not r[5], r[1]))
    with open(os.path.join(pf.OUT, "kashrut.csv"), "w", encoding="utf-8-sig", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["מספר קרן", "שם קרן", "מנהל קרן", "סוג", 'מסומנת "קרן כשרה" במאיה', "גופי כשרות", "לפי תשקיף הקרן",
                    "לפי רשימת תשקיף המנהל"] + NAMES + [GENERAL, "נוסח כללי בתשקיף המנהל (לא משויך לקרן)", "הערה", "מקורות"])
        w.writerows(rows)
    json.dump(dict(sorted(hits.items())), open(os.path.join(pf.OUT, "kashrut_hits.json"), "w", encoding="utf-8"),
              ensure_ascii=False, indent=0)
    print(f"{len(rows)} קרנות; עם גוף כשרות: {sum(1 for r in rows if r[5])}; " + ", ".join(f"{n}: {c}" for n, c in cnt.items())
          + f"; אזכור בלי שם: {sum(1 for r in rows if not r[5] and r[12])}; כשרות במאיה בלי גוף: {sum(1 for r in rows if r[4] and not r[5])}"
          + f"; בלי מסמך: {sum(1 for r in rows if r[14])}")


if __name__ == "__main__":
    main()
