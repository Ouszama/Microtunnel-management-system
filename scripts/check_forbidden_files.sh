#!/usr/bin/env bash
# Fails when a tracked file is of a kind that must never be in this repository:
# settings with secrets, key files, database dumps, office documents and data files.
# Invented samples under backend/app/data/sample/ and .env.example are allowed.
set -euo pipefail

pattern='(^|/)\.env($|\.)|\.(pem|key|p12|pfx|crt|cer|jks|keystore|csv|tsv|xls|xlsx|xlsm|mpp|doc|docx|pdf|dwg|dxf|dump|bak|backup|sqlite|sqlite3|db)$|\.sql\.gz$|(^|/)id_(rsa|ed25519)'

bad=$(git ls-files \
  | grep -Ei "$pattern" \
  | grep -Ev '^backend/app/data/sample/|(^|/)\.env\.example$' || true)

if [ -n "$bad" ]; then
  echo "These files are not allowed in this repository:"
  echo "$bad"
  exit 1
fi
echo "No forbidden files."
