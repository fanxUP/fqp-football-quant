"""Validate project navigation without touching the database or services."""

import argparse
import re
import sys
from pathlib import Path
from urllib.parse import unquote

ROOT = Path(__file__).resolve().parents[1]
PLAN = "docs/02_分阶段实施总计划.md"
ENTRIES = (
    "AGENTS.md",
    "README.md",
    "PROJECT_MANIFEST.md",
    "docs/README.md",
    "docs/31_Codex开发工作流与提示词模板.md",
    "ops/codex/CODEX_SETUP.md",
    "templates/codex/general_task_prompt.md",
    "docs/archive/README.md",
)


def _markdown(path: Path) -> str:
    # Examples must not create live links or a second handoff.
    text = path.read_text(encoding="utf-8")
    return re.sub(r"(?ms)^ {0,3}(`{3,}|~{3,})[^\n]*\n.*?^ {0,3}\1[ \t]*$", "", text)


def _headings(path: Path) -> set[str]:
    titles = re.findall(r"(?m)^#{1,6}[ \t]+(.+)$", _markdown(path))
    return {re.sub(r"[^\w -]", "", title.strip().lower()).replace(" ", "-") for title in titles}


def _historical(name: str) -> bool:
    return name.startswith(("docs/archive/", "docs/local-data-", "docs/data-sources/"))


def _check_links(root: Path, name: str, text: str, errors: list[str]) -> None:
    path = root / name
    handoff = False
    if not _historical(name):
        for literal in re.findall(r"`(docs/[^\n`]+\.md)`", text):
            if not (root / literal).is_file():
                errors.append(f"{name} 文档路径失效 {literal}")
    for url in re.findall(r"\]\(([^)]+)\)", re.sub(r"`[^`\n]*`", "", text)):
        if re.match(r"^(?:[a-zA-Z][\w+.-]*:|//)", url):
            continue
        link, _, anchor = unquote(url.strip("<>")).partition("#")
        target = (path.parent / link).resolve() if link else path
        if not target.is_relative_to(root) or not target.exists():
            errors.append(f"{name} 链接失效 {url}")
            continue
        relative = target.relative_to(root).as_posix()
        if not _historical(name) and (
            relative.startswith((".vibe/", ".superpowers/"))
            or (relative.startswith("docs/archive/") and relative != "docs/archive/README.md")
        ):
            errors.append(f"{name} 直接指向历史工作流或旧验收 {relative}")
        if anchor == "当前交接":
            if relative != PLAN:
                errors.append(f"{name} 交接指向错误")
            else:
                handoff = True
        elif anchor and target.suffix == ".md" and anchor not in _headings(target):
            errors.append(f"{name} 章节失效 {url}")
    if name in ENTRIES and not handoff:
        errors.append(f"{name} 缺少统一交接链接")


def check(root: Path, resume: bool = False) -> list[str]:
    root = root.resolve()
    errors: list[str] = []
    names = {PLAN}
    if not resume:
        names.update(ENTRIES)
        names.update(path.relative_to(root).as_posix() for path in (root / "docs").rglob("*.md"))
    for name in sorted(names):
        path = root / name
        if not path.is_file():
            errors.append(f"{name} 缺失")
            continue
        text = _markdown(path)
        if not resume:
            _check_links(root, name, text, errors)
        count = len(re.findall(r"(?m)^#{1,6}[ \t]+当前交接[ \t]*$", text))
        if count != int(name == PLAN):
            errors.append(f"{name} 交接标题重复或缺失")
        if name != PLAN:
            if (name in ENTRIES or not _historical(name)) and re.search(
                r"(?m)^(?:- |#{1,6} +)?(?:\*\*)?(?:下一步|主线|当前任务)|(?:目前|当前)优先(?:解决|开发|处理)",
                text,
            ):
                errors.append(f"{name} 不应单独安排任务")
            continue
        section = text.partition("## 当前交接\n")[2].split("\n## ", 1)[0]
        fields = {}
        for key in ("主线", "状态", "最近验收", "下一步", "边界"):
            values = re.findall(rf"(?m)^- \*\*{key}\*\*[ \t　]*(\S.*)$", section)
            if len(values) != 1:
                errors.append(f"当前交接需要唯一的{key}")
            else:
                fields[key] = values[0]
        status = fields.get("状态")
        pending = fields.get("下一步", "").startswith("待确认")
        if status not in ("进行中", "已收尾", "暂停") or pending != (status != "进行中"):
            errors.append("交接状态与下一步不一致")
        if resume and status != "进行中":
            errors.append("没有已约定的进行中任务，请核对用户指令，勿自动续做")
    if not resume and (root / "plans").is_dir() and any((root / "plans").rglob("*.md")):
        errors.append("根目录 plans 存在平行计划，请归入统一计划或归档")
    return errors


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--resume", action="store_true", help="检查是否允许按原交接续做")
    resume = parser.parse_args().resume
    issues = check(ROOT, resume)
    if issues:
        sys.exit("\n".join(issues))
    print("交接状态允许续做" if resume else "交接结构、文档链接与章节检查通过")
