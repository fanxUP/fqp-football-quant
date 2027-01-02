import os
from contextlib import closing

import psycopg2
import pytest

from scripts.local.sandbox import environment, require_test_database


def test_no_inherited_runtime(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "dbname=fqp")
    monkeypatch.setenv("FQP_RESTORE_TEST_DATABASE_URL", "unwanted")
    dev, test = environment("dev"), environment("test")
    for key in ("PGHOST", "PGPORT", "PGUSER", "PGDATABASE", "REDIS_URL", "FQP_ADMIN_PASSWORD_FILE"):
        assert dev[key] != test[key]
    assert "FQP_RESTORE_TEST_DATABASE_URL" not in dev
    require_test_database(test["DATABASE_URL"])
    with pytest.raises(RuntimeError):
        require_test_database(dev["DATABASE_URL"])


@pytest.mark.parametrize(
    "dsn",
    [
        "host=localhost dbname=fqp",
        "dbname=fqp_test",
        "host=localhost dbname=fqp_test hostaddr=192.0.2.1",
        "host=127.0.0.1 hostaddr=::1 dbname=fqp_test",
        "host=127.0.0.1 hostaddr=127.0.0.1 dbname=fqp",
        "host=127.0.0.1 hostaddr=127.0.0.1 dbname=fqp_test service=other",
        "host=example.invalid dbname=fqp_test",
    ],
)
def test_reject_unsafe_dsn_without_network(dsn):
    with pytest.raises(RuntimeError):
        require_test_database(dsn)


@pytest.mark.parametrize("host", ["127.0.0.1", "::1"])
def test_pinned_league_database(host):
    require_test_database(f"host={host} hostaddr={host} dbname=fqp_league_test_ci")


def test_ci_database_names():
    require_test_database("host=unavailable.invalid dbname=disabled")
    for db in ("fqp_test", "fqp_prematch_test_ci", "fqp_feature_contract_test"):
        require_test_database(f"host=127.0.0.1 dbname={db}")


def test_sample_in_private_instance():
    if os.getenv("FQP_SANDBOX") != "test" or os.getenv("FQP_UNIT_ONLY"):
        pytest.skip("Local sandbox only")
    with (
        closing(psycopg2.connect(environment("test")["DATABASE_URL"])) as conn,
        conn.cursor() as cur,
    ):
        cur.execute("""SELECT current_database(),inet_server_addr(),
          (SELECT count(*) FROM football_fixtures WHERE id BETWEEN -32 AND -1),
          (SELECT count(*) FROM football_cross_results WHERE source_file='synthetic'),
          (SELECT count(*) FROM official_matches WHERE source_match_id LIKE 'demo-%'),
          (SELECT count(*) FROM official_odds_snapshots WHERE raw_json->>'synthetic'='true'),
          (SELECT count(*) FROM pg_database WHERE datname IN ('fqp','fqp_dev'))""")
        assert cur.fetchone() == ("fqp_test", None, 32, 24, 16, 84, 0)


@pytest.mark.parametrize(
    "args", [["pytest", "test", "-q"], ["unit", "test", "tests"], ["api", "test"]]
)
def test_invalid_scope_before_database_start(monkeypatch, args):
    from scripts.local import sandbox

    monkeypatch.setattr("sys.argv", ["sandbox", *args])
    monkeypatch.setattr(sandbox, "manage", lambda *_: pytest.fail("unexpected startup"))
    with pytest.raises(SystemExit, match="2"):
        sandbox.main()


def test_unit_uses_no_services(monkeypatch):
    from scripts.local import sandbox

    monkeypatch.setattr("sys.argv", ["sandbox", "unit", "test", "tests/test_local/test_sandbox.py"])
    monkeypatch.setattr(sandbox, "manage", lambda *_: pytest.fail("unexpected startup"))
    monkeypatch.setattr(os, "chdir", lambda *_: None)

    def check_exec(path, args, env):
        assert args[2:] == ["pytest", "tests/test_local/test_sandbox.py"]
        assert env["DATABASE_URL"] == "host=unavailable.invalid dbname=disabled"
        assert "FQP_PINNED_HOST" not in env

    monkeypatch.setattr(os, "execve", check_exec)
    sandbox.main()
