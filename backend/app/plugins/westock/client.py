"""Bridge to the legacy WeStock JavaScript Skill.

The bundled JavaScript receives JSON from the upstream service and then renders Markdown for
interactive agents.  This bridge preloads ``capture_preload.mjs`` so ``Response.clone().json()``
is persisted before rendering.  It never parses Markdown and never extracts or reuses credentials
embedded in the Skill bundle.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any


class WeStockError(RuntimeError):
    """The JavaScript Skill could not return a usable structured response."""


_DEFAULT_SCRIPT = Path.home() / ".openclaw" / "skills" / "westock-data" / "scripts" / "index.js"
_DEFAULT_CLI = Path.home() / ".local" / "bin" / "westock"
_PRELOAD = Path(__file__).with_name("capture_preload.mjs")


def script_path() -> Path:
    configured = os.getenv("WESTOCK_JS_CLI", "").strip()
    return Path(configured).expanduser() if configured else _DEFAULT_SCRIPT


def availability() -> tuple[bool, str]:
    node = shutil.which("node")
    if not node:
        return False, "未找到 Node.js 18+"
    script = script_path()
    if not script.is_file():
        return False, (
            "未找到 OpenClaw westock-data Skill；请安装后设置 WESTOCK_JS_CLI 指向 "
            "scripts/index.js"
        )
    if not _PRELOAD.is_file():
        return False, "缺少 WeStock JSON capture preload"
    return True, "ok"


def cli_path() -> Path:
    configured = os.getenv("WESTOCK_CLI", "").strip()
    if configured:
        return Path(configured).expanduser()
    discovered = shutil.which("westock")
    return Path(discovered) if discovered else _DEFAULT_CLI


def cli_availability() -> tuple[bool, str]:
    executable = cli_path()
    if not executable.is_file():
        return False, "未找到 WeStock CLI；请安装后设置 WESTOCK_CLI 指向 westock 可执行文件"
    if not os.access(executable, os.X_OK):
        return False, f"WeStock CLI 不可执行: {executable}"
    return True, "ok"


def to_westock_symbol(symbol: str) -> str:
    """TSP ``600519.SH`` → WeStock ``sh600519``."""
    raw = str(symbol or "").strip()
    if len(raw) == 9 and raw[6] == ".":
        code, market = raw[:6], raw[7:].lower()
        if code.isdigit() and market in {"sh", "sz", "bj"}:
            return f"{market}{code}"
    if len(raw) == 8 and raw[:2].lower() in {"sh", "sz", "bj"} and raw[2:].isdigit():
        return raw.lower()
    raise ValueError(f"WeStock 暂只接入沪深京 A 股代码，收到: {symbol}")


def to_tsp_symbol(symbol: str) -> str | None:
    """WeStock ``sh600519`` → TSP ``600519.SH``."""
    raw = str(symbol or "").strip().lower()
    if len(raw) == 8 and raw[:2] in {"sh", "sz", "bj"} and raw[2:].isdigit():
        return f"{raw[2:]}.{raw[:2].upper()}"
    return None


def _extract_finance_rows(payloads: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Normalize the Skill's one-period and multi-period JSON envelopes."""
    out: list[dict[str, Any]] = []
    for payload in payloads:
        data = payload.get("data")
        if not isinstance(data, dict):
            continue

        stocks = data.get("stocks")
        if isinstance(stocks, list):
            for stock in stocks:
                if not isinstance(stock, dict) or not isinstance(stock.get("data"), dict):
                    continue
                row = dict(stock["data"])
                row.setdefault("SecuCode", stock.get("code"))
                out.append(row)
            continue

        series = data.get("series")
        if isinstance(series, list):
            for item in series:
                if not isinstance(item, dict) or not isinstance(item.get("data"), dict):
                    continue
                row = dict(item["data"])
                row.setdefault("SecuCode", data.get("code"))
                out.append(row)
    return out


class WeStockJSClient:
    """Run the installed JavaScript Skill and return captured upstream JSON."""

    def __init__(
        self,
        *,
        script: Path | None = None,
        node: str | None = None,
        timeout: float = 60.0,
    ) -> None:
        self.script = (script or script_path()).expanduser().resolve()
        self.node = node or shutil.which("node") or "node"
        self.timeout = timeout

    def _run(self, *args: str) -> list[dict[str, Any]]:
        if not self.script.is_file():
            raise WeStockError(f"WeStock JavaScript 不存在: {self.script}")
        capture_path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(prefix="tsp-westock-", suffix=".json", delete=False) as f:
                capture_path = Path(f.name)
                f.write(b"[]")
            env = os.environ.copy()
            env["WESTOCK_CAPTURE_PATH"] = str(capture_path)
            try:
                proc = subprocess.run(
                    [
                        self.node,
                        "--import",
                        _PRELOAD.resolve().as_uri(),
                        str(self.script),
                        *args,
                    ],
                    cwd=self.script.parent,
                    env=env,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.PIPE,
                    text=True,
                    timeout=self.timeout,
                    check=False,
                )
            except subprocess.TimeoutExpired as exc:
                raise WeStockError(f"WeStock 请求超时（{self.timeout:g}s）") from exc
            if proc.returncode != 0:
                detail = (proc.stderr or "").strip().splitlines()
                message = detail[-1] if detail else f"退出码 {proc.returncode}"
                raise WeStockError(f"WeStock 命令失败: {message}")
            try:
                payloads = json.loads(capture_path.read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                raise WeStockError("WeStock 原始 JSON 捕获失败") from exc
            if not isinstance(payloads, list):
                raise WeStockError("WeStock 原始 JSON 结构不是列表")
            for payload in payloads:
                if not isinstance(payload, dict):
                    raise WeStockError("WeStock 原始 JSON 包含非对象响应")
                code = payload.get("code")
                if code not in (0, "0"):
                    raise WeStockError(
                        f"WeStock 上游错误 code={code}: {payload.get('msg') or 'unknown'}"
                    )
            return payloads
        finally:
            if capture_path is not None:
                capture_path.unlink(missing_ok=True)

    def finance(
        self,
        statement: str,
        symbols: list[str],
        *,
        limit: int,
    ) -> list[dict[str, Any]]:
        codes = [to_westock_symbol(symbol) for symbol in symbols]
        if not codes:
            return []
        payloads = self._run(
            "finance",
            ",".join(codes),
            "--type",
            statement,
            "--num",
            str(limit),
        )
        return _extract_finance_rows(payloads)

    def lhb_tabs(self, tabs: list[str], date: str | None = None) -> dict[str, Any]:
        requested = [tab for tab in tabs if tab in {"jg", "yyb", "gslmr", "gslxw"}]
        if not requested:
            return {}
        args = ["lhb", "--tab", ",".join(requested)]
        if date:
            args.extend(["--date", date])
        payloads = self._run(*args)
        for payload in reversed(payloads):
            data = payload.get("data")
            if isinstance(data, dict) and any(tab in data for tab in requested):
                return data
        return {}

    def lhb(self, tab: str, date: str | None = None) -> dict[str, Any]:
        return self.lhb_tabs([tab], date)


class WeStockCLIClient:
    """Run the native WeStock CLI in JSON mode for research-only endpoints."""

    def __init__(
        self,
        *,
        executable: Path | None = None,
        timeout: float = 60.0,
    ) -> None:
        self.executable = (executable or cli_path()).expanduser().resolve()
        self.timeout = timeout

    def _run_json(self, *args: str) -> Any:
        if not self.executable.is_file():
            raise WeStockError(f"WeStock CLI 不存在: {self.executable}")
        if not os.access(self.executable, os.X_OK):
            raise WeStockError(f"WeStock CLI 不可执行: {self.executable}")
        try:
            proc = subprocess.run(
                [str(self.executable), "--json", *args],
                capture_output=True,
                text=True,
                timeout=self.timeout,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise WeStockError(f"WeStock CLI 请求超时（{self.timeout:g}s）") from exc
        if proc.returncode != 0:
            detail = (proc.stderr or proc.stdout or "").strip().splitlines()
            message = detail[-1] if detail else f"退出码 {proc.returncode}"
            raise WeStockError(f"WeStock CLI 命令失败: {message}")
        try:
            return json.loads(proc.stdout)
        except (TypeError, ValueError) as exc:
            raise WeStockError("WeStock CLI 未返回有效 JSON") from exc

    def stock_lhb(self, symbol: str, date: str) -> list[dict[str, Any]]:
        payload = self._run_json(
            "fund",
            "lhb",
            to_westock_symbol(symbol),
            "--date",
            date,
        )
        if not isinstance(payload, list):
            raise WeStockError("WeStock 个股龙虎榜 JSON 结构不是列表")
        if not all(isinstance(row, dict) for row in payload):
            raise WeStockError("WeStock 个股龙虎榜包含非对象记录")
        return payload

    def etf_nav(self, symbols: list[str], start: str, end: str) -> list[dict[str, Any]]:
        """ETF 单位净值与收盘价历史 (WeStock ``etf nav``)。

        返回外层 JSON 数组, 每项含 ``code/date/closePrice/nav``。一次调用覆盖
        多个标的与整段日期, 用于回补历史溢折率。
        """
        codes = [to_westock_symbol(symbol) for symbol in symbols]
        if not codes:
            return []
        payload = self._run_json(
            "etf", "nav", ",".join(codes), "--start", start, "--end", end,
        )
        if not isinstance(payload, list) or not all(
            isinstance(row, dict) for row in payload
        ):
            raise WeStockError("WeStock ETF 净值 JSON 结构不是对象列表")
        return payload

    def etf_overview(self, symbols: list[str], date: str) -> list[dict[str, Any]]:
        """指定交易日 ETF 概览 (WeStock ``etf overview``), 含 ``etfDisc`` 溢价率。

        当日 NAV 尚未公布时 ``etf nav`` 会用收盘价占位; ``etfDisc`` 来自
        实时/最近一期 IOPV, 可补足这种未完成 bar。
        """
        codes = [to_westock_symbol(symbol) for symbol in symbols]
        if not codes:
            return []
        payload = self._run_json(
            "etf", "overview", ",".join(codes), "--date", date,
        )
        if not isinstance(payload, list) or not all(
            isinstance(row, dict) for row in payload
        ):
            raise WeStockError("WeStock ETF 概览 JSON 结构不是对象列表")
        return payload
