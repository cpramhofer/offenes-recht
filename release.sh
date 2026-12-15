#!/usr/bin/env bash
# Baut das Release-Paket offenes-recht-<VERSION>.tgz und gibt die SHA-256-Prüfsumme aus.
set -euo pipefail
cd "$(dirname "$0")"
V="$(cat VERSION)"
python3 build.py >/dev/null
python3 -m py_compile server.py
T="$(mktemp -d)"; trap 'rm -rf "$T"' EXIT
mkdir -p "$T/offenes-recht/static" dist
cp server.py seed.json VERSION "$T/offenes-recht/"
cp static/index.html "$T/offenes-recht/static/"
# Vorschau v3: die Installation übernimmt nur index.html, daher reist v3 komprimiert in seed.json mit (wie das Vorschaubild)
if [[ -f static/v3.html ]]; then
  python3 - "$T/offenes-recht/seed.json" static/v3.html <<'PY'
import base64, gzip, json, sys
p, h = sys.argv[1], sys.argv[2]
d = json.load(open(p, encoding="utf-8"))
d["v3_html_gz"] = base64.b64encode(gzip.compress(open(h, "rb").read(), 9, mtime=0)).decode()
json.dump(d, open(p, "w", encoding="utf-8"), ensure_ascii=False)
PY
fi
tar --owner=0 --group=0 --sort=name --mtime='2000-01-01' -C "$T" -cf - offenes-recht | gzip -9 -n > "dist/offenes-recht-$V.tgz"
sha256sum "dist/offenes-recht-$V.tgz"
