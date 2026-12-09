# -*- coding: utf-8 -*-
"""
gleif_to_packs.py - נתוני GLEIF (המרשם הבינלאומי של מזהי ישויות, LEI) לכל חבילת עבודה, אוטומטית (בקשת הבעלים 30/11).

לכל חבילה בלי gleif_checked:
  1. ה-LEI של החברה המדווחת: לפי מספר הרשם (entity.registeredAs = ח.פ, בכמה צורות כתיבה), ובחברה דואלית גם לפי השם
     ב-EDGAR (manifest.edgar_checked.name).
  2. החברות שהיא חברת האם הישירה שלהן (direct-children) והעליונה (ultimate-children) - שם, LEI, מדינה, סטטוס, חברת האם.
  -> packs/<id>/gleif/children.json ; manifest.gleif_checked {at, found, lei, name, direct, ultimate, note}.
  found: false = אין LEI לחברה המדווחת (נפוץ בחברות ישראליות קטנות) - הסוכן לא צריך לחפש.
"""
import argparse
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone

API = "https://api.gleif.org/api/v1/"


def get(path, tries=3):
    url = path if path.startswith("http") else API + path
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={"Accept": "application/vnd.api+json", "User-Agent": "revach-holdings-bot"})
            with urllib.request.urlopen(req, timeout=60) as r:
                d = json.loads(r.read())
            time.sleep(1.05)                     # GLEIF: עד 60 בקשות לדקה
            return d
        except urllib.error.HTTPError as e:
            if e.code == 404:
                time.sleep(1.05)
                return {"data": []}
            if i == tries - 1:
                print(f"  GET {url}: {e}")
                return None
            time.sleep(5 * (i + 1))
        except Exception as e:                   # noqa: BLE001
            if i == tries - 1:
                print(f"  GET {url}: {e}")
                return None
            time.sleep(5 * (i + 1))


def _il(rec):
    e = (rec.get("attributes") or {}).get("entity") or {}
    return "IL" in {(e.get("legalAddress") or {}).get("country"), (e.get("headquartersAddress") or {}).get("country"),
                    str(e.get("jurisdiction") or "")[:2]}


def find_lei(hp, en_name):
    hp = str(hp or "").lstrip("0")
    forms = [hp, hp.zfill(9), f"{hp[:2]}-{hp[2:]}" if len(hp) == 9 else None, f"{hp[:2]}-{hp[2:5]}-{hp[5:]}" if len(hp) == 9 else None]
    for f in [x for x in forms if x]:
        d = get("lei-records?filter[entity.registeredAs]=" + urllib.parse.quote(f) + "&page[size]=10")
        recs = (d or {}).get("data") or []
        # רק ישות ישראלית: אותו מספר רשום יכול להיות SIREN צרפתי (BONITASOFT, BY CAMELEON - issues 1724934, 1726234)
        recs = [r for r in recs if _il(r)]
        if recs:
            return recs[0], f"registeredAs {f}"
    if en_name:
        d = get("lei-records?filter[entity.legalName]=" + urllib.parse.quote(en_name) + "&page[size]=5")
        recs = (d or {}).get("data") or []
        if len(recs) == 1 and _il(recs[0]):
            return recs[0], f"legalName {en_name}"
    return None, ""


def children(lei, kind):
    out, url = [], f"lei-records/{lei}/{kind}?page[size]=200"
    while url:
        d = get(url)
        if not d:
            break
        for r in d.get("data") or []:
            e = (r.get("attributes") or {}).get("entity") or {}
            out.append({"lei": r.get("id"), "name": (e.get("legalName") or {}).get("name"),
                        "other_names": [x.get("name") for x in e.get("otherNames") or [] if x.get("name")][:3],
                        "country": (e.get("legalAddress") or {}).get("country"), "status": e.get("status"),
                        "registered_as": e.get("registeredAs")})
        url = ((d.get("links") or {}).get("next")) or None
        if len(out) > 2000:
            break
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--packs", required=True)
    ap.add_argument("--limit", type=int, default=800)
    ap.add_argument("--only", default="")
    a = ap.parse_args()
    only = {x.strip() for x in a.only.split(",") if x.strip()}
    done = found = 0
    for rid in sorted(os.listdir(a.packs)):
        mp = os.path.join(a.packs, rid, "manifest.json")
        if not os.path.exists(mp) or (only and rid not in only):
            continue
        m = json.load(open(mp, encoding="utf-8"))
        ck = m.get("gleif_checked") or {}
        # התאמות ישנות (לפני סינון המדינה, 9/12) - נבדקות שוב פעם אחת
        if ck and not only and not (ck.get("found") and not ck.get("il_checked")):
            continue
        if done >= a.limit:
            break
        done += 1
        en = ((m.get("edgar_checked") or {}).get("name")) or ""
        rec, how = find_lei(m.get("hp"), en)
        chk = {"at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%MZ"), "found": bool(rec), "il_checked": True}
        if not rec:
            gf = os.path.join(a.packs, rid, "gleif", "children.json")
            if os.path.exists(gf):
                os.remove(gf)   # התאמה קודמת שגויה (ישות זרה) - children.json שלה לא רלוונטי
            chk["note"] = "אין LEI לחברה המדווחת ב-GLEIF (לפי ח.פ" + (" ושם ב-EDGAR" if en else "") + ") - אין צורך לחפש"
        else:
            lei = rec["id"]
            nm = (((rec.get("attributes") or {}).get("entity") or {}).get("legalName") or {}).get("name")
            direct, ult = children(lei, "direct-children"), children(lei, "ultimate-children")
            chk.update({"lei": lei, "name": nm, "how": how, "direct": len(direct), "ultimate": len(ult)})
            if direct or ult:
                gd = os.path.join(a.packs, rid, "gleif")
                os.makedirs(gd, exist_ok=True)
                json.dump({"lei": lei, "name": nm, "fetched": chk["at"], "direct_children": direct, "ultimate_children": ult},
                          open(os.path.join(gd, "children.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
                chk["file"] = "gleif/children.json"
            found += 1
            print(f"{rid} {m.get('company')}: LEI {lei} {nm} - {len(direct)} ישירות, {len(ult)} עליונות")
        m["gleif_checked"] = chk
        json.dump(m, open(mp, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(f"GLEIF: {done} חבילות נבדקו, ל-{found} נמצא LEI")


if __name__ == "__main__":
    sys.exit(main())
