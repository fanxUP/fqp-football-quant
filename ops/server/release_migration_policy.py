"""Validate release evidence before applying pending production migrations."""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, NoReturn

PREMATCH_PAIR = ["132_prematch_prediction_schedule.sql", "133_traditional_market_reference.sql"]


def _legacy():
    if __package__:
        from . import legacy_migration_evidence
    else:
        import legacy_migration_evidence
    return legacy_migration_evidence


def utc_now() -> datetime:
    return datetime.now(UTC)


def _refuse(message: str) -> NoReturn:
    raise SystemExit(message)


def _validate_backup(
    record: dict[str, Any],
    pending: list[str],
    target_sha: str,
    project_root: Path,
    evidence_directory: Path | None,
) -> None:
    prematch_migrations = set(PREMATCH_PAIR)
    if prematch_migrations.intersection(pending) and pending != PREMATCH_PAIR:
        _refuse(
            "Migrations 132+133 must be the exact ordered pair with the prematch rehearsal evidence"
        )
    if record.get("migration_copy_dry_run") != "passed":
        _refuse("Pending migrations require a passed migration copy rehearsal")
    backup_path = record.get("backup_path")
    if not isinstance(backup_path, str) or not backup_path:
        _refuse("Pending migrations require a verified pre-deployment backup")
    backup = Path(backup_path)
    try:
        age = utc_now().timestamp() - backup.stat().st_mtime
    except OSError as exc:
        raise SystemExit("Pending migrations require an accessible pre-deployment backup") from exc
    if not 0 <= age <= 3600:
        _refuse("Pending migrations require a recent pre-deployment backup")
    with backup.open("rb") as stream:
        checksum = hashlib.file_digest(stream, "sha256").hexdigest()
    if checksum != record.get("backup_sha256"):
        _refuse("Backup checksum mismatch")
    try:
        subprocess.run(
            ["pg_restore", "--list", str(backup)],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except (OSError, subprocess.CalledProcessError) as exc:
        raise SystemExit("Backup archive validation failed") from exc
    if pending == PREMATCH_PAIR:
        _legacy().verify_prematch_backup(
            record, pending, target_sha, project_root, evidence_directory
        )


def validate_release_migrations(
    record: dict[str, Any],
    release_mode: str,
    pending: list[str],
    target_sha: str,
    *,
    project_root: Path,
    evidence_directory: Path | None = None,
) -> None:
    """Fail closed unless pending migrations meet the selected release policy."""
    if not pending:
        return
    if release_mode == "--apply-no-backup":
        _legacy()._validate_no_backup(record, pending, target_sha, project_root, evidence_directory)
    elif release_mode == "--apply":
        _validate_backup(record, pending, target_sha, project_root, evidence_directory)
    else:
        _refuse(f"Unsupported migration release mode: {release_mode}")


def validate_release_file(
    evidence_path: Path,
    release_mode: str,
    pending: list[str],
    target_sha: str,
    *,
    project_root: Path,
) -> None:
    try:
        record = json.loads(evidence_path.read_text())
    except (OSError, json.JSONDecodeError) as exc:
        raise SystemExit("Migration release evidence is unreadable") from exc
    if not isinstance(record, dict):
        _refuse("Migration release evidence must be a JSON object")
    validate_release_migrations(
        record,
        release_mode,
        pending,
        target_sha,
        project_root=project_root,
        evidence_directory=evidence_path.parent,
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("evidence", type=Path)
    parser.add_argument("release_mode", choices=("apply", "apply-no-backup"))
    parser.add_argument("pending_json")
    parser.add_argument("target_sha")
    args = parser.parse_args()
    try:
        pending = json.loads(args.pending_json)
    except json.JSONDecodeError as exc:
        parser.error(f"pending migration list is invalid JSON: {exc}")
    if not isinstance(pending, list) or any(not isinstance(name, str) for name in pending):
        parser.error("pending migration list must be a JSON array of filenames")
    validate_release_file(
        args.evidence,
        f"--{args.release_mode}",
        pending,
        args.target_sha,
        project_root=Path.cwd(),
    )
    print("Migration release policy passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
