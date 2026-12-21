#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
mapfile -d '' -t scripts < <(find . -type f -name '*.sh' -print0)
for script in "${scripts[@]}"; do bash -n "$script"; done
shellcheck -s bash -S warning "${scripts[@]}"
# These two checks have info severity in ShellCheck.
shellcheck -s bash -S info -i SC2086,SC2162 "${scripts[@]}"
for test in security devices device_pairing install singbox_node upgrade; do
    python3 -B "tests/$test.py"
done
bash tests/telegram-control.sh
