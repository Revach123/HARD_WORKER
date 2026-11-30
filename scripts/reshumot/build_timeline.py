# -*- coding: utf-8 -*-
"""
build_timeline.py - אירועי רשומות לציר הזמן בדף החברה, לפי ח"פ (מאוחסן ב-Revach data/corp_events/reshumot/<4 ספרות>.json).

אירועים: liq (הוחלט על פירוק מרצון / מונה מפרק), liqf (סיום פירוק - אסיפה סופית), acq (הסכמת הממונה על התחרות למיזוג /
רכישה - עם החברות האחרות בעסקה), priv (הפיכת חברה ציבורית לפרטית).
ח"פ: בהודעות הפירוק - מההודעה עצמה; במיזוגים - לפי השם (מאיה, מטמון הרשם registry_name_cache, חברות הבת בעץ באתר).
"""
import argparse
import json
import os
import re
import sys
import urllib.parse
from collections import defaultdict

sys.path.insert(0, os.path.dirname(__file__))
from attach_to_packs import key      # noqa: E402

RES = "https://api.justice.gov.il/reshumot/resolver?path={}&download=true"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default="data/reshumot")
    ap.add_argument("--maya", required=True)
    ap.add_argument("--cache", required=True)
    ap.add_argument("--site", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    name2hp = {}
    maya = json.load(open(a.maya, encoding="utf-8"))
    for c in (maya if isinstance(maya, list) else maya.get("companies") or []):
        hp = str(c.get("corporateNo") or "").lstrip("0")
        for n in (c.get("longName"), c.get("name")):
            if hp and key(n):
                name2hp.setdefault(key(n), hp)
    for n, v in json.load(open(a.cache, encoding="utf-8")).items():
        if v.get("hp") and v.get("c") in ("exact", None) and key(n):
            name2hp.setdefault(key(n), str(v["hp"]).lstrip("0"))
    for x in json.load(open(a.site, encoding="utf-8")).get("parents", {}).values():
        for c in x.get("children") or []:
            if c.get("hp") and key(c.get("name")):
                name2hp.setdefault(key(c.get("name")), str(c["hp"]).lstrip("0"))
    notices = json.load(open(os.path.join(a.data, "notices.json"), encoding="utf-8")).get("notices") or []
    issue_file = {n["issue"]: n.get("file") for n in notices if n.get("file")}

    def src(issue):
        """הקישור נבנה בדף מ-i ו-d (akn/il/officialGazette/publicNotices/<i>/heb@<d>); רק סדרה אחרת נשמרת במפורש"""
        f = issue_file.get(issue) or ""
        return None if "/publicNotices/" in f or not f else f
    ev = defaultdict(list)
    seen = set()
    for x in json.load(open(os.path.join(a.data, "liquidations.json"), encoding="utf-8")).get("items") or []:
        k = (x["hp"], x["type"], x["date"])
        if k in seen:
            continue
        seen.add(k)
        ev[x["hp"]].append({"d": x["date"], "k": "liqf" if x["type"] == "liquidation_final" else "liq",
                            "n": x["name"], "i": x["issue"], **({"u": src(x["issue"])} if src(x["issue"]) else {})})
    for m in json.load(open(os.path.join(a.data, "mergers.json"), encoding="utf-8")).get("mergers") or []:
        hps = {c: name2hp.get(key(c)) for c in m["companies"]}
        for c, hp in hps.items():
            if hp:
                ev[hp].append({"d": m["date"], "k": "acq", "no": m["no"], "i": m["issue"], **({"u": src(m["issue"])} if src(m["issue"]) else {}),
                               "o": [z for z in m["companies"] if z != c][:8], "dec": m.get("decision")})
    for n in notices:
        if n["type"] == "public_to_private":
            for c in n.get("companies") or []:
                hp = name2hp.get(key(c))
                if hp:
                    ev[hp].append({"d": n["date"], "k": "priv", "t": n["title"][:200], "i": n["issue"], **({"u": src(n["issue"])} if src(n["issue"]) else {})})
    shards = defaultdict(dict)
    for hp, lst in ev.items():
        shards[hp[:4]][hp] = sorted(lst, key=lambda e: e["d"])   # 4 ספרות - כ-70KB לקובץ (נטען לכל דף חברה)
    os.makedirs(a.out, exist_ok=True)
    for f in os.listdir(a.out):
        if f.endswith(".json") and f[:-5] not in shards:
            os.remove(os.path.join(a.out, f))
    for p, d in shards.items():
        json.dump(d, open(os.path.join(a.out, f"{p}.json"), "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))
    print(f"timeline: {len(ev)} חברות, {sum(len(v) for v in ev.values())} אירועים, {len(shards)} קבצים")


if __name__ == "__main__":
    main()
