#!/usr/bin/env python3
"""构建并打包「全球宏观驾驶舱」托管扩展包。

用法: python3 build.py [version]
产物: packages/macro-cockpit-<version>.zip (前端单文件产物在 dist/, 已忽略)
"""
from __future__ import annotations

import hashlib
import os
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PROJECT = ROOT.parent.parent
FRONT = ROOT / "frontend"
VITE = PROJECT / "frontend" / "node_modules" / ".bin" / "vite"
BUNDLE = ROOT / "dist" / "extension.mjs"


def build_frontend() -> None:
    env = os.environ.copy()
    env.pop("NODE_OPTIONS", None)
    subprocess.run([str(VITE), "build"], cwd=FRONT, check=True, env=env)
    if not BUNDLE.exists():
        raise SystemExit("前端产物缺失")


def build_zip(version: str) -> Path:
    manifest = (ROOT / "extension.yaml").read_text("utf-8")
    if f"version: {version}" not in manifest:
        raise SystemExit("extension.yaml 版本与参数不一致")
    out = ROOT / "packages" / f"macro-cockpit-{version}.zip"
    out.parent.mkdir(parents=True, exist_ok=True)
    files = {"extension.yaml": (ROOT / "extension.yaml").read_bytes(),
             "frontend/extension.mjs": BUNDLE.read_bytes()}
    for p in sorted((ROOT / "backend").glob("*.py")):
        files[f"backend/{p.name}"] = p.read_bytes()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for name, payload in files.items():
            info = zipfile.ZipInfo(name)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            z.writestr(info, payload)
    digest = hashlib.sha256(out.read_bytes()).hexdigest()
    print(f"package: {out}")
    print(f"size:    {out.stat().st_size} bytes")
    print(f"sha256:  {digest}")
    print("files:   " + ", ".join(files))
    return out


if __name__ == "__main__":
    v = sys.argv[1] if len(sys.argv) > 1 else "1.1.3"
    build_frontend()
    build_zip(v)
