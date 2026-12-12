#!/usr/bin/env python3
"""Preview, install or restore the native Codex model policy. No inference calls."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from runtime.codex import MANAGED, native_roles, policy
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


def changes(home: Path, projects: list[Path]) -> dict[Path, tuple[bytes | None, bytes]]:
    import tomllib

    model, _ = policy()
    managed = native_roles()
    plan = {}
    for folder in dict.fromkeys([home, *[p.resolve() / ".codex" for p in projects]]):
        if folder != home and (not folder.is_dir() or folder.is_symlink()):
            raise ValueError(f"找不到项目配置目录或目录是链接，未改写 {folder}")
        if (folder / "agents").is_symlink():
            raise ValueError(f"请先核对角色目录链接 {folder / 'agents'}")
        for path, role in _config_files(folder, folder == home):
            original = _read(path)
            updated = rewrite_models(original or b"", model, role=role)
            if role:
                name = tomllib.loads(updated.decode("utf-8-sig")).get("name")
                if name in managed and path != home / "agents" / (name + ".toml"):
                    raise ValueError(f"同名角色会覆盖 White Harness，请先核对 {path}")
            if original != updated:
                plan[path] = (original, updated)
    for name, data in managed.items():
        target = home / "agents" / (name + ".toml")
        old = _read(target)
        if old is not None and not old.startswith(MANAGED.encode()):
            raise ValueError(f"保留已有同名自定义文件，请先核对 {target}")
        if old != data:
            plan[target] = (old, data)
        else:
            plan.pop(target, None)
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
        current, original = _read(target), _read(backup / str(index))
        if digest(original) != entry["before"] or target.suffix != ".toml":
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
    plan = changes(home, args.project)
    print(f"Codex 目标模型 {model} · White Harness {len(roles)} 个角色 · {len(plan)} 个文件待更新")
    for path in plan:
        print(" ", path)
    if args.catalog:
        listed = catalog(model, home)
        print(f"Codex CLI 模型目录 {listed}")
        if listed != "LISTED":
            print("目录未确认该模型。请核对客户端版本、登录账号及模型选择器。")
    if args.apply:
        backup = install(home, plan)
        if backup:
            print(f'恢复配置请运行 "{sys.executable}" "{Path(__file__).resolve()}" --home "{home}" --restore "{backup}"')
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
