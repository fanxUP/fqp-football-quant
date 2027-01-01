"""Local Homebrew backup and restore rehearsal on a private Unix socket."""

import argparse
import fcntl
import json
import os
import plistlib
import shutil
import subprocess
import tempfile
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

from scripts.business_time import business_now
from scripts.jobs import verify_backup
from scripts.local.worker_heartbeat import is_worker_alive
from scripts.ops_storage import get_latest_backup_log, is_archive_healthy, is_latest_backup_healthy

LABEL = "local.fqp.backup-restore"


def launch_agent(root: Path):
    return {
        "Label": LABEL,
        "WorkingDirectory": str(root),
        "ProgramArguments": [
            str(root / ".venv/bin/python"),
            "-m",
            "scripts.local.backup_restore",
            "--scheduled",
            "--daily",
        ],
        "EnvironmentVariables": {"PATH": "/opt/homebrew/bin:/usr/bin:/bin"},
        "StartCalendarInterval": [{"Hour": hour, "Minute": 22} for hour in (5, 6)],
        "StandardErrorPath": str(root / ".runtime/backup-restore.err.log"),
    }


def scheduled_due(conn, *, daily=False, drill=False):
    # launchd may deliver a missed event much later on wake.
    if business_now().hour not in (5, 6) or not is_worker_alive(2):
        return False
    last = get_latest_backup_log(conn)
    healthy = is_archive_healthy if daily else is_latest_backup_healthy
    if not drill and last and healthy(last, max_age_hours=18):
        archive = Path(last["backup_path"])
        if archive.is_file() and archive.with_suffix(".dump.sha256").is_file():
            return False
    now = business_now().replace(tzinfo=None)
    with conn.cursor() as cur:
        cur.execute(
            """SELECT EXISTS (SELECT 1 FROM ai_job_runs
            WHERE job_code = 'official_odds_snapshot' AND (
                status = 'running' OR (started_at >= (now() AT TIME ZONE 'UTC') - interval '5 minutes'
                AND (status <> 'completed' OR duration_ms >= 2000))))
            OR EXISTS (SELECT 1 FROM official_matches
            WHERE kickoff_time BETWEEN %s - interval '15 minutes' AND %s + interval '15 minutes')""",
            (now, now),
        )
        return not cur.fetchone()[0]


@contextmanager
def scratch_database():
    root = Path(tempfile.mkdtemp(prefix="fqp-check-", dir="/tmp"))
    data = str(root / "pg")
    # Never inherit a service, host or port pointing to the live database.
    env = {k: v for k, v in os.environ.items() if not k.startswith("PG")}

    def pg(*args):
        subprocess.run(args, env=env, check=True, stdout=subprocess.DEVNULL)

    try:
        pg(
            "initdb",
            "-D",
            data,
            "-E",
            "UTF8",
            "--locale=en_US.UTF-8",
            "--auth-local=trust",
            "--auth-host=reject",
            "--no-sync",
        )
        options = (
            f"-k {root} -c listen_addresses='' -c shared_buffers=16MB "
            "-c max_connections=10 -c maintenance_work_mem=16MB "
            "-c max_parallel_workers=0 -c autovacuum=off"
        )
        pg("pg_ctl", "-D", data, "-l", str(root / "server.log"), "-o", options, "-w", "start")
        try:
            pg("createdb", "-h", str(root), "-p", "5432", "fqp_restore_check")
            yield f"host={root} port=5432 dbname=fqp_restore_check"
        finally:
            pg("pg_ctl", "-D", data, "-m", "fast", "-w", "stop")
    finally:
        if not (root / "pg/postmaster.pid").exists():
            shutil.rmtree(root)


def daily_backup():
    # Ignore even an inherited restore target. No scratch cluster for daily backups.
    os.environ.pop("FQP_RESTORE_TEST_DATABASE_URL", None)
    result = verify_backup.run()
    return result["success"] and result["integrity_check"] and result["restore_test"] is None


def rehearsal(dest, last):
    if not is_archive_healthy(last):
        raise SystemExit("Recent verified archive required")
    archive = Path(last["backup_path"])
    if archive.resolve().parent != dest.resolve() or archive.is_symlink():
        raise SystemExit("Expected a local archive")
    check = verify_backup._verify_backup_integrity(str(archive))
    passed = False
    try:
        if check["integrity_ok"]:
            with scratch_database() as target:
                os.environ["FQP_RESTORE_TEST_DATABASE_URL"] = target
                passed = verify_backup._test_restore(str(archive)) is True
        return passed
    finally:
        os.environ.pop("FQP_RESTORE_TEST_DATABASE_URL", None)
        receipt = dict(
            archive=archive.name,
            sha256=check.get("sha256"),
            finished_at=datetime.now(UTC).isoformat(),
            passed=passed,
        )
        temp = dest / "last-drill.tmp"
        temp.write_text(json.dumps(receipt))
        temp.replace(dest / "last-drill.json")


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group()
    parser.add_argument("--scheduled", action="store_true")
    mode.add_argument("--daily", action="store_true")
    mode.add_argument("--drill", action="store_true")
    mode.add_argument("--write-plist", type=Path)
    args = parser.parse_args()
    if args.write_plist:
        with args.write_plist.open("xb") as stream:
            plistlib.dump(launch_agent(Path(__file__).resolve().parents[2]), stream)
        return
    if os.getenv("FQP_SANDBOX"):
        parser.error("Backups are disabled in the sandbox")
    if args.scheduled and args.drill:
        parser.error("Drills are manual only")
    if not args.scheduled and not args.daily and not args.drill:
        parser.error("Choose --daily or --drill")
    if args.scheduled and business_now().hour not in (5, 6):
        return
    os.nice(15)
    dest = Path.home() / "Library/Application Support/FQP/backups"
    dest.mkdir(parents=True, exist_ok=True, mode=0o700)
    if shutil.disk_usage(dest).free < 10 * 1024**3:
        raise SystemExit("Insufficient space for backup rehearsal")
    for key in tuple(os.environ):
        if key.startswith("PG"):
            del os.environ[key]
    os.environ.update(
        DATABASE_URL="host=/tmp port=5432 dbname=fqp options=-clock_timeout=1500",
        FQP_DB_POOL_MIN="1",
        BACKUP_DIR=str(dest),
    )
    with (dest / ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with verify_backup.get_db() as conn:
            if not scheduled_due(conn, daily=args.daily, drill=args.drill):
                if args.scheduled:
                    return
                raise SystemExit("Outside safe window, busy collector or recent archive")
            last = get_latest_backup_log(conn) if args.drill else None
        if args.daily or args.drill:
            if not (daily_backup() if args.daily else rehearsal(dest, last)):
                raise SystemExit("Archive verification or drill failed")
            return
        # Already installed legacy LaunchAgent: preserve until explicit cutover.
        with scratch_database() as target:
            os.environ["FQP_RESTORE_TEST_DATABASE_URL"] = target
            result = verify_backup.run()
    if not result["success"] or result["restore_test"] is not True:
        raise SystemExit("Backup or restore verification failed")


if __name__ == "__main__":
    main()
