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


def rx(p):
    """ביטוי שסובל רווחים מיותרים בתוך מילה - יש קבצים שבהם האותיות מפוזרות ("המכו ן לכלכל ה")."""
    return re.compile(re.sub(r"(?<=[א-ת]) (?=[א-ת(])", r"\\s*", re.sub(r"(?<=[א-ת])(?=[א-ת])", " ?", p)))


BODIES = [
    ("העדה החרדית", rx(rf"בד{G} ?(?:צ|ץ)|העדה החרדית|ועד הפיקוח")),
    ("גלאט הון", rx(r"ואזנר|קרליץ|גלאט|ועד ההלכה")),
    ("הרב דביר", rx(rf"דביר|מכון ל?כלכלה|כלכלה (?:על[- ]*פי|ע{G}פ) ה?הלכה|י?יעוץ הלכתי,? כספים")),
    ("ועד הרבנים לחיסכון ופנסיה כהלכה", rx(r"ועד הרבנים|חיסכון ופנסיה|(?:פנסיה|תשואה) כהלכה")),
]
NAMES = [b for b, _ in BODIES]
GENERAL = "אזכור כשרות בלי שם גוף"
# "קרן כשרה" בתקנות = קרן שמותר להחזיק, ולא כשרות הלכתית; לכן רק "הקרן הינה קרן כשרה" / "אישור כשרות" וכד'
KEY = rx(r"הלכתי|(?:הקרן|הקרן ?(?:היא|הינה|הנה)) קרן כשרה|כשר(?:ה|ות)? (?:מבחינה|למהדרין)|(?:על[- ]*פי|לפי|בדרישות) ה?הלכה|"
         rf"איסורי? (?:שבת|ריבית|תורה)|חילול שב|(?:תעודת|אישור|אישורי|תעודות) כשרות|לכשרות|ועד הרבנים|קרליץ|ואזנר|העדה החרדית|בד{G} ?(?:צ|ץ)|"
         r"הרב (?:אריה )?דביר|גלאט|גורם רבני|סמכות רבנית")
NOT_KEY = re.compile(r"כמשמעותה? בתקנ|כהגדרתה? בתקנ|שריעה")
MARK = re.compile(r"^(?:\(?\s?\d{1,2}(?:\.\d{1,2}){0,4}\s?[).]\s|\(\s?\d{1,2}\s?\)|\.\s?\d{1,2}\s|\d{1,2}\s\.\s|\(?[א-ת]\)\s|\([א-ת]\)|[א-ת]\.\s|[•·*-]\s|\d{1,2}\s(?=[א-ת]))")
PAGE = re.compile(r"^(?:-?\s?\d{1,3}\s?-?|[_\s]+|עמוד \d+.*)$")
HEAD = rx(r"^קבלת אישור(?:י|ים)?(?: כשרות| הלכתי| הלכתיים)[^.]{0,20}$")       # כותרת הפרק ההלכתי
MORE = rx(r"האישור|בתוקף|כמו כן|תעודה")
TAIL = rx(r"בגין הפיקוח|לא תשולם תמורה|תמורה מנכסי הקרן")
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
        while a > 0 and i - a < 14 and not MARK.match(L[a]) and not HEAD.match(L[a]) and not heading(L[a - 1]) and not (
                L[a - 1].endswith(".") and len(L[a - 1]) < 75):
            a -= 1
        if a > 0 and heading(L[a - 1]) and KEY.search(L[a - 1]):
            a -= 1
        b = i
        while b + 1 < len(L) and b - i < 22 and not MARK.match(L[b + 1]) and not heading(L[b + 1]):
            if L[b].endswith((".", ";")) and len(L[b]) < 75 and not KEY.search(L[b + 1]) and not MORE.search(L[b + 1]):
                break
            b += 1
        if spans and a <= spans[-1][1]:
            a = spans[-1][1] + 1
        spans.append([a, b])
    # סעיפי המשנה של אותו פרק ("מובהר בזה, כי: (1)... (2)... (3)...") - ציטוט אחד רצוף
    full = []
    for a, b in spans:
        while b + 1 < len(L) and TAIL.search(L[b + 1]):
            b += 1
        if full and a - full[-1][1] <= 5 and not any(re.match(r"^(?:ה?קרן|הקרן) .{0,40}כשר", L[x]) for x in (a, full[-1][0])):
            full[-1][1] = max(b, full[-1][1])
        else:
            full.append([a, b])
    out = []
    for a, b in full:
        part = L[a:b + 1]
        if any("טלפון" in l or "פקס" in l or "הסכם קרן שנערך" in l for l in part):     # עמוד השער: רק השורות שבהן האזכור
            part = [l for l in part if KEY.search(l)]
        s = re.sub(r"\s+", " ", " ".join(part)).strip()
        if len(norm(s)) > 8 and s not in out and "שריעה" not in s:
            out.append(s)
    return [s for i, s in enumerate(out) if not any(i != j and norm(s) in norm(o) for j, o in enumerate(out))]


def bodies_of(s):
    return [n for n, r in BODIES if r.search(s)]


VOCAB = Counter()


def unsplit(s):
    """מאחה מילים שנשברו ברווח מיותר, לפי המילים שבשאר הציטוטים. שום אות אינה משתנה."""
    w = s.split(" ")
    i = 0
    while i < len(w) - 1:
        done = False
        for n in (4, 3, 2):
            part = w[i:i + n]
            if len(part) == n and all(re.fullmatch(r'[("]*[א-ת"]+[-).,:;"]*', x) for x in part):
                j, bare = "".join(part), [re.sub(r"[^א-ת]", "", x) for x in part]
                if VOCAB[re.sub(r"[^א-ת]", "", j)] > 8 * max(1, min(VOCAB[x] for x in bare)) and not re.search(r"[).,:;]", "".join(part[:-1])):
                    w[i:i + n] = [j]
                    done = True
                    break
        i += 0 if done and i < len(w) - 1 and len(w[i]) < 3 else 1
    return " ".join(w)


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
        if not funds:                                # שירות "לקרנות שונות" - הסעיף כולו, מהכותרת ועד הסעיף הבא
            sec = re.compile(r"^(?:\d{1,2}(?:\.\d{1,2})+\.?|[*▪•])\s")
            x = next((j for j in range(i, max(i - 9, -1), -1) if sec.match(L[j])), None)
            if x is not None:
                y = x
                while y + 1 < len(L) and y - x < 30 and not sec.match(L[y + 1]):
                    y += 1
                txt = L[x:y + 1]
        out.append((names, re.sub(r"\s+", " ", " ".join(txt)).strip(), set(funds)))
    return out


def he(d):
    return f"{d[8:10]}/{d[5:7]}/{d[:4]}"


def pdf(r, prefer=None):
    """קישור ישיר ל-PDF. בתשקיף הקמה יש שני קבצים (הסכם קרן ותשקיף) - prefer בוחר את התשקיף."""
    fs = r["files"]
    if not fs:
        return ""
    k = next((k for k in range(len(fs)) if prefer and prefer(k)), 0)
    return "https://mayafiles.tase.co.il/" + fs[k]["url"]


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

    plan, cache = {}, {}
    for fid in funds:
        docs = by.get(fid, {})
        cur = docs.get("ק121", [])[-1:]
        cur += [x for x in docs.get("ק125", []) if not cur or x[1]["pub"] > cur[0][1]["pub"]]
        est = docs.get("ק131", [])[-2:]
        if not docs.get("ק121"):            # קרן חדשה - תשקיף ההקמה הוא המסמך העדכני
            cur, est = est + cur, []
        plan[fid] = cur, est
        for rid, r in cur + est:
            if rid not in cache:
                cache[rid] = passages(text(rid, r))
    for ps in cache.values():
        for s in ps:
            VOCAB.update(re.sub(r"[^א-ת]", "", x) for x in s.split(" "))

    def links(fid, cur, est):
        def new_pros(rid):                   # הקובץ שכותרתו "תשקיף קרן חדשה", ולא הסכם הקרן
            return lambda k: "תאריך התשקיף" in pf.read_text(rid, k)
        ann = by.get(fid, {}).get("ק121", [])[-1:]
        fnd = by.get(fid, {}).get("ק131", [])[-1:]
        m = mgr.get(funds[fid]["mgr"], [])[-1:]
        return (pdf(ann[0][1]) if ann else "", pdf(fnd[0][1], new_pros(fnd[0][0])) if fnd else "", pdf(m[0][1]) if m else "")

    rows, hits, cnt = [], {}, Counter()
    for fid, f in funds.items():
        cols, seen, src, note = defaultdict(list), [], [], []
        cur, est = plan[fid]
        now, old = set(), set()
        for (rid, r), box in [(x, now) for x in cur] + [(x, old) for x in est]:
            src.append(f"{LABEL[r['form']]} {he(r['pub'])}: https://maya.tase.co.il/he/reports/{rid}")
            ps = cache[rid]
            allb = {n for s in ps for n in bodies_of(s)}
            box |= allb
            if "העדה החרדית" in allb and not any(rx(rf"בד{G} ?(?:צ|ץ)|החרדית|הפיקוח ההלכתי").search(s) for s in ps):
                note.append(f"ב{LABEL[r['form']]} כתוב רק \"ועד הפיקוח\", בלי שם מלא")
            for s in ps:
                k = norm(s)
                if any(k in x for x in seen):
                    continue
                seen.append(k)
                for n in bodies_of(s) or [GENERAL]:
                    cols[n].append(f"[{LABEL[r['form']]} {he(r['pub'])}] {unsplit(s)}")
        listed = []
        for names, lab in mq.get(fid, []):
            for n in names:
                listed.append(n)
                if lab not in cols[n]:
                    cols[n].append(lab)
        all_b = [n for n in NAMES if n in now or n in listed]
        past = [n for n in NAMES if n in old and n not in all_b]
        if past:
            note.append("רק בתשקיף ההקמה, לא במסמך העדכני: " + ", ".join(past))
        if not cur and not est:
            note.insert(0, "לא נמצא תשקיף")
        elif any(x.get("note") == "פגום" for _, r in cur for x in r["files"]):
            note.append("הטקסט במסמך פגום חלקית")
        if f["kosher"] and not all_b and cur:
            note.append("מסומנת כשרה במאיה, ואין שם גוף במסמכים שנמצאו")
        if all_b or past or cols[GENERAL] or f["kosher"]:
            hits[fid] = all_b
        for n in all_b:
            cnt[n] += 1
        rows.append([fid, f["name"], f["mgr"], f["type"], "כן" if f["kosher"] else "", " + ".join(all_b),
                     " + ".join(n for n in NAMES if n in now), " + ".join(n for n in NAMES if n in listed)]
                    + ["\n\n".join(cols[n]) for n in NAMES] + ["\n\n".join(cols[GENERAL])]
                    + ["\n\n".join(mgen.get(f["mgr"], [])) if (all_b or cols[GENERAL] or f["kosher"]) else "",
                       "; ".join(dict.fromkeys(note)), *links(fid, cur, est), "\n".join(src)])
    rows.sort(key=lambda r: (r[2], not r[5], r[1]))
    with open(os.path.join(pf.OUT, "kashrut.csv"), "w", encoding="utf-8-sig", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["מספר קרן", "שם קרן", "מנהל קרן", "סוג", 'מסומנת "קרן כשרה" במאיה', "גופי כשרות", "לפי המסמך העדכני של הקרן",
                    "לפי רשימת תשקיף המנהל"] + NAMES + [GENERAL, "נוסח כללי בתשקיף המנהל (לא משויך לקרן)", "הערה", "קישור: דוח שנתי של הקרן", "קישור: תשקיף ההקמה של הקרן", "קישור: התשקיף המלא של מנהל הקרן", "מקורות"])
        w.writerows(rows)
    json.dump(dict(sorted(hits.items())), open(os.path.join(pf.OUT, "kashrut_hits.json"), "w", encoding="utf-8"),
              ensure_ascii=False, indent=0)
    print(f"{len(rows)} קרנות; עם גוף כשרות: {sum(1 for r in rows if r[5])}; " + ", ".join(f"{n}: {c}" for n, c in cnt.items())
          + f"; אזכור בלי שם: {sum(1 for r in rows if not r[5] and r[12])}; כשרות במאיה בלי גוף: {sum(1 for r in rows if r[4] and not r[5])}"
          + f"; בלי מסמך: {sum(1 for r in rows if "לא נמצא" in r[14])}")


if __name__ == "__main__":
    main()
