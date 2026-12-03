#!/bin/bash
# An OS account for an entity, made for its LCT (SAGE #834, S2). Linux. The work is entity_account.py, beside
# the gateway; this only finds it, so the operator's line does not depend on where it is run from.
#
#   sudo bash sage/gateway/systemd/setup_entity_user.sh --instance <dir> --alias <name>            # dry run
#   sudo bash sage/gateway/systemd/setup_entity_user.sh --instance <dir> --alias <name> --apply
#   sudo bash sage/gateway/systemd/setup_entity_user.sh --instance <dir> --undo --apply            # disable
#
# Idempotent. Without --apply it prints the plan and changes nothing.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
exec python3 "$here/../entity_account.py" "$@"
