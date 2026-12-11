#!/usr/bin/env python3
"""Synchronize portable TSP user assets through a separate private Git repository."""

from __future__ import annotations

import argparse
import ast
import json
import os
import platform
import re
import subprocess
import sys
from datetime import datetime
from pathlib import Path, PurePosixPath

ROOT_DIR = Path(__file__).resolve().parents[1]
DATA_DIR = ROOT_DIR / "data"
DEFAULT_REMOTE = "git@github.com:JadeFluteSwordsmanship/tick-stock-panel-data.git"
BRANCH = "main"
MAX_FILE_BYTES = 10 * 1024 * 1024
GIT_EXE = os.environ.get("TSP_GIT_EXE", "git")

_ALLOWED_EXACT = {
    ".gitignore",
    ".gitattributes",
    "user_data/watchlist.parquet",
    "user_data/watchlist_groups.json",
    "user_data/strategy_pool.json",
    "user_data/research_candidates.json",
}
_ALLOWED_PATTERNS = (
    re.compile(r"^user_data/custom_signals/[\w-]+\.json$"),
    re.compile(r"^user_data/custom_factors/[\w-]+\.json$"),
    re.compile(r"^user_data/factor_synthesis/[\w-]+\.json$"),
    re.compile(r"^user_data/strategy_overrides/[\w-]+\.json$"),
    re.compile(r"^user_data/position_policies/[\w-]+\.py$"),
    re.compile(r"^strategies/(custom|ai|composite)/[\w-]+\.py$"),
)
_SENSITIVE_JSON_KEYS = {
    "api_key",
    "apikey",
    "access_token",
    "auth_token",
    "password",
    "password_hash",
    "password_salt",
    "secret",
    "token",
    "webhook_url",
    "wecom_bot_secret",
}
_SENSITIVE_NAME_RE = re.compile(r"(?:api_?key|access_?token|auth_?token|password|secret|webhook_?url)", re.I)


class SyncError(RuntimeError):
    pass


def _run(
    args: list[str],
    *,
    cwd: Path | None = None,
    check: bool = True,
) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(
        args,
        cwd=str(cwd) if cwd else None,
        text=True,
        encoding="utf-8",
        errors="replace",
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
    )
    if check and result.returncode != 0:
        detail = (result.stderr or result.stdout).strip()
        raise SyncError(detail or f"命令失败: {' '.join(args)}")
    return result


def _git(*args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    return _run([GIT_EXE, "-C", str(DATA_DIR), *args], check=check)


def _allowed(rel: str) -> bool:
    return rel in _ALLOWED_EXACT or any(pattern.fullmatch(rel) for pattern in _ALLOWED_PATTERNS)


def _portable_assets_present() -> list[str]:
    found: list[str] = []
    for exact in sorted(_ALLOWED_EXACT - {".gitignore", ".gitattributes"}):
        if (DATA_DIR / exact).is_file():
            found.append(exact)
    for base in (
        DATA_DIR / "user_data" / "custom_signals",
        DATA_DIR / "user_data" / "custom_factors",
        DATA_DIR / "user_data" / "strategy_overrides",
        DATA_DIR / "user_data" / "factor_synthesis",
        DATA_DIR / "user_data" / "position_policies",
        DATA_DIR / "strategies" / "custom",
        DATA_DIR / "strategies" / "ai",
        DATA_DIR / "strategies" / "composite",
    ):
        if not base.is_dir():
            continue
        for path in base.iterdir():
            if path.is_file():
                rel = path.relative_to(DATA_DIR).as_posix()
                if _allowed(rel):
                    found.append(rel)
    return sorted(set(found))


def _remote_has_main() -> bool:
    result = _git("ls-remote", "--exit-code", "--heads", "origin", BRANCH, check=False)
    if result.returncode == 0:
        return True
    if result.returncode == 2:
        return False
    detail = (result.stderr or result.stdout).strip()
    raise SyncError(f"无法访问私有数据仓库: {detail or '未知 Git 错误'}")


def _configure_identity() -> None:
    if not _git("config", "user.name", check=False).stdout.strip():
        name = _run([GIT_EXE, "-C", str(ROOT_DIR), "config", "user.name"], check=False).stdout.strip()
        if name:
            _git("config", "user.name", name)
    if not _git("config", "user.email", check=False).stdout.strip():
        email = _run([GIT_EXE, "-C", str(ROOT_DIR), "config", "user.email"], check=False).stdout.strip()
        if email:
            _git("config", "user.email", email)


def ensure_repository(remote: str) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    git_dir = DATA_DIR / ".git"
    if not git_dir.exists():
        local_assets = _portable_assets_present()
        _run([GIT_EXE, "init", "-b", BRANCH, str(DATA_DIR)])
        _git("remote", "add", "origin", remote)
        _git("config", "core.autocrlf", "false")
        _configure_identity()
        if _remote_has_main():
            if local_assets:
                raise SyncError(
                    "私有仓库已有内容，但本机 data 也有尚未纳入版本管理的用户资产。"
                    "请先备份并人工决定保留哪一份，已停止自动覆盖。"
                )
            _git("fetch", "origin", BRANCH)
            _git("checkout", "-B", BRANCH, f"origin/{BRANCH}")
        return

    remotes = _git("remote").stdout.split()
    if "origin" not in remotes:
        _git("remote", "add", "origin", remote)
    else:
        current = _git("remote", "get-url", "origin").stdout.strip()
        if current != remote:
            raise SyncError(f"data 仓库 origin 与预期不符: {current}")
    _git("config", "core.autocrlf", "false")
    _configure_identity()


def _status_lines() -> list[str]:
    return [line for line in _git("status", "--porcelain", "--untracked-files=normal").stdout.splitlines() if line]


def pull(remote: str) -> None:
    ensure_repository(remote)
    if not _remote_has_main():
        print("私有数据仓库仍为空，跳过拉取。")
        return
    dirty = _status_lines()
    if dirty:
        print("警告：本机有尚未推送的用户资产改动，本次启动跳过自动拉取。", file=sys.stderr)
        print("请在适当时机运行 sync-tsp-data 入口提交并推送。", file=sys.stderr)
        return
    result = _git("pull", "--ff-only", "origin", BRANCH, check=False)
    if result.returncode == 0:
        message = (result.stdout or "").strip()
        print(message or "用户资产已同步。")
        return
    detail = (result.stderr or result.stdout).strip()
    if "fast-forward" in detail.lower() or "diverg" in detail.lower():
        raise SyncError(f"私有数据仓库历史已分叉，已停止启动以避免覆盖: {detail}")
    print(f"警告：暂时无法拉取私有数据仓库，继续使用本机数据: {detail}", file=sys.stderr)


def _staged_paths() -> list[str]:
    raw = _git("diff", "--cached", "--name-only", "-z").stdout
    return [name for name in raw.split("\0") if name]


def _walk_json(value: object, rel: str) -> None:
    if isinstance(value, dict):
        for key, child in value.items():
            normalized = str(key).strip().lower()
            if normalized in _SENSITIVE_JSON_KEYS and child not in (None, "", [], {}):
                raise SyncError(f"{rel} 含敏感字段 {key!r}，拒绝提交")
            _walk_json(child, rel)
    elif isinstance(value, list):
        for child in value:
            _walk_json(child, rel)


def _validate_python(path: Path, rel: str) -> None:
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=rel)
    except (OSError, UnicodeDecodeError, SyntaxError) as exc:
        raise SyncError(f"{rel} 无法通过 Python 语法检查: {exc}") from exc
    for node in ast.walk(tree):
        if not isinstance(node, (ast.Assign, ast.AnnAssign)):
            continue
        value = node.value
        if not isinstance(value, ast.Constant) or not isinstance(value.value, str) or not value.value:
            continue
        targets = node.targets if isinstance(node, ast.Assign) else [node.target]
        for target in targets:
            if isinstance(target, ast.Name) and _SENSITIVE_NAME_RE.search(target.id):
                raise SyncError(f"{rel} 疑似硬编码敏感值 {target.id!r}，拒绝提交")


def _validate_staged(paths: list[str]) -> None:
    for rel in paths:
        normalized = PurePosixPath(rel).as_posix()
        if not _allowed(normalized):
            raise SyncError(f"同步白名单之外的文件被暂存，拒绝提交: {normalized}")
        path = DATA_DIR / normalized
        if not path.exists():
            continue
        if path.is_symlink() or not path.is_file():
            raise SyncError(f"只允许提交普通文件: {normalized}")
        if path.stat().st_size > MAX_FILE_BYTES:
            raise SyncError(f"文件超过 10MB 上限，拒绝提交: {normalized}")
        if path.suffix == ".json":
            try:
                payload = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise SyncError(f"{normalized} 不是有效 JSON: {exc}") from exc
            _walk_json(payload, normalized)
        elif path.suffix == ".py":
            _validate_python(path, normalized)
        elif path.suffix == ".parquet":
            payload = path.read_bytes()
            if len(payload) < 8 or payload[:4] != b"PAR1" or payload[-4:] != b"PAR1":
                raise SyncError(f"{normalized} 不是有效的 Parquet 文件")


def push(remote: str, message: str | None) -> None:
    ensure_repository(remote)
    _git("add", "-A")
    staged = _staged_paths()
    _validate_staged(staged)
    if staged:
        commit_message = message or (
            f"sync user data from {platform.node() or platform.system()} "
            f"at {datetime.now().astimezone():%Y-%m-%d %H:%M:%S %z}"
        )
        _git("commit", "-m", commit_message)

    if _remote_has_main():
        result = _git("pull", "--rebase", "origin", BRANCH, check=False)
        if result.returncode != 0:
            _git("rebase", "--abort", check=False)
            detail = (result.stderr or result.stdout).strip()
            raise SyncError(
                "远端与本机用户资产发生冲突，自动同步已停止且未覆盖任何一方。"
                f"请先人工处理冲突。Git 信息: {detail}"
            )
    elif not staged:
        print("没有可提交的用户资产；远端仍为空。")
        return

    if not staged and not _status_lines():
        ahead = _git("rev-list", "--count", f"origin/{BRANCH}..HEAD", check=False)
        if ahead.returncode == 0 and ahead.stdout.strip() == "0":
            print("用户资产已经是最新状态，无需推送。")
            return

    _git("push", "-u", "origin", BRANCH)
    print(f"已将 {len(staged)} 个变更同步到私有数据仓库。")


def status(remote: str) -> None:
    ensure_repository(remote)
    result = _git("status", "--short", "--branch")
    print(result.stdout.rstrip() or "工作区干净")


def main() -> int:
    parser = argparse.ArgumentParser(description="同步 TSP 轻量用户资产")
    parser.add_argument("action", choices=("pull", "push", "status"))
    parser.add_argument("--remote", default=os.environ.get("TSP_DATA_GIT_REMOTE", DEFAULT_REMOTE))
    parser.add_argument("--message")
    args = parser.parse_args()
    try:
        if args.action == "pull":
            pull(args.remote)
        elif args.action == "push":
            push(args.remote, args.message)
        else:
            status(args.remote)
    except (OSError, SyncError) as exc:
        print(f"TSP 用户资产同步失败: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
