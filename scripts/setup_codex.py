#!/usr/bin/env python3
"""Install the downloaded White Harness package, then configure Codex."""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
NAME = "white-harness-engineering"
REPO = f"hakuha114-collab/{NAME}"
ORIGINS = {f"{prefix}{REPO}{suffix}" for suffix in ("", ".git") for prefix in (
    "https://github.com/", "git@github.com:", "ssh://git@github.com/")}


def package_files():
    """Explicit release manifest. Never copy a developer's whole working tree."""
    groups = {
        "": "SKILL.md skill.json README.md USAGE.md CHANGELOG.md SPEC.md ARCHITECTURE.md "
            "setup-macos.command setup-windows.cmd",
        "config": "agents.yaml gates.yaml harness.yaml review-engines.yaml router.yaml",
        "docs": "migration-v2.md open-code-review-integration.md runtime.md",
        "mcp": "ci-cd-integration.md code-review-graph.md codegraph.md git-integration.md "
               "lanhu-mcp.md monitoring.md project-board.md",
        "rules": "coding-standards.md karpathy-guidelines.md policies.yaml prohibited-actions.md "
                 "review-checklist.md security-rules.md",
        "runtime": "__init__.py advance.py codex.py codex_toml.py gates.py graph.py io.py "
                   "policy.py review_engine.py router.py state.py status.py trace.py",
        "runtime/graphs": "feature.yaml high-risk.yaml normal.yaml security-review.yaml trivial.yaml",
        "runtime/schema": "review_evidence.schema.json task_state.schema.json",
        "scripts": "configure_codex.py harness_runtime.py self-check.py setup_codex.py",
        "tests": "test_advance.py test_codex.py test_codex_toml.py test_review_engine.py "
                 "test_runtime.py test_security_scope.py test_setup_codex.py test_transitions.py",
        "tests/fixtures": "DESIGN_PASS.md RISK_PASS.md SPEC_PASS.md coverage_pass.json "
                          "review_engine_disabled.json review_pass.md",
        "workflows": "bug-fix-pipeline.md code-review-pipeline.md executable-graph.md "
                     "full-dev-pipeline.md git-impact-topology.md hotfix-pipeline.md",
        "assets/dev-map": "README.md",
        "assets/knowledge-base": "README.md principles/karpathy-guidelines.md",
        "assets/lesson-learned": "README.md 2026-11-30-生产取图与安全审查范围.md",
        "assets/project-wiki": "README.md overview.md modules/README.md modules/example.md "
                               "semantic-map/api-map.yaml semantic-map/business-to-code.yaml",
        "assets/templates": "README.md report-template.html spec-template.md",
        "assets/templates/feature-memory": "TECH_SPEC.md subtasks.json task-state.json",
        "assets/templates/reports": "acceptance-report.html coverage-report.html deploy-report.html "
                                    "fix-report.html refactor-report.html repomix-report.html "
                                    "review-report.html risk-report.html setup-report.html test-results.html",
    }
    for folder, names in groups.items():
        for name in names.split():
            yield Path(folder) / name
    for role in ("code-developer code-reviewer pm-dispatcher project-recorder requirement-analyzer "
                 "risk-controller solution-designer test-validator").split():
        yield Path("agents") / role / "AGENT.md"
    for skill in ("code-review create-spec deploy fix-bug karpathy-guidelines project-setup "
                  "refactor repomix write-test").split():
        yield Path("skills") / skill / "SKILL.md"
    for tool in ("check-code-style check-design check-knowledge-stale check-review-pass check-risk "
                 "check-security check-spec check-test-coverage run-code-review").split():
        yield Path("scripts") / tool / "README.md"
        yield Path("scripts") / tool / (tool.replace("-", "_") + ".py")


def check_path(path):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return
    if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise ValueError(f"安装路径包含链接，请手动检查：{path}")


def target(home, codex):
    if not codex.is_absolute() or ".." in codex.parts:
        raise ValueError("CODEX_HOME 必须为绝对路径")
    candidates = [home / ".agents" / "skills" / NAME, codex / "skills" / NAME]
    existing = []
    active = []
    for path in dict.fromkeys(candidates):
        for parent in (path.parent.parent, path.parent, path):
            check_path(parent)
        if path.exists():
            existing.append(path)
            if any(path.iterdir()):
                active.append(path)
    if len(active) > 1:
        raise ValueError(f"发现两个安装副本，请先确认保留哪一个：{active[0]} 和 {active[1]}")
    return (active or existing or candidates)[0]


def git(root, *args):
    env = os.environ.copy()
    for name in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR"):
        env.pop(name, None)
    return subprocess.check_output(["git", *args], cwd=root, text=True, env=env).strip()


def update(root):
    check_path(root / ".git")
    if not (root / ".git").is_dir():
        raise ValueError(f"请备份并移开旧版或自定义目录后重试：{root}")
    if (git(root, "rev-parse", "--show-prefix")
            or git(root, "remote", "get-url", "--all", "origin") not in ORIGINS
            or git(root, "branch", "--show-current") != "main"
            or git(root, "status", "--porcelain", "--untracked-files=all")):
        raise ValueError(f"仅能更新官方仓库的干净 main 分支，请手动检查：{root}")
    git(root, "fetch", "--no-tags", "origin", "refs/heads/main")
    git(root, "merge-base", "--is-ancestor", "HEAD", "FETCH_HEAD")
    git(root, "merge", "--ff-only", "--no-overwrite-ignore", "FETCH_HEAD")


def validate(root, files, *, allow_missing=False):
    checked = set()
    for relative in files:
        for part in (*reversed(relative.parents), relative):
            if part not in checked:
                check_path(root / part)
                checked.add(part)
        if not allow_missing and not (root / relative).is_file():
            raise ValueError(f"安装包不完整，请重新下载并解压 main：{root / relative}")


def install(source, home, codex):
    destination = target(home, codex)
    files = list(package_files())
    validate(source, files)
    if destination.exists() and any(destination.iterdir()):
        if source.samefile(destination):
            return destination
        validate(destination, files, allow_missing=True)
        for relative in files:
            path = destination / relative
            if not path.is_file() or path.read_bytes() != (source / relative).read_bytes():
                update(destination)
                validate(destination, files)
                break
        return destination

    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=destination.parent) as temp:
        staged = Path(temp) / NAME
        for relative in files:
            (staged / relative).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source / relative, staged / relative)
        if destination.exists():
            destination.rmdir()  # Only succeeds if the directory is still empty.
        staged.rename(destination)
    return destination


def main():
    if sys.version_info < (3, 11):
        print("Python 3.11 or newer is required.", file=sys.stderr)
        return 1
    try:
        home = Path.home()
        codex = Path(os.environ.get("CODEX_HOME") or home / ".codex").expanduser()
        installed = install(ROOT, home, codex)
        print(f"White Harness: {installed}", flush=True)
        return subprocess.call([sys.executable, "-B", str(installed / "scripts/configure_codex.py"),
                                "--apply", "--catalog"])
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        print(f"安装未完成，请检查安装目录和 Git 状态：{exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
