#!/bin/bash
# Installs the native-messaging bridge for this extension.
# 2026-12-14: the extension ID used to be hard-coded here and had drifted
# from the real one, so Chrome refused the bridge for every installed copy.
# Derive it from the manifest's "key" instead (Chrome does the same: first
# 32 hex chars of sha256(key), mapped 0-f -> a-p).
set -euo pipefail

here="$(cd "$(dirname "$0")" && pwd)"
ext_id="$(python3 - "$here/manifest.json" <<'PY'
import base64, hashlib, json, sys
key = json.load(open(sys.argv[1]))["key"]
h = hashlib.sha256(base64.b64decode(key)).hexdigest()[:32]
print("".join(chr(ord("a") + int(c, 16)) for c in h))
PY
)"
host_dir="$HOME/.config/google-chrome/NativeMessagingHosts"
host_path="$host_dir/com.master_ai.sensei_extension.json"

mkdir -p "$host_dir"
python3 - "$here/native_messaging/com.master_ai.sensei_extension.json" "$host_path" "$ext_id" <<'PY'
import json, sys
src, dst, ext_id = sys.argv[1:]
d = json.load(open(src))
d["allowed_origins"] = [f"chrome-extension://{ext_id}/"]
json.dump(d, open(dst, "w"), indent=2)
PY
chmod +x "$HOME/scripts/sensei_native_host.py"
echo "installed $host_path for extension $ext_id"
