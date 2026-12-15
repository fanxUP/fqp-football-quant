#!/usr/bin/env bash
# Invoke as the checkout owner. Default: plan. Apply needs recorded release evidence.
set -Eeuo pipefail
main() {
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd -P)"
if (( EUID == 0 )); then
    [[ "$(stat -c %U "$SCRIPT_DIR")" == root && "$(stat -c %U "$0")" == root ]] || {
        echo 'Root releases require a root-owned staged runner' >&2
        exit 1
    }
    for runner_path in "$SCRIPT_DIR" "$SCRIPT_DIR/deploy.sh" "$SCRIPT_DIR/configure_nginx.py"; do
        runner_mode="$(stat -c %a "$runner_path")"
        [[ "$(stat -c %U "$runner_path")" == root ]] && (( (8#$runner_mode & 8#022) == 0 )) || {
            echo 'Runner must be root-owned and writable only by root' >&2
            exit 1
        }
    done
    runner_parent="$SCRIPT_DIR"
    while [[ "$runner_parent" != / ]]; do
        runner_parent="$(dirname "$runner_parent")"
        parent_mode="$(stat -c %a "$runner_parent")"
        [[ "$(stat -c %U "$runner_parent")" == root ]] &&
            (( (8#$parent_mode & 8#022) == 0 || (8#$parent_mode & 8#1000) != 0 )) || {
            echo 'Runner ancestors must be protected from replacement' >&2
            exit 1
        }
    done
fi
# A first rollout runs this new runner from a staged GitHub archive while
# the live checkout still has the previous code. Select the checkout explicitly.
PROJECT_ROOT="$(cd "${FQP_PROJECT_ROOT:-$SCRIPT_DIR/../..}" && pwd)"
cd "$PROJECT_ROOT"
CHECKOUT_OWNER="$(stat -c %U "$PROJECT_ROOT")"
as_checkout_owner() {
    if (( EUID == 0 )); then
        [[ "$CHECKOUT_OWNER" != root ]] || { echo 'Checkout must have a non-root owner' >&2; return 1; }
        runuser -u "$CHECKOUT_OWNER" -- "$@"
    else
        "$@"
    fi
}
DEPLOYMENT_INSTANCE="$(date -u +%Y%m%dT%H%M%SZ)-$(cat /proc/sys/kernel/random/uuid)"
write_release_marker() {
    local release_id="$1"
    local marker_dir="$PROJECT_ROOT/.runtime"
    local marker_tmp="$marker_dir/release-id.$$"
    as_checkout_owner mkdir -p "$marker_dir"
    printf '%s\n' "$release_id" | as_checkout_owner tee "$marker_tmp" >/dev/null
    as_checkout_owner chmod 0644 "$marker_tmp"
    as_checkout_owner mv -f "$marker_tmp" "$marker_dir/release-id"
}
RELEASE_SHA="${1:-}"
RELEASE_MODE="${2:---plan}"
RELEASE_EVIDENCE="${3:-}"
RECOVERY_FROM_FAILSAFE=false
MIGRATION_RELEASE_MODE="${RELEASE_MODE#--}"
if [[ "$RELEASE_MODE" == '--apply-no-backup-recovery' ]]; then
    MIGRATION_RELEASE_MODE='apply-no-backup'
fi
[[ "$RELEASE_SHA" =~ ^[0-9a-f]{40}$ ]] || { echo 'Pass the full target commit SHA' >&2; exit 2; }
[[ "$RELEASE_MODE" == '--plan' || "$RELEASE_MODE" == '--apply' || "$RELEASE_MODE" == '--apply-no-backup' || "$RELEASE_MODE" == '--apply-no-backup-recovery' ]] || exit 2
[[ -z "$(as_checkout_owner git status --porcelain)" ]] || { echo 'Checkout must be clean' >&2; exit 1; }
[[ "$(as_checkout_owner git branch --show-current)" == 'main' ]] || { echo 'Checkout must be on main' >&2; exit 1; }
[[ -x .venv/bin/python ]] || { echo 'Missing application virtualenv' >&2; exit 1; }
as_checkout_owner git fetch --no-tags origin main
as_checkout_owner git cat-file -e "$RELEASE_SHA^{commit}"
[[ "$RELEASE_SHA" == "$(as_checkout_owner git rev-parse origin/main)" ]] || { echo 'Target must equal current origin/main' >&2; exit 1; }
ROLLBACK_SHA="$(as_checkout_owner git rev-parse HEAD)"
MIGRATION_APPLY_ATTEMPTED=false
FRONTEND_DEPENDENCIES_CHANGED=false
FRONTEND_PUBLISH_ATTEMPTED=false
WEB_ROOT=/var/www/fqp
SERVICES=(fqp-backend fqp-scheduler fqp-worker)
has_symlink_component() {
    local path="$1" component="/" part
    local -a parts
    IFS=/ read -r -a parts <<< "$path"
    for part in "${parts[@]}"; do
        [[ -z "$part" ]] && continue
        component="${component%/}/$part"
        [[ ! -L "$component" ]] || return 0
    done
    return 1
}
printf 'Current: %s\nTarget: %s\n' "$ROLLBACK_SHA" "$RELEASE_SHA"
# Runtime dependency changes still require a separately prepared release. Only
# supported frontend changes have a matching lockfile rollback path here.
if ! as_checkout_owner git diff --quiet "$ROLLBACK_SHA" "$RELEASE_SHA" -- requirements.txt requirements-dev.txt pyproject.toml .python-version .node-version apps/model-bridge/package.json apps/model-bridge/package-lock.json; then
    echo 'Dependency/runtime changes require a separately prepared release' >&2
    exit 1
fi
if ! as_checkout_owner git diff --quiet "$ROLLBACK_SHA" "$RELEASE_SHA" -- apps/frontend/package.json apps/frontend/package-lock.json; then
    if ! as_checkout_owner .venv/bin/python "$SCRIPT_DIR/release_dependencies.py" "$ROLLBACK_SHA" "$RELEASE_SHA"; then
        echo 'Frontend dependency changes are outside the supported release policies' >&2
        exit 1
    fi
    FRONTEND_DEPENDENCIES_CHANGED=true
fi
if [[ "$RELEASE_MODE" == '--plan' ]]; then
    as_checkout_owner git diff --stat "$ROLLBACK_SHA" "$RELEASE_SHA"
    as_checkout_owner .venv/bin/python "$SCRIPT_DIR/configure_nginx.py" --plan
    if [[ "$FRONTEND_DEPENDENCIES_CHANGED" == true ]]; then
        echo 'Verified frontend dependency change; rollback will reinstall the prior lockfile.'
    fi
    echo 'Plan only. Record quality/rollback/HTTP evidence and a migration rehearsal before apply. Ordinary pending migrations require a recent verified backup; --apply-no-backup accepts only reviewed pinned migration sets 123, 124+125, 126, 127, 128, 129, 130, 131, the exact 132+133 prematch scheduling pair, or migration 139 alone after isolated PostgreSQL rehearsals. Migrations 124+125, 126, 127, 128, 129, 130, and 132+133 require isolated PostgreSQL rollback/runtime-role evidence; 131 additionally requires production source-table, queue-seed, trigger, refresh, permission and down-migration evidence plus a report signed with the production host Ed25519 key. The 132+133 rehearsal must prove schedule/odds consumers, published-reference immutability, rollback data preservation, and matching up/down SQL checksums. Migration 139 requires exact up/down SQL checksums, unchanged business rows, a valid/ready recovery index, raw EXPLAIN JSON tied to the reviewed query SHA and showing the restricted fqp role scanning ai_job_runs with the execution-protocol index condition, a report signed by the production host Ed25519 key in namespace fqp-p105-migration-139, rollback removal and valid reapplication; the concurrent-index rehearsal uses 5-second lock and 900-second statement timeouts configured in the migration runner.'
    exit 0
fi
[[ -f "$RELEASE_EVIDENCE" ]] || { echo 'Missing release evidence JSON' >&2; exit 1; }
as_checkout_owner .venv/bin/python - "$RELEASE_EVIDENCE" "$RELEASE_SHA" <<'PY'
import json, pathlib, sys
from datetime import UTC, datetime
record = json.loads(pathlib.Path(sys.argv[1]).read_text())
if record.get('target_sha') != sys.argv[2] or any(record.get(key) != 'passed' for key in ('quality', 'rollback_review', 'protected_http_smoke')):
    raise SystemExit('Release evidence must match target SHA with quality, rollback review, and protected HTTP smoke passed')
verified = datetime.fromisoformat(record['verified_at'])
if verified.tzinfo is None or not 0 <= (datetime.now(UTC) - verified).total_seconds() <= 86400:
    raise SystemExit('Release verification evidence must be from the last 24 hours')
PY
sudo -n true
sudo -n -u postgres -- test -x "$PROJECT_ROOT/.venv/bin/python" || {
    echo 'PostgreSQL operating-system user cannot execute the application virtualenv' >&2
    exit 1
}
sudo -n -u postgres -- test -r "$PROJECT_ROOT/ops/server/migrate.py" || {
    echo 'PostgreSQL operating-system user cannot read the migration runner' >&2
    exit 1
}
if [[ "$RELEASE_MODE" == '--apply-no-backup-recovery' ]]; then
    RECOVERY_MARKER="$PROJECT_ROOT/.runtime/release-id"
    [[ -f "$RECOVERY_MARKER" && ! -L "$RECOVERY_MARKER" ]] || {
        echo 'Fail-safe recovery requires the regular rollback release marker' >&2
        exit 1
    }
    RECOVERY_MARKER_VALUE="$(<"$RECOVERY_MARKER")"
    [[ "$RECOVERY_MARKER_VALUE" =~ ^${ROLLBACK_SHA}-[0-9]{8}T[0-9]{6}Z-[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}-r$ ]] || {
        echo 'Fail-safe rollback marker does not match the current checkout' >&2
        exit 1
    }
    as_checkout_owner git merge-base --is-ancestor "$ROLLBACK_SHA" "$RELEASE_SHA" || {
        echo 'Fail-safe recovery target must descend from the restored checkout' >&2
        exit 1
    }
    for service in "${SERVICES[@]}" nginx; do
        active_state="$(sudo -n systemctl show --property=ActiveState --value "$service")"
        [[ "$active_state" == inactive ]] || {
            echo "Fail-safe recovery requires every prior service stopped: $service is $active_state" >&2
            exit 1
        }
    done
    RECOVERY_FROM_FAILSAFE=true
else
    for service in "${SERVICES[@]}"; do sudo -n systemctl is-active --quiet "$service"; done
    sudo -n systemctl is-active --quiet nginx
fi
sudo -n nginx -t
as_checkout_owner .venv/bin/python "$SCRIPT_DIR/configure_nginx.py" --plan
if [[ ! -d "$WEB_ROOT" ]] || ! as_checkout_owner test -w "$WEB_ROOT" || has_symlink_component "$WEB_ROOT"; then
    echo "Nginx web root is unavailable or not writable: $WEB_ROOT" >&2
    exit 1
fi
wait_ready() {
    local attempt
    for attempt in {1..20}; do
        if curl -fsS --connect-timeout 2 --max-time 5 http://127.0.0.1:8080/health/ready >/dev/null; then
            return 0
        fi
        sleep 2
    done
    return 1
}
publish_frontend() {
    as_checkout_owner .venv/bin/python "$SCRIPT_DIR/publish_frontend.py" \
        "$PROJECT_ROOT/apps/frontend/dist" "$WEB_ROOT"
}
stop_and_confirm_services() {
    local service active_state
    for service in "$@"; do
        if [[ "$service" == nginx ]]; then
            sudo -n systemctl stop nginx || true
        else
            sudo -n systemctl stop "$service" || true
        fi
    done
    for service in "$@"; do
        active_state="$(sudo -n systemctl show --property=ActiveState --value "$service")" || return 1
        [[ "$active_state" == inactive ]] || return 1
    done
}
rollback_required() {
    local reason="$1"
    if stop_and_confirm_services "${SERVICES[@]}" nginx; then
        echo "ROLLBACK_REQUIRED: $reason; application services and nginx remain stopped after verified inactivity." >&2
    else
        echo "ROLLBACK_REQUIRED: $reason; stop was attempted but all services could not be verified inactive. Manual recovery is required." >&2
    fi
    exit 1
}
rollback() {
    local code=$?
    trap - ERR
    set +e
    echo "Release failed; restoring $ROLLBACK_SHA. Applied additive migrations are retained." >&2
    if ! stop_and_confirm_services "${SERVICES[@]}"; then
        rollback_required 'unable to verify application services stopped before restoring the prior revision'
    fi
    if ! as_checkout_owner git -c core.hooksPath=/dev/null checkout -B main "$ROLLBACK_SHA" \
        || [[ "$(as_checkout_owner git rev-parse HEAD 2>/dev/null)" != "$ROLLBACK_SHA" ]]; then
        rollback_required 'unable to restore the exact prior checkout'
    fi
    if [[ "$FRONTEND_DEPENDENCIES_CHANGED" == true ]] && ! as_checkout_owner npm --prefix apps/frontend ci --ignore-scripts; then
        rollback_required 'unable to restore frontend dependencies from the prior lockfile'
    fi
    if ! as_checkout_owner npm --prefix apps/frontend run build; then
        rollback_required 'prior frontend build failed'
    fi
    if [[ "$FRONTEND_PUBLISH_ATTEMPTED" == true ]] && ! publish_frontend; then
        rollback_required 'unable to restore prior frontend files'
    fi
    if ! write_release_marker "${ROLLBACK_SHA}-${DEPLOYMENT_INSTANCE}-r"; then
        rollback_required 'unable to write rollback release marker'
    fi
    if [[ "$MIGRATION_APPLY_ATTEMPTED" == true ]]; then
        # The prior code may not fence stale P105 inputs. Fail closed after an
        # apply attempt; an operator must validate the old release before restart.
        echo 'P105 migration apply was attempted; prior release needs operator validation.' >&2
        echo 'Do not restart the legacy release until stale recommendations are gated or a compatible release is deployed.' >&2
        rollback_required 'migration apply was attempted; prior release requires operator validation'
    fi
    if [[ "$RECOVERY_FROM_FAILSAFE" == true ]]; then
        echo 'Fail-safe recovery attempt failed; the prior release remains stopped.' >&2
        rollback_required 'recovery attempt failed before the target became healthy'
    fi
    sudo -n systemctl start "${SERVICES[@]}"
    local restored=false attempt
    for attempt in {1..20}; do
        if curl -fsS --connect-timeout 2 --max-time 5 http://127.0.0.1:8080/health >/dev/null; then restored=true; break; fi
        sleep 2
    done
    if [[ "$restored" != true ]]; then rollback_required 'old service health did not recover'; fi
    echo 'Inspect service logs and /health before retrying; no destructive SQL rollback was run.' >&2
    exit "${code:-1}"
}
run_migration() {
    local peer_dsn
    # Read application configuration as the checkout owner. The returned
    # peer DSN contains no application password.
    peer_dsn="$(as_checkout_owner .venv/bin/python -c \
        'from ops.server.migrate import peer_migration_database_url; print(peer_migration_database_url())')"
    sudo -n -u postgres -- env -u PGHOST -u PGHOSTADDR -u PGPORT -u PGDATABASE \
        -u PGSERVICE -u PGSERVICEFILE -u PGPASSWORD -u PGOPTIONS \
        "DATABASE_URL=$peer_dsn" "$PROJECT_ROOT/.venv/bin/python" \
        "$PROJECT_ROOT/ops/server/migrate.py" "$@"
}
trap rollback ERR
sudo -n systemctl stop "${SERVICES[@]}"
as_checkout_owner git -c core.hooksPath=/dev/null checkout -B main "$RELEASE_SHA"
as_checkout_owner npm --prefix apps/frontend ci --ignore-scripts
as_checkout_owner npm --prefix apps/frontend run build
MIGRATION_PLAN_OUTPUT="$(run_migration)"
printf '%s\n' "$MIGRATION_PLAN_OUTPUT"
PENDING_MIGRATIONS="$(printf '%s\n' "$MIGRATION_PLAN_OUTPUT" | as_checkout_owner .venv/bin/python -c '
import ast, json, re, sys

output = sys.stdin.read()
matches = re.findall(r"^Role: [^;]+; pending migrations: (.+)$", output, re.MULTILINE)
if len(matches) != 1:
    raise SystemExit("Could not verify the database migration plan; refusing to continue")
pending = ast.literal_eval(matches[0])
if not isinstance(pending, list) or any(not isinstance(name, str) for name in pending):
    raise SystemExit("Database migration plan has an invalid pending-migration list")
print(json.dumps(pending))
')"
PENDING_MIGRATION_COUNT="$(as_checkout_owner .venv/bin/python -c 'import json,sys; print(len(json.loads(sys.argv[1])))' "$PENDING_MIGRATIONS")"
if (( PENDING_MIGRATION_COUNT > 0 )); then
    as_checkout_owner .venv/bin/python "$SCRIPT_DIR/release_migration_policy.py" \
        "$RELEASE_EVIDENCE" "$MIGRATION_RELEASE_MODE" "$PENDING_MIGRATIONS" "$RELEASE_SHA"
    MIGRATION_APPLY_ATTEMPTED=true
    run_migration --apply
else
    echo 'No pending database migrations; migration dry-run and recent-backup gates are not applicable.'
fi
write_release_marker "${RELEASE_SHA}-${DEPLOYMENT_INSTANCE}-d"
sudo -n systemctl start fqp-backend
wait_ready
# Invoke exact protected-route handlers using the application's environment.
# An HTTP authentication smoke still belongs in recorded release evidence.
as_checkout_owner .venv/bin/python - <<'PY'
import os, shlex
from pathlib import Path
for line in Path('.env.local').read_text().splitlines():
    key, sep, value = line.removeprefix('export ').partition('=')
    if sep and key.strip() in {'DATABASE_URL', 'REDIS_URL'}:
        parts = shlex.split(value, comments=True)
        if len(parts) == 1:
            os.environ[key.strip()] = parts[0]
from apps.backend.src.routers.betting import list_betting_tickets
from scripts.model_performance_cache import get_cached_model_performance_history
page = list_betting_tickets(owner=None, date=None, status=None, limit=1, cursor=None)
if not isinstance(page.get('total'), int):
    raise SystemExit('Ticket ledger smoke failed')
history = get_cached_model_performance_history(window=20, days=365)
if history.get('status') != 'ok':
    raise SystemExit('Model history smoke failed')
print('Ticket/history handler smoke passed')
PY
sudo -n systemctl start fqp-scheduler fqp-worker
for service in "${SERVICES[@]}"; do sudo -n systemctl is-active --quiet "$service"; done
[[ "$(as_checkout_owner git rev-parse HEAD)" == "$(as_checkout_owner git rev-parse origin/main)" ]]
FRONTEND_PUBLISH_ATTEMPTED=true
publish_frontend
# The installer validates and restores the previous files on test/reload failure.
# Install last: the existing proxy/TLS/security rules remain in the selected site.
NGINX_CONFIG_STATUS=0
if [[ "$RECOVERY_FROM_FAILSAFE" == true ]]; then
    sudo -n systemctl start nginx
fi
sudo -n -- /usr/bin/python3 "$SCRIPT_DIR/configure_nginx.py" --apply || NGINX_CONFIG_STATUS=$?
if (( NGINX_CONFIG_STATUS == 3 )); then
    trap - ERR
    rollback_required 'Nginx configuration recovery failed; validate configuration before restarting'
elif (( NGINX_CONFIG_STATUS != 0 )); then
    false # invoke the existing application rollback after verified config restore
fi
sudo -n systemctl is-active --quiet nginx
trap - ERR
printf 'Deployed: %s\n' "$RELEASE_SHA"

}
main "$@"
