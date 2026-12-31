from pathlib import Path

import pytest

from scripts.check_handoff import ENTRIES, PLAN, check


def test_missing_plan_blocks_resume(tmp_path):
    assert check(tmp_path, resume=True)


@pytest.fixture
def project(tmp_path: Path):
    for name in ENTRIES:
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"[交接]({tmp_path / PLAN}#当前交接)")
    (tmp_path / PLAN).write_text(
        "## 当前交接\n- **主线** 联赛\n- **状态** 已收尾\n- **最近验收** 已复核\n"
        "- **下一步** 待确认\n- **边界** 不扩展\n"
    )
    return tmp_path


def test_resume_requires_active_scope(project):
    assert check(project) == []
    assert check(project, resume=True)
    plan = project / PLAN
    plan.write_text(plan.read_text().replace("已收尾", "进行中"))
    assert check(project)
    plan.write_text(plan.read_text().replace("待确认", "核对样本覆盖"))
    assert check(project, resume=True) == []


@pytest.mark.parametrize(
    ("path", "extra"),
    [
        ("README.md", "\n当前优先开发其他功能"),
        ("README.md", "。** 目前优先解决球队身份与特征失败。"),
        ("PROJECT_MANIFEST.md", "\n## 当前交接"),
        ("docs/other.md", "## 当前交接"),
        ("docs/topic.md", "- **下一步** 执行旧计划"),
        ("docs/topic.md", "[旧路径](removed%20page.md)"),
        ("docs/topic.md", "[错误章节](README.md#已改名)"),
        ("docs/topic.md", "[错误页内链接](#不存在)"),
        ("docs/topic.md", "[错误交接](README.md#当前交接)"),
        ("docs/topic.md", "`docs/removed.md`"),
        ("docs/archive/report.md", "[旧规范](../removed.md)"),
        ("docs/topic.md", "## 当前任务\n另做一项"),
        ("AGENTS.md", "\n[交接](wrong.md#当前交接)"),
        ("docs/README.md", "\n[缺失](lost.md)"),
        (PLAN, "\n- **下一步** 另一个任务"),
        ("plans/other.md", "平行计划"),
    ],
)
def test_reject_conflicts(project, path, extra):
    target = project / path
    target.parent.mkdir(exist_ok=True)
    with target.open("a") as stream:
        stream.write(extra)
    assert check(project)


@pytest.mark.parametrize(
    "old", [".vibe/PLAN.md", ".superpowers/sdd/plan.md", "docs/archive/old.md"]
)
def test_no_direct_workflow_links_from_active_docs(project, old):
    target = project / old
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("# Old")
    (project / "docs/topic.md").write_text(f"[旧任务](../{old})")
    assert check(project)


def test_local_navigation_and_examples(project):
    (project / "docs/test page.md").write_text("## B 运行记录\n[返回](#b-运行记录)")
    (project / "docs/topic.md").write_text(
        "[查看](test%20page.md#b-运行记录) [外站](https://example.org/a#b)\n"
        "[档案索引](archive/README.md)\n"
        "```md\n## 当前交接\n[示例](missing.md)\n```\n"
    )
    (project / "docs/archive/old.md").write_text("- **下一步** 旧任务\n[原文](../topic.md)")
    assert check(project) == []


def test_resume_is_independent_of_navigation(project):
    plan = project / PLAN
    plan.write_text(plan.read_text().replace("已收尾", "进行中").replace("待确认", "核对样本"))
    (project / "docs/topic.md").write_text("[失效](missing.md)")
    assert check(project)
    assert check(project, resume=True) == []
    plan.write_text(plan.read_text().replace("进行中", "暂停").replace("核对样本", "待确认"))
    assert check(project, resume=True)
