"""Small persistent local PostgreSQL instances, independent of the running stack."""

import argparse
import os
import subprocess
import sys
from pathlib import Path

from psycopg2.extensions import make_dsn

ROOT = Path(__file__).resolve().parents[2]


def environment(profile):
    port = {"dev": "55431", "test": "55432"}[profile]
    home = ROOT / ".runtime" / "sandbox" / profile
    if os.getenv("FQP_PINNED_HOST") == "1":
        home = home.resolve(strict=True)
    name = f"fqp_{profile}"
    return dict(
        PATH=os.environ["PATH"],
        HOME=str(home),
        LANG="en_US.UTF-8",
        PGHOST=str(home),
        PGDATABASE=name,
        PGPORT=port,
        PGUSER=name,
        DATABASE_URL=make_dsn(host=str(home), port=port, dbname=name, user=name),
        FQP_DB_POOL_MIN="1",
        FQP_DB_POOL_MAX="4",
        FQP_AUTH_MODE="none" if profile == "dev" else "session",
        FQP_ADMIN_PASSWORD_FILE=str(home / "password.hash"),
        REDIS_URL=f"unix://{home}/redis.sock",
        FQP_SANDBOX=profile,
        FQP_INCREMENTAL="1",
        PGCONNECT_TIMEOUT="2",
    )


def require_test_database(dsn):
    from psycopg2.extensions import parse_dsn

    params = parse_dsn(dsn)
    name = params.get("dbname", "")
    if (
        name == "disabled"
        and params.get("host") == "unavailable.invalid"
        and not ({"hostaddr", "service"} & params.keys())
    ):
        return
    # The league importer pins its numeric loopback address to prevent redirection.
    host = params.get("host")
    pinned = host in {"127.0.0.1", "::1"} and params.get("hostaddr") == host
    if "test" not in name.split("_") or (
        host not in {"localhost", "127.0.0.1", "::1", environment("test")["PGHOST"]}
        or ("hostaddr" in params and not pinned)
        or "service" in params
    ):
        raise RuntimeError("Tests require an explicit local test database")


def manage(profile, action):
    env = environment(profile)
    home = Path(env["HOME"])
    data = home / "pg"
    home.mkdir(mode=0o700, parents=True, exist_ok=True)
    if home.is_symlink() or data.is_symlink() or home.stat().st_mode & 0o077:
        raise SystemExit("Unsafe sandbox directory")

    def run(*args, **kwargs):
        return subprocess.run(args, cwd=ROOT, env=env, check=True, **kwargs)

    ctl = ("pg_ctl", "-D", data)
    if action == "stop":
        if (home / "redis.sock").exists():
            run("redis-cli", "-s", home / "redis.sock", "shutdown", "nosave")
        run(*ctl, "-w", "stop")
        return
    if not data.exists():
        run(
            "initdb",
            "-D",
            data,
            "-U",
            env["PGUSER"],
            "-E",
            "UTF8",
            "--locale=en_US.UTF-8",
            "--auth-local=trust",
            "--auth-host=reject",
            stdout=subprocess.DEVNULL,
        )
    if subprocess.run([*ctl, "status"], env=env, stdout=subprocess.DEVNULL).returncode == 3:
        options = (
            f"-k '{home}' -p {env['PGPORT']} -c listen_addresses='' "
            "-c shared_buffers=16MB -c max_connections=16 -c max_parallel_workers=0"
        )
        run(*ctl, "-l", home / "server.log", "-o", options, "-w", "start")
    psql = ("psql", "-X", "-qAt", "-v", "ON_ERROR_STOP=1")
    db = env["PGDATABASE"]
    found = run(
        *psql,
        "-d",
        "postgres",
        "-c",
        f"SELECT 1 FROM pg_database WHERE datname='{db}'",
        stdout=subprocess.PIPE,
    )
    if not found.stdout.strip():
        run(
            *psql,
            "-d",
            "postgres",
            "-c",
            "CREATE ROLE fqp NOLOGIN; CREATE ROLE fqp_observation_owner NOLOGIN",
        )
        run("createdb", db)
        run(*psql, "-c", "GRANT USAGE,CREATE ON SCHEMA public TO fqp_observation_owner")
    ready = home / "migrations"
    applied = set(ready.read_text().splitlines()) if ready.exists() else set()
    migrations = sorted(
        (ROOT / "sql").glob("[0-9]*_*.sql"), key=lambda p: (int(p.name.split("_")[0]), p.name)
    )
    pending = [path for path in migrations if path.name not in applied]
    if pending:
        run(
            *psql,
            "-c",
            "SET client_min_messages=error",
            *(arg for path in pending for arg in ("-f", path)),
            stdout=subprocess.DEVNULL,
        )
        ready.write_text("".join(path.name + "\n" for path in migrations))
    run(*psql, "-1", "-f", ROOT / "scripts/local/sample.sql")
    if not (home / "redis.sock").exists():
        run(
            "redis-server",
            "--port",
            "0",
            "--unixsocket",
            home / "redis.sock",
            "--dir",
            home,
            "--save",
            "",
            "--appendonly",
            "no",
            "--daemonize",
            "yes",
            "--pidfile",
            home / "redis.pid",
            "--logfile",
            home / "redis.log",
        )
    return env


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("start", "stop", "api", "pytest", "unit"))
    parser.add_argument("profile", choices=("dev", "test"))
    args, rest = parser.parse_known_args()
    if args.action == "api" and args.profile != "dev":
        parser.error("Use api dev")
    if args.action in ("pytest", "unit"):
        target = (ROOT / rest[0].split("::")[0]).resolve() if rest else ROOT
        if (
            args.profile != "test"
            or not target.is_relative_to(ROOT / "tests")
            or target.suffix != ".py"
            or not target.is_file()
        ):
            parser.error("Specify a test file first, e.g. tests/test_local/test_sandbox.py")
    if args.action == "unit":
        env = environment("test")
        env["FQP_UNIT_ONLY"] = "1"
        env["DATABASE_URL"] = "host=unavailable.invalid dbname=disabled"
    else:
        env = manage(args.profile, args.action)
    if args.action in ("api", "pytest", "unit"):
        os.chdir(ROOT)
        command = (
            [
                "uvicorn",
                "apps.backend.src.app:create_app",
                "--factory",
                "--host",
                "127.0.0.1",
                "--port",
                "8081",
                "--reload",
                "--reload-delay",
                "1",
                "--reload-dir",
                "apps/backend/src",
                "--reload-dir",
                "scripts",
                "--reload-dir",
                "packages",
            ]
            if args.action == "api"
            else ["pytest", *rest]
        )
        os.execve(sys.executable, [sys.executable, "-m", *command], env)


if __name__ == "__main__":
    main()
