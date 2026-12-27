#!/usr/bin/env bash
# Build a Chrome Web Store upload zip for the Sensei extension.
# Ships runtime files only: no tests, docs, host installers, or personal data.
set -euo pipefail
cd "$(dirname "$0")"

ver=$(/usr/bin/python3 -c 'import json; print(json.load(open("manifest.json"))["version"])')
out="dist/sensei-extension-v${ver}.zip"

files=(
  manifest.json
  service_worker.js
  content_script.js
  side_panel.html
  side_panel.css
  side_panel.js
  options.html
  options.css
  options.js
  blocked.html
  icons
  fonts
  vendor
  PRIVACY.md
)

for f in "${files[@]}"; do
  if [ ! -e "$f" ]; then
    echo "package.sh: missing $f" >&2
    exit 1
  fi
done

# Refuse to ship personal data in any runtime file.
pii_file=$(mktemp)
trap 'rm -f "$pii_file"' EXIT
if grep -RInE 'ebey317@gmail\.com|317-555-0100|Indianapolis IN 46201|Elijah' "${files[@]}" >"$pii_file" 2>/dev/null; then
  echo "package.sh: personal data found in package files:" >&2
  cat "$pii_file" >&2
  exit 1
fi

mkdir -p dist
rm -f "$out"
zip -r "$out" "${files[@]}" -x '*.DS_Store' >/dev/null
echo "Built $out"
/usr/bin/python3 -m zipfile -l "$out"
