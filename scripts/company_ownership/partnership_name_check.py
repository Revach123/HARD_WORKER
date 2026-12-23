"""בדיקה חד-פעמית (23/12): שמות שותפויות מהדוחות שלא נמצאו ברשם השותפויות - למה.
קורא את registry_name_cache.json של Revach (CACHE), מוריד את רשם השותפויות המלא מ-data.gov.il,
ומדפיס לכל שם מועמדים לפי כמה כללים, מהמחמיר למקל. לא כותב לשום מקום - רק דוח (stdout + REPORT).
"""
import difflib, json, os, re, time, urllib.parse, urllib.request

BASE = "https://data.gov.il/api/3/action/datastore_search"
RESOURCE = "139aa193-fabb-4f6b-a71b-0bb40fd73eb2"   # רשם השותפויות (כמו load_partnerships.py ב-Revach)
HEAD = {"User-Agent": "Mozilla/5.0", "Accept": "application/json", "Referer": "https://data.gov.il/"}


def fetch_all():
    out, off = [], 0
    while True:
        qs = urllib.parse.urlencode({"resource_id": RESOURCE, "limit": 32000, "offset": off})
        with urllib.request.urlopen(urllib.request.Request(f"{BASE}?{qs}", headers=HEAD), timeout=180) as r:
            page = json.loads(r.read().decode("utf-8")).get("result", {}).get("records", [])
        if not page:
            break
        out += page
        off += len(page)
        if len(page) < 32000:
            break
        time.sleep(0.3)
    return out


def strip_lp(s):
    s = str(s or "").replace("~", '"').replace("שותפות מוגבלת", " ")
    s = re.sub(r"\([^)]*\)", " ", s)                       # כמו normalize_a
    return s


def words(s):
    s = re.sub(r"[\"'״׳]", "", strip_lp(s))
    s = re.sub(r"[^א-ת0-9A-Za-z]+", " ", s)
    return [w for w in s.lower().split() if w]


def joined(s):
    return "".join(words(s))


def defective(s):
    """בלי ו/י באמצע מילים - כתיב מלא / חסר (פרויקט / פרוייקט, שרותי / שירותי, סינרגי / סינרג'י)."""
    return "".join(w[0] + re.sub(r"[וי]", "", w[1:]) for w in words(s))


def main():
    cache = json.load(open(os.environ["CACHE"], encoding="utf-8"))
    names = sorted(k for k, v in cache.items() if not v.get("hp") and "שותפות מוגבלת" in k and "שם לא מצוין" not in k)
    recs = fetch_all()
    print(f"{len(names)} שמות, {len(recs)} שותפויות ברשם")
    reg = [(str(r.get("שם שותפות") or ""), str(r.get("מספר שותפות") or ""), str(r.get("סטטוס תאגיד") or "")) for r in recs]
    by_j, by_d = {}, {}
    for nm, num, st in reg:
        by_j.setdefault(joined(nm), []).append((nm, num, st))
        by_d.setdefault(defective(nm), []).append((nm, num, st))
    jkeys = list(by_j)
    lines = []
    for n in names:
        j, d, ws = joined(n), defective(n), set(words(n))
        found = []
        if by_j.get(j):
            found += [("רווחים/מקפים/פיסוק", x) for x in by_j[j]]
        elif by_d.get(d):
            found += [("כתיב מלא/חסר", x) for x in by_d[d]]
        else:
            for k in difflib.get_close_matches(j, jkeys, n=3, cutoff=0.82):
                found += [(f"דומה {difflib.SequenceMatcher(None, j, k).ratio():.2f}", x) for x in by_j[k]]
            if len(ws) >= 2:
                sub = [x for nm, num, st in reg for x in [(nm, num, st)] if ws and set(words(nm)) >= ws and len(words(nm)) <= len(ws) + 3]
                found += [("מכיל את כל המילים", x) for x in sub[:5]]
        lines.append(f"## {n}")
        if not found:
            lines.append("   (אין מועמד)")
        for how, (nm, num, st) in found[:6]:
            lines.append(f"   {how} | {nm} | {num} | {st}")
    rep = "\n".join(lines)
    print(rep)
    if os.environ.get("REPORT"):
        open(os.environ["REPORT"], "w", encoding="utf-8").write(rep)


if __name__ == "__main__":
    main()
