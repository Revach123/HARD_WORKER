#!/bin/bash
# לפני commit לענף work-packs: כל manifest.json שהשתנה חייב להיות JSON תקין, בלי סימני קונפליקט (<<<<<<<) - 1732234 (30/11)
# שימוש: (בתוך wp) bash ../scripts/company_ownership/check_manifests.sh  -> יציאה 1 אם יש קובץ פגום
bad=0
for f in $(git diff --cached --name-only -- 'packs/*/manifest.json'); do
  [ -f "$f" ] || continue
  if grep -q '^<<<<<<<\|^>>>>>>>\|^=======$' "$f" || ! python3 -c "import json,sys;json.load(open(sys.argv[1]))" "$f" 2>/dev/null; then
    echo "::error::manifest פגום: $f"; bad=1
  fi
done
exit $bad
