#!/usr/bin/env python3
"""Preview, install or restore the Codex model policy and security hooks. No inference calls."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from runtime.codex import MANAGED, native_roles, policy, reasoning_effort
from runtime.codex_toml import rewrite_models


def _read(path: Path) -> bytes | None:
    if path.is_symlink():
        raise ValueError(f"请先核对符号链接，未改写 {path}")
    return path.read_bytes() if path.exists() else None


def _config_files(folder: Path, primary: bool):
    """Resolve only local Codex config, profile and role files. Don't scan other projects."""
    import tomllib

    configs = sorted(folder.glob("*.config.toml"))
    if primary or (folder / "config.toml").exists():
        configs.insert(0, folder / "config.toml")
    roles = set((folder / "agents").glob("*.toml"))
    for path in configs:
        config = tomllib.loads((_read(path) or b"").decode("utf-8-sig"))
        for role in config.get("agents", {}).values():
            if isinstance(role, dict) and "config_file" in role:
                child = folder / Path(role["config_file"]).expanduser()
                if (not child.is_file() or child.suffix != ".toml"
                        or not child.resolve().is_relative_to(folder.resolve()) or child in configs):
                    raise ValueError(f"请核对 {path} 中的角色文件路径")
                roles.add(child)
        yield path, False
    for path in sorted(roles):
        yield path, True


def hook_command(python: str, script: str, windows: bool) -> str:
    if windows:
        # Codex starts Windows command hooks with PowerShell. A quoted executable
        # alone evaluates to a string. Invoke it explicitly, with literal paths.
        if any(c in python + script for c in '%!"\r\n\0\u2018\u2019\u201a\u201b'):
            raise ValueError("Windows 钩子路径包含不支持的特殊字符，请检查安装目录")
        def literal(path: str) -> str:
            return "'" + path.replace("'", "''") + "'"
        return f"& {literal(python)} -I -B {literal(script)}"
    return shlex.join([python, "-I", "-B", script])


def _hook_group(event: str, command: str) -> dict:
    # Identify only intact installer groups. User edits invalidate this fingerprint.
    fingerprint = hashlib.sha256(command.encode()).hexdigest()[:12]
    handler = {"type": "command", "command": command,
               "statusMessage": f"White Harness · 安全变更审批 ({fingerprint})"}
    group = {"hooks": [handler]}
    if event == "PreToolUse":
        group["matcher"] = "^(apply_patch|Bash)$"
    return group


def _unique_keys(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("hooks.json 中存在重复字段，请先检查")
    return result


def merge_hooks(original: bytes | None, command: str) -> bytes:
    config = {} if original is None else json.loads(original.decode("utf-8-sig"), object_pairs_hook=_unique_keys)
    if not isinstance(config, dict) or not isinstance(config.setdefault("hooks", {}), dict):
        raise ValueError("请检查 hooks.json 的 hooks 对象")
    changed = False
    for event in ("PreToolUse", "UserPromptSubmit"):
        groups = config["hooks"].setdefault(event, [])
        if not isinstance(groups, list):
            raise ValueError(f"请检查 hooks.json 的 {event} 数组")
        updated = []
        found = False
        for group in groups:
            handlers = group.get("hooks") if isinstance(group, dict) else None
            if not isinstance(handlers, list) or not all(isinstance(h, dict) for h in handlers):
                raise ValueError(f"请检查 hooks.json 的 {event} 钩子组")
            previous = handlers[0].get("command") if len(handlers) == 1 else None
            if isinstance(previous, str) and group == _hook_group(event, previous):
                if not found:
                    updated.append(_hook_group(event, command))
                found = True
            else:
                updated.append(group)
        if not found:
            updated.append(_hook_group(event, command))
        if groups != updated:
            config["hooks"][event] = updated
            changed = True
    if not changed and original is not None:
        return original
    return (json.dumps(config, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode()


def changes(home: Path, projects: list[Path], *, managed_only: bool = False) -> dict[Path, tuple[bytes | None, bytes]]:
    import tomllib

    model, _ = policy()
    managed = native_roles()
    if managed_only and projects:
        raise ValueError("精简安装只更新用户级配置，不接受 --project")
    plan = {}
    for folder in dict.fromkeys([home, *[p.resolve() / ".codex" for p in projects]]):
        if folder != home and (not folder.is_dir() or folder.is_symlink()):
            raise ValueError(f"找不到项目配置目录或目录是链接，未改写 {folder}")
        if (folder / "agents").is_symlink():
            raise ValueError(f"请先核对角色目录链接 {folder / 'agents'}")
        candidates = [(folder / "config.toml", False)] if managed_only else _config_files(folder, folder == home)
        for path, role in candidates:
            original = _read(path)
            updated = rewrite_models(
                original or b"", model, role=role, managed_only=managed_only,
                effort=reasoning_effort() if managed_only else None,
            )
            if managed_only:
                defined = tomllib.loads(updated.decode("utf-8-sig")).get("agents", {})
                if set(defined).intersection(managed):
                    raise ValueError(f"配置里有重名托管角色，请先核对 {path}")
            if role:
                name = tomllib.loads(updated.decode("utf-8-sig")).get("name")
                if name in managed and path != home / "agents" / (name + ".toml"):
                    raise ValueError(f"同名角色会覆盖 White Harness，请先核对 {path}")
            if original != updated:
                plan[path] = (original, updated)
    if managed_only:
        for other in (home / "agents").glob("*.toml"):
            if other.stem not in managed:
                info = tomllib.loads((_read(other) or b"").decode("utf-8-sig"))
                if info.get("name") in managed:
                    raise ValueError(f"同名角色会覆盖 White Harness，请先核对 {other}")
    for name, data in managed.items():
        target = home / "agents" / (name + ".toml")
        old = _read(target)
        if old is not None and not old.startswith(MANAGED.encode()):
            raise ValueError(f"保留已有同名自定义文件，请先核对 {target}")
        if managed_only and old is not None and old != data:
            raise ValueError(f"检测到自定义角色内容，已保留 {target}")
        if old != data:
            plan[target] = (old, data)
        else:
            plan.pop(target, None)
    if managed_only:
        return plan
    hooks = home / "hooks.json"
    original = _read(hooks)
    command = hook_command(str(Path(sys.executable).absolute()), str(ROOT / "scripts/security_hook.py"),
                           sys.platform == "win32")
    updated = merge_hooks(original, command)
    if updated != original:
        plan[hooks] = (original, updated)
    return plan


def _replace(path: Path, data: bytes | None) -> None:
    if data is None:
        path.unlink()
        return
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        temp = Path(stream.name)
        try:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        except BaseException:
            stream.close()
            temp.unlink(missing_ok=True)
            raise
    try:
        if path.exists():
            shutil.copymode(path, temp)
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def _commit(plan: dict) -> None:
    applied = []
    try:
        for path, (before, after) in plan.items():
            if _read(path) != before:
                raise ValueError(f"文件在操作期间发生变化 {path}")
            _replace(path, after)
            applied.append(path)
            if _read(path) != after:
                raise ValueError(f"写入校验失败 {path}")
    except BaseException:
        for path in reversed(applied):
            before, after = plan[path]
            if _read(path) == after:
                _replace(path, before)
        raise


def digest(data: bytes | None) -> str | None:
    return hashlib.sha256(data).hexdigest() if data is not None else None


def install(home: Path, plan: dict) -> Path | None:
    if not plan:
        return None
    backups = home / "white-harness-backups"
    if backups.is_symlink():
        raise ValueError("请先核对备份目录链接")
    backups.mkdir(mode=0o700, parents=True, exist_ok=True)
    backup = Path(tempfile.mkdtemp(dir=backups, prefix="models-"))
    manifest = []
    for index, (path, (old, new)) in enumerate(plan.items()):
        if old is not None:
            _replace(backup / str(index), old)
        manifest.append({"file": str(path.absolute()), "before": digest(old), "after": digest(new)})
    _replace(backup / "manifest.json", json.dumps(manifest, indent=2).encode())
    print(f"备份目录 {backup}")
    _commit(plan)
    return backup


def restore(home: Path, backup: Path) -> None:
    if backup.resolve().parent != (home / "white-harness-backups").resolve():
        raise ValueError("请选择当前 Codex 用户目录下的备份")
    manifest = json.loads((backup / "manifest.json").read_bytes())
    plan = {}
    for index, entry in enumerate(manifest):
        target = Path(entry["file"])
        if target.suffix != ".toml" and target != home / "hooks.json":
            raise ValueError(f"不支持恢复该文件 {target}")
        current, original = _read(target), _read(backup / str(index))
        if digest(original) != entry["before"]:
            raise ValueError(f"备份校验失败 {target}")
        if current == original:
            continue
        if digest(current) != entry["after"]:
            raise ValueError(f"安装后已有新改动，停止恢复 {target}")
        plan[target] = (current, original)
    _commit(plan)


def catalog(model: str, home: Path) -> str:
    exe = shutil.which("codex")
    if not exe:
        return "UNKNOWN"
    try:
        run = subprocess.run([exe, "debug", "models"], env={**os.environ, "CODEX_HOME": str(home)},
                             capture_output=True, timeout=25, check=True)
        entries = json.loads(run.stdout)["models"]
        return "LISTED" if any(item["slug"] == model for item in entries) else "NOT_LISTED"
    except (OSError, subprocess.SubprocessError, KeyError, ValueError, TypeError):
        return "UNKNOWN"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--home", type=Path, default=os.environ.get("CODEX_HOME") or "~/.codex")
    parser.add_argument("--project", type=Path, action="append", default=[], help="project with .codex/")
    parser.add_argument("--catalog", action="store_true", help="check CLI model catalog, without inference")
    parser.add_argument("--managed-only", action="store_true",
                        help="Only configure global defaults and White Harness roles. Leave hooks unchanged.")
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--apply", action="store_true")
    action.add_argument("--restore", type=Path, metavar="BACKUP")
    args = parser.parse_args()
    if sys.version_info < (3, 11):
        parser.error("Python 3.11+ required")
    home = args.home.expanduser().resolve()
    if args.restore:
        restore(home, args.restore.expanduser())
        print("已恢复该次备份的 Codex 配置。")
        return 0
    model, roles = policy()
    plan = changes(home, args.project, managed_only=args.managed_only)
    print(f"托管角色推理强度 {reasoning_effort()}")
    if args.managed_only:
        print("仅更新默认模型、主会话推理强度与托管角色。保留现有钩子、项目及其他角色。")
    print(f"Codex 目标模型 {model} · White Harness {len(roles)} 个角色 · {len(plan)} 个文件待更新")
    for path in plan:
        print(" ", path)
    if args.catalog:
        listed = catalog(model, home)
        print(f"Codex CLI 模型目录 {listed}")
        if listed != "LISTED":
            print("目录未确认该模型。请核对客户端版本、登录账号及模型选择器。")
    if args.apply:
        script = ROOT / "scripts/security_hook.py"
        if script.is_symlink() or not script.is_file():
            raise ValueError("请检查安装包中的 scripts/security_hook.py")
        backup = install(home, plan)
        if backup:
            print(f'恢复配置请运行 "{sys.executable}" "{Path(__file__).resolve()}" --home "{home}" --restore "{backup}"')
        if not args.managed_only:
            print("请在 Codex 中打开 /hooks，按需审阅 White Harness 的 PreToolUse 和 UserPromptSubmit。")
            print("新钩子在信任前不会运行。")
        print("配置已核对。请在新会话核对主线程和子线程的实际模型。")
    elif plan:
        print("仅预览。传入 --apply 执行配置迁移。")
    print("本次没有发起推理请求，运行模型尚未验证。")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, TypeError, AttributeError, KeyError) as error:
        # Never echo raw TOML, which can contain local provider credentials.
        if type(error) is ValueError or isinstance(error, OSError):
            print(f"操作停止。{error}", file=sys.stderr)
        else:
            print(f"请检查配置格式和目录权限。{type(error).__name__}", file=sys.stderr)
        sys.exit(1)
