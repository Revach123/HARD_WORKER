# קוד האתר של רשומות: איך נטען מסמך (resolver / viewer) - הקשר סביב הקריאות
import re, urllib.request
B = "https://reshumot.justice.gov.il/"
def get(u):
    return urllib.request.urlopen(urllib.request.Request(u, headers={"User-Agent": "Mozilla/5.0"}), timeout=60).read().decode("utf-8", "replace")
html = get(B)
main = re.search(r'src="(main\.[^"]+\.js)"', html).group(1)
js = get(B + main)
rt = get(B + re.search(r'src="(runtime\.[^"]+\.js)"', html).group(1))
chunks = set(re.findall(r'(\d+):"([0-9a-f]{16})"', rt))
print("chunks", len(chunks))
texts = {"main": js}
for cid, h in list(chunks)[:60]:
    try:
        texts[cid] = get(f"{B}{cid}.{h}.js")
    except Exception:
        pass
for name, t in texts.items():
    for m in re.finditer(r"resolver|buildResolverUrl|\.pdf|getDocument|blob\(|responseType", t):
        s = t[max(0, m.start() - 250): m.end() + 350].replace("\n", " ")
        if "resolver" in s or "responseType" in s:
            print(f"--- {name}: {s}")
