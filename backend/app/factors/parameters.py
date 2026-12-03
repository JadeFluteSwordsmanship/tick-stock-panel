"""自定义因子参数 (formula template + 数值参数表)。

公式里写参数名 (DSL 中为 col 节点, T2 中为普通 Python 变量), 参数值单独存
在定义的 ``parameters`` 字段里。编译期做 **AST 级绑定**, 绝不把用户字符串
拼进表达式: DSL 复用 ``compile_formula(parameters=...)`` 的 bind, T2 以
``name = <float>`` 常量赋值语句作为源码前缀注入 (同时让 window_warmup 的
常量推导看得到窗口参数)。

参数名禁用行情列/算子名/语言根名, 避免静默遮蔽数据列 (fail-closed)。
"""
from __future__ import annotations

import math
import re
from collections.abc import Mapping
from typing import Any

MAX_FACTOR_PARAMETERS = 24
PARAMETER_NAME_PATTERN = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,31}$")

# 与 dsl.OPERATORS / BASE_COLUMNS 分开硬编码, 避免 factors 包内循环 import。
RESERVED_PARAMETER_NAMES = frozenset({
    "open", "high", "low", "close", "volume", "amount", "turnover_rate",
    "prev_close", "raw_close",
    "ts_mean", "ts_std", "ts_sum", "ts_max", "ts_min", "ts_delay", "ts_delta",
    "ts_rank", "ts_zscore", "ts_corr", "ts_cov", "ts_quantile", "decay_linear",
    "rank", "zscore", "winsorize", "power", "clamp", "if_else", "min", "max",
    "log", "abs", "sign", "sqrt",
    "pl", "ctx", "symbol", "date", "and", "or", "not",
})


def normalize_parameters(raw: Any) -> dict[str, float]:
    """校验并返回 ``{name: float}``; 非法直接抛 ValueError (调用方 fail-closed)。"""
    if raw is None or raw == {}:
        return {}
    if not isinstance(raw, Mapping):
        raise ValueError("parameters 必须是 {参数名: 数值} 对象")
    if len(raw) > MAX_FACTOR_PARAMETERS:
        raise ValueError(f"参数数量不能超过 {MAX_FACTOR_PARAMETERS} 个")
    result: dict[str, float] = {}
    for key, value in raw.items():
        name = str(key)
        if not PARAMETER_NAME_PATTERN.match(name):
            raise ValueError(f"参数名 {name!r} 非法 (需字母开头的字母/数字/下划线, ≤32 字符)")
        if name in RESERVED_PARAMETER_NAMES or name.lower() in RESERVED_PARAMETER_NAMES:
            raise ValueError(f"参数名 {name!r} 与行情列/算子/语言关键字重名")
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError(f"参数 {name} 的值必须是数字")
        number = float(value)
        if not math.isfinite(number):
            raise ValueError(f"参数 {name} 的值必须是有限数字")
        result[name] = number
    return result


def parameter_cache_key(parameters: Mapping[str, float] | None) -> tuple[tuple[str, float], ...]:
    """lru_cache 键片段 (有序 tuple, 可哈希)。"""
    return tuple(sorted((parameters or {}).items()))
