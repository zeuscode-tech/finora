#!/usr/bin/env bash
set -euo pipefail
umask 077
: "${FINORA_DISPOSABLE_MIGRATION_TEST:?marked local CI DB required}"
[[ "$FINORA_DISPOSABLE_MIGRATION_TEST" == 1 && "$DJANGO_SETTINGS_MODULE" == config.settings.ci && "$POSTGRES_DB" == finora_test ]]
root="$(pwd)"
old="$(mktemp -d "${RUNNER_TEMP:-/tmp}/finora08-upgrade-XXXXXX")"
old57="$old/057"; old06="$old/06"; old07="$old/07"
git worktree add --detach "$old57" e50ec282c76513e3081a5f4eb22b9e3b18c036f5
git worktree add --detach "$old06" 05b8305dc5e1fa5f0d7125749a404322ac0d9e0f
git worktree add --detach "$old07" c515b33565b6fe6643eee91e8cb3f396d7c4c443
export FINORA_BANK_KEYRING_FILE="$old/banking-keyring"
export FINORA_ASSISTANT_KEYRING_FILE="$old/assistant-keyring"
python tests/migrations/banking_fixture_keys.py
# Generate independent test keys; do not reuse any Stage 07 or report credential bytes.
FINORA_BANK_KEYRING_FILE="$FINORA_ASSISTANT_KEYRING_FILE" python tests/migrations/banking_fixture_keys.py
FINORA_STATEMENT_KEY="$(python -c 'import secrets,base64; print(base64.b64encode(secrets.token_bytes(32)).decode())')"
export FINORA_STATEMENT_KEY
( cd "$old57"; for n in 2 3 4 5 6 7; do python "tests/migrations/stage_05_${n}_upgrade.py"; done )
( cd "$old06"; python tests/migrations/stage_06_upgrade.py )
( cd "$old07"; python tests/migrations/stage_07_upgrade.py --released-seed "$old06" "$old/before07.json"
  python tests/migrations/stage_07_upgrade.py "$old/before07.json" )
python "$root/tests/migrations/stage_08_upgrade.py" seed "$old07" "$old/before08.json"
python "$root/tests/migrations/stage_08_upgrade.py" upgrade "$old07" "$old/before08.json"
