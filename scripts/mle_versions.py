"""Explicitly switch the active MLE pair. Use off for the initial empty state."""

import argparse
import json
from typing import Any

from scripts.maher_goal_rate_runtime import load_trained_goal_rates
from scripts.model_artifact_identity import verify_artifact_identity
from scripts.model_training_manifest_storage import load_training_manifest

PAIR = ("maher_poisson", "dixon_coles")


def validate_pair(conn: Any, rows: list[Any]) -> None:
    if sorted(row[1] for row in rows) != sorted(PAIR):
        raise ValueError("missing or incomplete MLE pair")
    by_name = {row[1]: row for row in rows}
    model_id, _, maher = by_name["maher_poisson"]
    dc = by_name["dixon_coles"][2]
    manifest = load_training_manifest(conn, model_id)
    if not manifest:
        raise ValueError("missing training manifest")
    verify_artifact_identity(maher, expected_manifest_sha256=manifest["sha256"])
    count = len(manifest["included"])
    if (
        not dc
        or maher.get("dixon_coles") != dc
        or count < 10
        or dc.get("n_matches") != count
        or maher.get("n_matches") != count
        or not -0.15 <= dc["rho"] <= 0.05
    ):
        raise ValueError("inconsistent MLE parameters or sample counts")
    if not any(
        load_trained_goal_rates({"maher_poisson": maher}, sample) for sample in manifest["included"]
    ):
        raise ValueError("no training fixture meets runtime requirements")


def switch_pair(conn: Any, expected: str, target: str) -> dict[str, str]:
    """Caller owns the transaction. Reject stale requests before any update."""
    if conn.autocommit:
        raise ValueError("switch requires a transaction")
    with conn.cursor() as cur:
        cur.execute("LOCK TABLE model_versions IN SHARE ROW EXCLUSIVE MODE")
        cur.execute(
            "SELECT model_name, version FROM model_versions WHERE model_name IN %s AND is_active",
            (PAIR,),
        )
        current = sorted(cur.fetchall())
        wanted = [] if expected == "off" else sorted((name, expected) for name in PAIR)
        if current != wanted:
            raise ValueError("unexpected active MLE versions")
        if target != "off":
            cur.execute(
                "SELECT id, model_name, parameters_json FROM model_versions WHERE model_name IN %s AND version=%s",
                (PAIR, target),
            )
            validate_pair(conn, cur.fetchall())
        if target != expected:
            cur.execute(
                "UPDATE model_versions SET is_active=false WHERE model_name IN %s AND is_active",
                (PAIR,),
            )
            if target != "off":
                cur.execute(
                    "UPDATE model_versions SET is_active=true WHERE model_name IN %s AND version=%s",
                    (PAIR, target),
                )
                if cur.rowcount != 2:
                    raise RuntimeError("incomplete activation")
    return {"previous": expected, "active": target}


def main() -> None:
    from apps.backend.src.db import get_db

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--expected", required=True)
    parser.add_argument("--target", required=True)
    args = parser.parse_args()
    with get_db() as conn:
        result = switch_pair(conn, args.expected, args.target)
        conn.commit()
    print(json.dumps(result))


if __name__ == "__main__":
    main()
