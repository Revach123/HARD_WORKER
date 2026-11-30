"""registry_name_questions.py - שאלות "מה השם הנכון" ברשימת "ממתין לאישור", מול רשם החברות / השותפויות (data.gov.il).

לכל שאלה פתוחה מסוג name (שלא נענתה ב-D1):
  - המועמדים: השם שבשאלה + האפשרויות (בלי ההסבר שבסוגריים "(כמו בתרשים)"; אפשרויות שאינן שם - "אותה חברה",
    "שתי חברות", "לא ידוע" - לא נחשבות).
  - כשבשאלה מופיע מספר חברה (5xxxxxxxx) - השם ברשם לפי המספר, אם הוא אחד המועמדים.
  - אחרת: מועמד אחד בדיוק שקיים ברשם בהתאמה מלאה (אחרי נרמול) -> תשובה = השם כפי שהוא ברשם.
  - אף מועמד ברשם / יותר ממועמד אחד ברשם (אולי שתי חברות שונות) -> נשאר פתוח לבדיקת המפקח, עם הסיבה.
התשובות נכתבות ל-holdings_review ב-D1 (ON CONFLICT DO NOTHING - לא דורס הכרעה קיימת), ו-review_apply מחיל אותן
בריצה הבאה של רשימת הסקירה. דוח: data/holdings/registry_name_questions.json (מה נענה, מה נשאר פתוח ולמה).

env: PENDING (נתיב pending.json), CF_ACCOUNT_ID, CF_D1_TOKEN, DRY_RUN=1 (בלי כתיבה ל-D1).
"""
import datetime
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request

SRC = {"companies": ("f004176c-b85f-4542-8901-7b3176f9a054", "שם חברה", "מספר חברה", "סטטוס חברה"),
       "partnerships": ("139aa193-fabb-4f6b-a71b-0bb40fd73eb2", "שם שותפות", "מספר שותפות", "סטטוס תאגיד")}
H = {"User-Agent": "Mozilla/5.0", "Accept": "application/json", "Referer": "https://data.gov.il/"}
DB = "cfacee10-f755-4f6a-9a00-9c741b7218c3"   # securities_db - טבלת holdings_review
NOT_NAME = re.compile(r"אותה\s+(?:חברה|ישות)|שתי\s+חברות|חבר(?:ה|ות)\s+(?:נפרד|שונ|אחר)|לא\s+ידוע|לא\s+בטוח|להשאיר|לבדוק|"
                      r"שם\s+אחר|אף\s+אחד|לא\s+החזקה|לא\s+לכלול")
EXPL = re.compile(r"\s*\((?=[^()]*(?:כמו|כפי|לפי|בתרשים|בדוח|בביאור|בנספח|בפרק|ברשימ|בטבל|בהגדרות|בתקנה|הנוסח|השם))[^()]*\)\s*$")
HP = re.compile(r"(?<!\d)(5\d{8})(?!\d)")
DEAD = re.compile(r"מחוק|מחוסל|פירוק|מבוטל|התפרק")


def norm(s):
    s = (s or "").replace("~", '"').replace("״", '"').replace("''", '"').replace("׳", "'")
    s = re.sub(r'בע"מ|בעמ\b|\bL\.?T\.?D\.?|\bLimited\b|\bInc\.?', " ", s, flags=re.I)
    s = re.sub(r"[.,'\"\-–־()\[\]/]", " ", s)
    return re.sub(r"\s+", " ", s).strip().lower()


def pretty(s):
    return re.sub(r"\s+", " ", (s or "").replace("~", '"')).strip()


def clean_option(o):
    o = (o or "").strip()
    if not o or NOT_NAME.search(o):
        return None
    o = EXPL.sub("", o).strip()
    if len(o) > 90 or not re.search(r"[א-תA-Za-z]", o):
        return None
    return o


def lookup(q, by_number=False):
    """[(שם, מספר, סטטוס, מאגר)] - עד 30 תוצאות מכל מאגר."""
    out = []
    for src, (rid, kname, kno, kstat) in SRC.items():
        if by_number and src != "companies":
            continue
        params = {"resource_id": rid, "limit": 30}
        if by_number:
            params["filters"] = json.dumps({kno: int(q)})
        else:
            params["q"] = q
        url = "https://data.gov.il/api/3/action/datastore_search?" + urllib.parse.urlencode(params)
        for attempt in range(3):
            try:
                with urllib.request.urlopen(urllib.request.Request(url, headers=H), timeout=40) as r:
                    recs = json.load(r)["result"]["records"]
                break
            except Exception as e:  # noqa: BLE001
                if attempt == 2:
                    raise RuntimeError(f"data.gov.il: {e}") from None
                time.sleep(3 * (attempt + 1))
        for rec in recs:
            out.append((rec.get(kname) or "", str(rec.get(kno) or ""), rec.get(kstat) or "", src))
        time.sleep(0.4)
    return out


def d1(sql, params=None):
    url = f"https://api.cloudflare.com/client/v4/accounts/{os.environ['CF_ACCOUNT_ID']}/d1/database/{DB}/query"
    req = urllib.request.Request(url, data=json.dumps({"sql": sql, "params": params or []}).encode(), method="POST",
                                 headers={"Authorization": "Bearer " + os.environ["CF_D1_TOKEN"],
                                          "Content-Type": "application/json"})
    d = json.load(urllib.request.urlopen(req, timeout=60))
    if not d.get("success"):
        raise SystemExit(f"D1: {d.get('errors')}")
    return d["result"][0].get("results") or []


def decide(q):
    """(תשובה או None, סיבה, פרטי הרשם)"""
    cands = {}
    for o in [q.get("holding")] + list(q.get("options") or []):
        c = clean_option(o)
        if c and norm(c):
            cands.setdefault(norm(c), c)
    if len(cands) < 2:      # שאלה שאין בה שני נוסחי שם לבחור ביניהם ("אותה חברה?") - למפקח
        return None, "פחות משני נוסחי שם לבחירה", []
    text = " ".join(str(q.get(k) or "") for k in ("question", "text", "context"))
    nums = sorted(set(HP.findall(text)))
    if len(nums) == 1:
        recs = lookup(nums[0], by_number=True)
        if recs:
            name, no, stat, _ = recs[0]
            if norm(name) in cands:
                return pretty(name), f"לפי מספר החברה {no} שבשאלה", [{"name": pretty(name), "no": no, "status": stat}]
            return None, f"מספר החברה {no} שבשאלה רשום בשם '{pretty(name)}' - לא אחד המועמדים", \
                [{"name": pretty(name), "no": no, "status": stat}]
    found = {}
    for k, c in cands.items():
        for name, no, stat, src in lookup(c):
            if norm(name) == k:
                found.setdefault(k, {"name": pretty(name), "no": no, "status": stat, "src": src})
    if len(found) == 1:
        (k, rec), = found.items()
        return rec["name"], f"רק '{cands[k]}' קיים ברשם ({rec['no']})", [rec]
    if not found:
        return None, "אף אחד מהשמות לא נמצא ברשם בהתאמה מלאה", []
    return None, "יותר משם אחד קיים ברשם - ייתכן ששתי חברות שונות", list(found.values())


def main():
    pend = json.load(open(os.environ.get("PENDING", "pending.json")))
    dry = os.environ.get("DRY_RUN") == "1"
    have = set() if dry else {r["item_id"] for r in d1("SELECT item_id FROM holdings_review")}
    now = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")
    answered, left = [], []
    for r in pend.get("reports", []):
        rid = str(r.get("report_id"))
        for q in r.get("questions") or []:
            if q.get("field") != "name" or not q.get("id"):
                continue
            iid = f"{rid}:{q['id']}"
            if iid in have:
                continue
            try:
                ans, why, recs = decide(q)
            except RuntimeError as e:
                print(f"{iid}: {e}", file=sys.stderr)
                continue
            row = {"item_id": iid, "company": r.get("company"), "holding": q.get("holding"),
                   "question": (q.get("question") or q.get("text") or "")[:300], "reason": why, "registry": recs}
            if ans:
                stat = recs[0].get("status") if recs else ""
                note = f"רשם (אוטומטי): {why}" + (f"; סטטוס ברשם: {stat}" if stat and DEAD.search(stat) else "")
                row["answer"] = ans
                if stat and DEAD.search(stat):
                    row["attention"] = f"סטטוס ברשם: {stat} - לבדוק אם להעביר להחזקות לשעבר"
                if not dry:
                    d1("""INSERT INTO holdings_review (item_id, report_id, kind, decision, value, note, decided_at)
                          VALUES (?, ?, 'question', 'answer', ?, ?, ?) ON CONFLICT(item_id) DO NOTHING""",
                       [iid, rid[:20], ans[:400], note[:400], now])
                answered.append(row)
            else:
                left.append(row)
            print(("V " if ans else "? ") + iid + " | " + (ans or why))
    out = {"built": now, "dry_run": dry, "answered": answered, "open": left}
    os.makedirs("data/holdings", exist_ok=True)
    json.dump(out, open("data/holdings/registry_name_questions.json", "w"), ensure_ascii=False, indent=1)
    print(f"נענו {len(answered)}, נשארו פתוחות {len(left)}")


if __name__ == "__main__":
    main()
