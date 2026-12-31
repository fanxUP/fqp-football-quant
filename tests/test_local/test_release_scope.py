"""Exercise only the read-only release decision in a disposable Git repository."""

import subprocess
from pathlib import Path


def test_release_scope(tmp_path):
    def git(*args):
        return subprocess.check_output(["git", *args], cwd=tmp_path, text=True).strip()

    git("init", "-q")
    base = git("write-tree")
    script = (Path(__file__).resolve().parents[2] / "ops/server/deploy.sh").read_text()
    decision = script.split("# A documentation/test-only", 1)[1].split("\n", 1)[1]
    decision = decision.split("# Runtime dependency", 1)[0]
    assert "sudo" not in decision and "systemctl" not in decision

    def check(mode, target):
        return subprocess.run(
            [
                "bash",
                "-eu",
                "-c",
                'as_checkout_owner() { "$@"; }\n'
                "RELEASE_MODE=$1 ROLLBACK_SHA=$2 RELEASE_SHA=$3\n" + decision + "\necho runtime",
                "test",
                mode,
                base,
                target,
            ],
            cwd=tmp_path,
            capture_output=True,
            text=True,
            check=False,
        )

    for name in ("docs/page.md", "tests/test_api/test_sample.py", ".github/workflows/ci.yml"):
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()
    git("add", ".")
    docs = git("write-tree")
    plan = check("--plan", docs)
    assert plan.returncode == 0 and "Skip deployment" in plan.stdout
    assert check("--apply", docs).returncode == 2
    assert check("--apply-no-backup-recovery", docs).stdout.strip() == "runtime"
    assert check("--plan", "missing").returncode != 0
    (tmp_path / "migration.sql").touch()
    git("add", ".")
    assert check("--apply", git("write-tree")).stdout.strip() == "runtime"
