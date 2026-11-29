#!/usr/bin/env bash
set -euo pipefail

cd "$(git rev-parse --show-toplevel)"

failed=0

forbidden_files='(^|/)(\.env($|\.)|credentials[^/]*|secrets?[^/]*|private_data/|test_photos/|reference_photos/|cleanup_photos/|user_data/)|\.(pem|key|p12|pfx|sqlite|sqlite3|db|onnx|bin)$'
if git ls-files | grep -Eiq "$forbidden_files"; then
    echo "ERROR: tracked files include a forbidden secret/private/runtime path:"
    git ls-files | grep -Ei "$forbidden_files" || true
    failed=1
fi

secret_patterns='(AKIA[0-9A-Z]{16}|gh[pousr]_[A-Za-z0-9_]{20,}|sk-[A-Za-z0-9_-]{20,}|BEGIN (RSA |EC |OPENSSH )?PRIVATE KEY|api[_-]?key[[:space:]]*[:=][[:space:]]*[^[:space:]]+|access[_-]?token[[:space:]]*[:=][[:space:]]*[^[:space:]]+|client[_-]?secret[[:space:]]*[:=][[:space:]]*[^[:space:]]+|password[[:space:]]*[:=][[:space:]]*[^[:space:]]+)'
if git grep -nIE "$secret_patterns" -- . ':!scripts/check_public_safety.sh'; then
    echo "ERROR: potential credential material found in tracked content."
    failed=1
fi

private_paths='(/home/[^/[:space:]]+|/Users/[^/[:space:]]+|[A-Za-z]:\\Users\\[^\\[:space:]]+)'
if git grep -nIE "$private_paths" -- . ':!scripts/check_public_safety.sh'; then
    echo "ERROR: potential machine-specific private path found."
    failed=1
fi

if git log HEAD --format='%ae%n%ce' | grep -Eivq '(@users\.noreply\.github\.com$|@example\.invalid$)'; then
    echo "ERROR: Current branch history contains a non-no-reply email address."
    git log HEAD --format='%h %an <%ae> | %cn <%ce>'
    failed=1
fi

if [[ "$failed" -ne 0 ]]; then
    exit 1
fi

echo "Public-safety check passed. Review the diff manually before pushing."
