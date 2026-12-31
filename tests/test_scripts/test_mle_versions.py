import os
from contextlib import closing, nullcontext
from datetime import datetime
from unittest.mock import patch

import psycopg2
import pytest

from scripts.mle_trainer import run
from scripts.mle_versions import switch_pair
from scripts.training_manifest import CandidateMatch, build_training_dataset


@pytest.mark.skipif(os.getenv("FQP_TEMP_MLE_TEST") != "1", reason="requires local fqp schema")
def test_candidate_switch_and_rollback():
    dataset = build_training_dataset(
        [
            CandidateMatch(
                i,
                i,
                datetime(2025, 1, i),
                1 + i % 2,
                2 - i % 2,
                i % 3,
                (i // 3) % 3,
                "settled" if i < 21 else "scheduled",
                datetime(2025, 2, 1),
            )
            for i in range(1, 22)
        ],
        min_matches=3,
    )
    with closing(psycopg2.connect(dbname="fqp", host="/tmp")) as conn, conn.cursor() as cur:
        cur.execute("SET search_path TO pg_temp")
        cur.execute(
            "CREATE TEMP TABLE model_versions (LIKE public.model_versions INCLUDING INDEXES)"
        )
        cur.execute("ALTER TABLE model_versions ALTER COLUMN id ADD GENERATED ALWAYS AS IDENTITY")
        cur.execute(
            "CREATE TEMP TABLE model_training_manifests (LIKE public.model_training_manifests INCLUDING DEFAULTS INCLUDING CONSTRAINTS INCLUDING INDEXES)"
        )
        cur.execute(
            "INSERT INTO model_versions(model_name,model_type,version,is_active) VALUES ('market_baseline','test','base',true)"
        )

        def train():
            with (
                patch("apps.backend.src.db.get_db", return_value=nullcontext(conn)),
                patch("scripts.mle_trainer._load_training_dataset", return_value=dataset) as load,
            ):
                result = run()
            load.assert_called_once()
            assert result["status"] == "ok", result
            assert result["included_count"] == 20
            assert result["excluded_count"] == 1 and result["exclusion_reasons"]
            return result["model_version"]

        def active():
            cur.execute("SELECT version FROM model_versions WHERE is_active ORDER BY version")
            return [row[0] for row in cur.fetchall()]

        a = train()
        assert active() == ["base"]
        switch_pair(conn, "off", a)
        b = train()
        assert active() == ["base", a, a]
        with pytest.raises(ValueError, match="unexpected"):
            switch_pair(conn, "off", b)
        cur.execute("SAVEPOINT failed_switch")
        cur.execute("ALTER TABLE model_versions ADD CHECK (NOT (version=%s AND is_active))", (b,))
        with pytest.raises(psycopg2.errors.CheckViolation):
            switch_pair(conn, a, b)
        cur.execute("ROLLBACK TO SAVEPOINT failed_switch")
        assert active() == ["base", a, a]
        switch_pair(conn, a, b)
        assert active() == ["base", b, b]
        switch_pair(conn, b, a)
        assert active() == ["base", a, a]
        cur.execute(
            "UPDATE model_versions SET parameters_json='{}' WHERE version=%s AND model_name='dixon_coles'",
            (b,),
        )
        with pytest.raises(ValueError, match="inconsistent"):
            switch_pair(conn, a, b)
        assert active() == ["base", a, a]
        switch_pair(conn, a, "off")
        assert active() == ["base"]
