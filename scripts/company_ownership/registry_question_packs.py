#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""registry_question_packs.py - חבילות לסוכן REG: חברות בת ישראליות (שם בעברית) שלא קושרו לרשם, ומועמדים מהרשמים
הציבוריים ב-data.gov.il (חברות / שותפויות / אגודות שיתופיות), כדי שהסוכן יכריע אם אחד מהם הוא אותה חברה.

קלט: revach/data/holdings/{extracted_subsidiaries,registry_name_cache}.json, revach/data/registry/maya_companies_full.json.
פלט: wp/reg/batch_<NNN>.json (50 פריטים בכל קובץ) + wp/reg/index.json (שם -> קובץ). פריטים שכבר בנויים מדולגים.
N = כמה פריטים בריצה (ברירת מחדל: הכול)."""
import hashlib
import json
import os
import re
import time
import urllib.parse
import urllib.request

R = "revach/data/"
OUT = "wp/reg"
API = "https://data.gov.il/api/3/action/"
H = {"User-Agent": "Mozilla/5.0", "Accept": "application/json", "Referer": "https://data.gov.il/"}
SRC = {"companies": "f004176c-b85f-4542-8901-7b3176f9a054",
       "partnerships": "139aa193-fabb-4f6b-a71b-0bb40fd73eb2"}
SKIP = re.compile(r"לא מצוין|לא צוין|לא נקוב|\(שם|שם לא")
# חברה זרה (סיומת זרה / מדינה בשם) - לא ברשם הישראלי
FOREIGN = re.compile(r"\b(B\.?\s?V\.?|JSC|Jsc|GmbH|LLC|Inc\.?|S\.?A\.?S?|S\.?R\.?L|Kft|Sp\.? ?z|AG|SE|Corp\.?|EOOD|OOD|d\.o\.o|N\.V)\b"
                     r"|הולנד|בולגריה|הודו|ארה\"ב|רומניה|פולין|גרמניה|קפריסין|אנגליה|בריטניה|סרביה|יוון|הונגריה|ספרד|איטליה|צרפת"
                     r"|קנדה|אוסטרליה|לטביה|צ'כיה|אוקראינה|רוסיה|סין|יפן|קרואטיה|מונטנגרו|אוסטריה|שוויץ|בלגיה|לוקסמבורג|אירלנד|ניו יורק|דלאוור")
SUFFIX = re.compile(r"""\s*(בע"מ|בע״מ|בעמ|בע'מ|ש\.?מ\.?|ש"מ|שותפות מוגבלת|אגש"ח|אגודה שיתופית(?: חקלאית)?|Ltd\.?|LP)\s*$""")


def get(action, params, tries=3):
    url = API + action + "?" + urllib.parse.urlencode(params)
    for a in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=H), timeout=40) as r:
                return json.load(r)["result"]
        except Exception as e:
            if a == tries - 1:
                print(f"   api {action} {params.get('q', '')[:40]}: {type(e).__name__}")
                return None
            time.sleep(2 * (a + 1))


def coop_resource():
    """מאגר האגודות השיתופיות ב-data.gov.il (מזהה המשאב לא קבוע אצלנו - מחפשים)."""
    res = get("package_search", {"q": "אגודות שיתופיות", "rows": 10})
    for p in (res or {}).get("results") or []:
        for r in p.get("resources") or []:
            if r.get("datastore_active") and re.search(r"אגוד", (p.get("title") or "") + (r.get("name") or "")):
                print(f"coop resource: {p.get('title')} / {r.get('name')} {r['id']}")
                return r["id"]
    print("coop resource: לא נמצא")
    return None


def clean(n):
    s = re.sub(r"[\"'״׳]", "", n)
    s = re.sub(r"[^\w\s]", " ", s)
    return re.sub(r"\s+", " ", s).strip()


GENERIC = {"חברה", "חברת", "חב", "בע", "מ", "בעמ", "שותפות", "השותפות", "מוגבלת", "שמ", "ש", "אגשח", "אגודה", "שיתופית",
           "חקלאית", "שותף", "כללי", "קבוצת", "אחזקות", "החזקות", "השקעות", "ישראל", "לישראל", "בישראל", "Ltd", "LTD",
           "Limited", "LP", "Company", "Co", "The", "Israel"}


def queries(name):
    base = SUFFIX.sub("", name).strip()
    base = SUFFIX.sub("", base).strip()
    nopar = re.sub(r"\([^)]*\)", " ", base)
    noyear = re.sub(r"\b(19|20)\d\d\b|\b\d{1,3}\b", " ", nopar)
    toks = [t for t in clean(noyear).split() if len(t) > 1 and t not in GENERIC]
    if toks:
        qs_core = " ".join(toks)   # כל המילים המבדילות, בלי מילים כלליות (שותפות מוגבלת, חברה, בע"מ, אגש"ח...)
    qs = [clean(name), clean(base), clean(nopar), clean(noyear)]
    if toks:
        qs.append(qs_core)
    sp = re.sub(r"(?<=\d)(?=[א-תA-Za-z])|(?<=[א-תA-Za-z])(?=\d)", " ", clean(noyear))   # "32פייננס" -> "32 פייננס"
    qs.append(sp)
    he = [t for t in toks if re.search(r"[א-ת]", t)]
    la = [t for t in toks if re.search(r"[A-Za-z]", t)]
    if he and la:
        qs.append(" ".join(he))
        if len("".join(la)) >= 4:
            qs.append(" ".join(la))
    # בלי אות שימוש בתחילת מילה ("באשקלון" -> "אשקלון")
    st = [re.sub(r"^[בל](?=[א-ת]{4,})", "", t) for t in he]
    if st != he:
        qs.append(" ".join(st))
    if len(toks) >= 2:
        qs.append(" ".join(toks[:2]))
        qs.append(" ".join(sorted(toks, key=len, reverse=True)[:2]))
    if toks:
        qs.append(max(toks, key=len))
    out = []
    for q in qs:
        if q and q not in out and len(q) > 1:
            out.append(q)
    return out


def rec_out(src, rec, q):
    rec = {k: v for k, v in rec.items() if k not in ("_id", "rank", "_full_text") and v not in (None, "")}
    rec = {k: (v[:160] if isinstance(v, str) else v) for k, v in rec.items()}
    return {"source": src, "matched_by": q, **rec}


def rid_of(rec):
    for k, v in rec.items():
        if re.search(r"מספר|number|_id$", k, re.I) and k not in ("source", "matched_by") and re.fullmatch(r"\d{6,10}", str(v)):
            return str(v)
    return json.dumps(rec, ensure_ascii=False, sort_keys=True)[:120]


def main():
    ex = json.load(open(R + "holdings/extracted_subsidiaries.json", encoding="utf-8"))["parents"]
    cache = json.load(open(R + "holdings/registry_name_cache.json", encoding="utf-8"))
    maya = {str(c.get("corporateNo")): c.get("longName") or c.get("name")
            for c in json.load(open(R + "registry/maya_companies_full.json", encoding="utf-8"))["companies"]}
    items = {}
    for php, p in ex.items():
        kids = p.get("children") or []
        for c in kids:
            n = c.get("name") or ""
            if c.get("hp") or not re.search(r"[א-ת]", n) or SKIP.search(n) or FOREIGN.search(n):
                continue
            it = items.setdefault(n, {"name": n, "parents": [], "cache": cache.get(n)})
            it["parents"].append({
                "parent_hp": php, "parent_name": (maya.get(php) or "").strip() or None, "report": p.get("report"),
                "report_url": f"https://maya.tase.co.il/reports/details/{p.get('report')}" if p.get("report") else None,
                "child": {k: c.get(k) for k in ("raw", "type", "vot", "via", "kind") if c.get(k) not in (None, "")},
                "siblings_in_registry": [{"name": s["name"], "hp": s["hp"]} for s in kids if s.get("hp")][:40]})
    os.makedirs(OUT, exist_ok=True)
    idx_p = os.path.join(OUT, "index.json")
    idx = json.load(open(idx_p, encoding="utf-8")) if os.path.exists(idx_p) else {}
    todo = [n for n in sorted(items) if n not in idx][:int(os.environ.get("N") or 10 ** 9)]
    print(f"REG: {len(items)} שמות, {len(todo)} לבנייה")
    coop = coop_resource()
    srcs = dict(SRC, **({"cooperatives": coop} if coop else {}))
    nb = max([int(re.search(r"\d+", f).group()) for f in os.listdir(OUT) if f.startswith("batch_")] or [-1]) + 1
    batch, built = [], 0

    def flush():
        nonlocal nb, batch
        if not batch:
            return
        f = f"batch_{nb:03d}.json"
        json.dump({"batch": f, "items": batch}, open(os.path.join(OUT, f), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        for it in batch:
            idx[it["name"]] = f
        json.dump(idx, open(idx_p, "w", encoding="utf-8"), ensure_ascii=False, indent=0)
        nb += 1
        batch = []

    for n in todo:
        it = items[n]
        it["key"] = hashlib.sha1(n.encode()).hexdigest()[:10]
        qs = queries(n)
        is_p = re.search(r"שותפות|ש\.מ|ש\"מ|\bLP\b", n)
        is_c = re.search(r"אגש\"ח|אגודה|שיתופית", n)
        cands, seen = [], set()
        for src, res_id in srcs.items():
            if src == "partnerships" and not is_p:
                continue
            if src == "cooperatives" and not is_c:
                continue
            for q in qs:
                r = get("datastore_search", {"resource_id": res_id, "q": q, "limit": 15})
                time.sleep(0.25)
                for rec in (r or {}).get("records") or []:
                    o = rec_out(src, rec, q)
                    k = src + rid_of(o)
                    if k not in seen:
                        seen.add(k)
                        cands.append(o)
                if len(cands) >= 45:
                    break
        it["queries"] = qs
        it["candidates"] = cands[:45]
        batch.append(it)
        built += 1
        print(f"REGPACK {it['key']}: {len(cands)} מועמדים | {n[:60]}")
        if len(batch) == 50:
            flush()
    flush()
    print(f"REG-PACKS: נבנו {built}")


def round2(ans_dir, rnd=2):
    """סבב 2 (ו-3, ...): לכל תשובה no_match / uncertain עם suggested_queries - חיפוש נוסף ברשם (כל המקורות) לפי השאילתות של הסוכן.
    פלט: wp/reg/r<rnd>/batch_<NNN>.json - הפריט העדכני (מהסבב הקודם, אם יש) + prev (ההחלטה הקודמת) + new_candidates
    (המועמדים של הסבבים הקודמים + חדשים). בסבב 3 ואילך - רק שאילתות שעוד לא חופשו."""
    out = os.path.join(OUT, f"r{rnd}")
    os.makedirs(out, exist_ok=True)
    idx_p = os.path.join(out, "index.json")
    idx = json.load(open(idx_p, encoding="utf-8")) if os.path.exists(idx_p) else {}
    orig = {}
    for f in sorted(os.listdir(OUT)):
        if f.startswith("batch_"):
            for it in json.load(open(os.path.join(OUT, f), encoding="utf-8"))["items"]:
                orig[it["key"]] = it
    for r in range(2, rnd):         # הפריט העדכני: מהסבב הקודם, עם המועמדים שנוספו בו
        d = os.path.join(OUT, f"r{r}")
        for f in sorted(os.listdir(d)) if os.path.isdir(d) else []:
            if f.startswith("batch_"):
                for it in json.load(open(os.path.join(d, f), encoding="utf-8"))["items"]:
                    orig[it["key"]] = it
    todo = []
    for f in sorted(os.listdir(ans_dir)):
        a = json.load(open(os.path.join(ans_dir, f), encoding="utf-8"))
        if a.get("decision") in ("no_match", "uncertain") and a.get("suggested_queries") and a.get("key") in orig and a["key"] not in idx:
            todo.append(a)
    todo = todo[:int(os.environ.get("N") or 10 ** 9)]
    print(f"REG2: {len(todo)} לבנייה")
    coop = coop_resource()
    srcs = dict(SRC, **({"cooperatives": coop} if coop else {}))
    nb = max([int(re.search(r"\d+", f).group()) for f in os.listdir(out) if f.startswith("batch_")] or [-1]) + 1
    batch = []

    def flush():
        nonlocal nb, batch
        if batch:
            f = f"batch_{nb:03d}.json"
            json.dump({"batch": f, "round": rnd, "items": batch}, open(os.path.join(out, f), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
            for it in batch:
                idx[it["key"]] = f
            json.dump(idx, open(idx_p, "w", encoding="utf-8"), ensure_ascii=False, indent=0)
            nb += 1
            batch = []

    for a in todo:
        it = dict(orig[a["key"]])
        old_new = list(it.get("new_candidates") or [])
        seen = {c.get("source") + rid_of(c) for c in (it.get("candidates") or []) + old_new}
        new = []
        done_q = {str(q).strip() for r in range(2, rnd + 1) for q in (it.get(f"queries{r}") or [])}
        qs = [str(q).strip() for q in a["suggested_queries"] if str(q).strip() and str(q).strip() not in done_q][:6]
        if not qs:
            continue
        for q in qs:
            for src, res_id in srcs.items():
                if src == "cooperatives" and not re.search(r"אגש|אגודה|שיתופית", it["name"] + q):
                    continue
                r = get("datastore_search", {"resource_id": res_id, "q": q, "limit": 15})
                time.sleep(0.25)
                for rec in (r or {}).get("records") or []:
                    o = rec_out(src, rec, q)
                    k = src + rid_of(o)
                    if k not in seen:
                        seen.add(k)
                        new.append(o)
        it["prev"] = {k: a.get(k) for k in ("decision", "id", "registry_name", "differences", "reasons", "next_steps", "likely_reason") if a.get(k)}
        it[f"queries{rnd}"] = qs
        it["new_candidates"] = old_new + new[:50]
        batch.append(it)
        print(f"REG{rnd}PACK {it['key']}: {len(new)} חדשים | {it['name'][:60]}")
        if len(batch) == 50:
            flush()
    flush()


if __name__ == "__main__":
    if os.environ.get("ROUND2"):
        round2(os.environ["ROUND2"], int(os.environ.get("ROUND") or 2))
    else:
        main()
