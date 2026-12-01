"""规则加载与条件求值。

条件是一套小的声明式 DSL，让规则能纯用 YAML 表达（社区贡献者不需要写 Python）：

    when:
      all:
        - field: operation.irreversible
          eq: true
        - field: rollback.available
          eq: false

组合器：all / any / not
算子：  eq ne gt gte lt lte in not_in contains not_contains
        empty not_empty exists truthy falsy regex
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from .models import Rule

__all__ = [
    "load_rule_packs",
    "load_calendar",
    "evaluate",
    "validate_condition",
    "describe",
    "RuleLoadError",
]

try:  # PyYAML 是可选依赖：有就用，没有也能跑（此时只支持 JSON 规则）
    import yaml as _yaml
except Exception:  # pragma: no cover
    _yaml = None

_MISSING = object()

_COMBINATORS = ("all", "any", "not")

_OPERATORS = (
    "eq", "ne", "gt", "gte", "lt", "lte",
    "in", "not_in", "contains", "not_contains",
    "empty", "not_empty", "exists", "truthy", "falsy", "regex",
)

_OP_LABEL = {
    "eq": "=", "ne": "≠", "gt": ">", "gte": "≥", "lt": "<", "lte": "≤",
    "in": "属于", "not_in": "不属于", "contains": "包含", "not_contains": "不包含",
    "empty": "为空", "not_empty": "非空", "exists": "存在", "truthy": "为真",
    "falsy": "为假", "regex": "匹配", "not": "不满足",
}


class RuleLoadError(RuntimeError):
    """规则包格式错误。"""


def _read_yaml(path: Path) -> dict[str, Any]:
    text = path.read_text(encoding="utf-8")
    if _yaml is not None:
        return _yaml.safe_load(text) or {}
    # 没有 PyYAML 时，规则写成 JSON 也能加载（JSON 是 YAML 的子集）
    return json.loads(text)


def _resolve(ctx: dict[str, Any], path: str) -> Any:
    """按点号路径取值；同时支持 ctx 里直接存了 'a.b' 这种扁平键。"""
    if path in ctx:
        return ctx[path]
    cur: Any = ctx
    for part in path.split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            return _MISSING
    return cur


def _is_empty(value: Any) -> bool:
    if value is _MISSING or value is None:
        return True
    if isinstance(value, (str, list, tuple, dict, set)):
        return len(value) == 0
    return False


def _eval_leaf(ctx: dict[str, Any], cond: dict[str, Any]) -> tuple[bool, list[str]]:
    field_path = cond.get("field", "")
    actual = _resolve(ctx, field_path)
    display = "—" if actual is _MISSING or actual is None else str(actual)

    for op in _OPERATORS:
        if op not in cond:
            continue
        expected = cond[op]

        if op == "empty":
            ok = _is_empty(actual)
        elif op == "not_empty":
            ok = not _is_empty(actual)
        elif op == "exists":
            ok = actual is not _MISSING and actual is not None
        elif op == "truthy":
            ok = bool(actual) if actual is not _MISSING else False
        elif op == "falsy":
            ok = not bool(actual) if actual is not _MISSING else True
        elif actual is _MISSING or actual is None:
            ok = False
        elif op == "eq":
            ok = actual == expected
        elif op == "ne":
            ok = actual != expected
        elif op in ("gt", "gte", "lt", "lte"):
            try:
                a, b = float(actual), float(expected)
            except (TypeError, ValueError):
                ok = False
            else:
                ok = {"gt": a > b, "gte": a >= b, "lt": a < b, "lte": a <= b}[op]
        elif op == "in":
            ok = actual in (expected or [])
        elif op == "not_in":
            ok = actual not in (expected or [])
        elif op == "contains":
            ok = expected in actual if isinstance(actual, (list, tuple, str, set)) else False
        elif op == "not_contains":
            ok = expected not in actual if isinstance(actual, (list, tuple, str, set)) else True
        else:  # regex
            try:
                ok = re.search(str(expected), str(actual)) is not None
            except re.error:
                ok = False

        if not ok:
            return False, []
        return True, [f"{field_path} = {display}"]

    raise RuleLoadError(f"条件缺少可用算子: {cond!r}")


def validate_condition(cond: Any, path: str = "when") -> None:
    """在**加载期**校验条件树，而不是等到求值时才发现写错。

    为什么需要它：`evaluate` 只会按 `_OPERATORS` 的顺序取**第一个**命中的算子。
    如果一个叶子写了两个算子（例如同时写 `empty: true` 和 `eq: 1`），
    第二个会被静默忽略 —— 规则照常加载、照常求值，只是判的东西不是作者想判的。
    这是最难发现的一类错误，所以必须在加载期直接拒绝。

    校验内容：
      · 条件不得为空
      · 组合器必须唯一，且 body 结构正确（all/any 为非空列表，not 为条件对象）
      · 叶子必须同时有 field 和**恰好一个**算子
      · 不得出现未知键（拼错的算子名会被这里抓住）
    """
    if not cond:
        raise RuleLoadError(f"{path}: 条件为空")
    if not isinstance(cond, dict):
        raise RuleLoadError(f"{path}: 条件必须是对象，实际是 {type(cond).__name__}")

    for comb in _COMBINATORS:
        if comb not in cond:
            continue
        extra = set(cond) - {comb}
        if extra:
            raise RuleLoadError(f"{path}: 组合器 {comb} 与其它键共处一层 -> {sorted(extra)}")
        body = cond[comb]
        if comb == "not":
            validate_condition(body, f"{path}.not")
        else:
            if not isinstance(body, list):
                raise RuleLoadError(f"{path}.{comb}: 必须是条件列表")
            if not body:
                raise RuleLoadError(f"{path}.{comb}: 不能为空列表（空组合恒不命中，属静默失效）")
            for i, child in enumerate(body):
                validate_condition(child, f"{path}.{comb}[{i}]")
        return

    if "field" not in cond:
        raise RuleLoadError(f"{path}: 叶子条件缺少 field")

    ops = [op for op in _OPERATORS if op in cond]
    if not ops:
        raise RuleLoadError(f"{path}: 条件缺少算子，可用算子 {_OPERATORS}")
    if len(ops) > 1:
        raise RuleLoadError(
            f"{path}: 一个条件里出现多个算子 {ops}，只有 {ops[0]} 会生效。"
            f"请拆成 all: [...] 分别表达"
        )

    unknown = set(cond) - {"field"} - set(_OPERATORS)
    if unknown:
        raise RuleLoadError(f"{path}: 未知键 {sorted(unknown)}（算子名是否拼错？）")


def evaluate(ctx: dict[str, Any], cond: dict[str, Any]) -> tuple[bool, list[str]]:
    """求值一个条件树，返回 (是否命中, 证据列表)。"""
    if not cond:
        return False, []

    for comb in _COMBINATORS:
        if comb not in cond:
            continue
        body = cond[comb]

        if comb == "all":
            evidence: list[str] = []
            for child in body:
                ok, ev = evaluate(ctx, child)
                if not ok:
                    return False, []
                evidence.extend(ev)
            return True, evidence

        if comb == "any":
            evidence = []
            matched = False
            for child in body:
                ok, ev = evaluate(ctx, child)
                if ok:
                    matched = True
                    evidence.extend(ev)
            return matched, evidence

        # not
        ok, _ = evaluate(ctx, body)
        return (not ok), []

    return _eval_leaf(ctx, cond)


def describe(cond: dict[str, Any]) -> str:
    """把条件翻译成人话，用于报告里说明'这条规则检查了什么'。"""
    if not cond:
        return ""

    for comb in _COMBINATORS:
        if comb not in cond:
            continue
        body = cond[comb]
        if comb == "not":
            return f"不满足（{describe(body)}）"
        joiner = " 且 " if comb == "all" else " 或 "
        return joiner.join(describe(c) for c in body)

    field_path = cond.get("field", "")
    for op in _OPERATORS:
        if op in cond:
            expected = cond[op]
            if op in ("empty", "not_empty", "exists", "truthy", "falsy"):
                return f"{field_path} {_OP_LABEL[op]}"
            if isinstance(expected, (list, tuple)):
                expected = "/".join(str(x) for x in expected)
            return f"{field_path} {_OP_LABEL[op]} {expected}"
    return field_path


def load_rule_packs(rules_dir: str | Path) -> tuple[list[Rule], str]:
    """加载规则目录下所有 *.yaml / *.json（以 _ 开头的文件跳过）。"""
    rules_dir = Path(rules_dir)
    if not rules_dir.is_dir():
        raise RuleLoadError(f"规则目录不存在: {rules_dir}")

    rules: list[Rule] = []
    versions: list[str] = []
    seen: set[str] = set()

    for path in sorted(rules_dir.iterdir()):
        if path.name.startswith("_") or path.suffix.lower() not in (".yaml", ".yml", ".json"):
            continue
        doc = _read_yaml(path)
        pack_name = doc.get("pack") or path.stem
        versions.append(str(doc.get("version", "")))
        for raw in doc.get("rules", []):
            rid = raw.get("id")
            if not rid:
                raise RuleLoadError(f"{path.name}: 规则缺少 id")
            if rid in seen:
                raise RuleLoadError(f"{path.name}: 规则 id 重复 -> {rid}")
            seen.add(rid)
            when = raw.get("when", {}) or {}
            try:
                validate_condition(when, path=f"{path.name}:{rid}.when")
            except RuleLoadError as exc:
                raise RuleLoadError(str(exc)) from None
            rules.append(
                Rule(
                    id=rid,
                    title=raw.get("title", rid),
                    pack=pack_name,
                    dimension=raw.get("dimension", "process"),
                    score=int(raw.get("score", 0)),
                    severity=raw.get("severity", "medium"),
                    redline=bool(raw.get("redline", False)),
                    when=when,
                    why=(raw.get("why") or "").strip(),
                    fix=(raw.get("fix") or "").strip(),
                )
            )

    if not rules:
        raise RuleLoadError(f"{rules_dir} 下没有加载到任何规则")

    version = next((v for v in versions if v), "0.1.0")
    return rules, version


def load_calendar(rules_dir: str | Path) -> dict[str, Any]:
    """加载 _freeze-calendar.yaml。缺失时返回保守默认值。"""
    path = Path(rules_dir) / "_freeze-calendar.yaml"
    defaults: dict[str, Any] = {
        "freeze_periods": [],
        "business_hours": {"start": "08:00", "end": "19:00", "weekdays_only": True},
        "period_end_days": [1, 29, 30, 31],
        "min_headroom_min": 30,
        "default_verification_min": 20,
    }
    if not path.is_file():
        return defaults
    doc = _read_yaml(path) or {}
    defaults.update({k: v for k, v in doc.items() if v is not None})
    return defaults
