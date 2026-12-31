from unittest.mock import Mock

import pytest

from scripts.local import legacy_control as legacy


@pytest.fixture
def old_stack(tmp_path, monkeypatch):
    marker = tmp_path / "legacy.pid"
    marker.write_text("100")
    monkeypatch.setattr(legacy, "MARKER", marker)
    monkeypatch.setattr(legacy, "CONTROL", tmp_path / "socket")
    kill = Mock()
    monkeypatch.setattr(legacy.os, "killpg", kill)
    monkeypatch.setattr(legacy.time, "sleep", lambda _: None)
    rows = ["100 1 100 Python -u -m scripts.local.local_process_supervisor"]
    for pid, command in enumerate(legacy.COMMANDS.values(), 101):
        rows.append(f"{pid} 100 {pid} {command if pid == 101 else 'Python' + command}")

    def output(cmd, **kwargs):
        return f"n{legacy.ROOT}" if cmd[0] == "lsof" else "\n".join(rows)

    monkeypatch.setattr(legacy.subprocess, "check_output", output)
    return rows, kill


@pytest.mark.parametrize("action", ["worker", "scheduler", "unknown"])
def test_refuses_protected_targets(old_stack, action):
    with pytest.raises(SystemExit):
        legacy.legacy_control(action)
    old_stack[1].assert_not_called()


def test_refuses_incomplete_stack(old_stack):
    rows, kill = old_stack
    rows.pop()
    with pytest.raises(SystemExit):
        legacy.legacy_control("frontend")
    kill.assert_not_called()


@pytest.mark.parametrize("action,pid", [("frontend", 101), ("backend", 102)])
def test_restarts_only_selected_group(old_stack, action, pid):
    rows, kill = old_stack
    before = legacy.legacy_control("status")["pids"]
    kill.assert_not_called()

    def replace(group, sig):
        rows[group - 100] = rows[group - 100].replace(str(group), "201")

    kill.side_effect = replace
    assert legacy.legacy_control(action)["pids"] == {**before, action: 201}
    kill.assert_called_once_with(pid, legacy.signal.SIGTERM)
