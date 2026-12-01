"""预审引擎：把一份变更方案变成一份可解释的评审报告。

核心分工（这是 GoNoGo 与"让 LLM 看着办"的工具最大的区别）：

    确定性规则引擎  → 负责「定级」。因为定级必须可复现、可审计、可申诉。
    LLM（可选）     → 只负责「抽取」与「解释」。把非结构化方案变成字段，把命中原因讲成人话。

换句话说：**不要让 LLM 决定变更能不能上生产。**
"""

from __future__ import annotations

import copy
from datetime import datetime, time as _time
from pathlib import Path
from typing import Any

from .models import DIMENSION_CAP, REDLINE_SCORE_FLOOR, Finding, Report, gate_for_score
from .rules import evaluate, load_calendar, load_rule_packs

__all__ = ["review", "build_context", "DEFAULT_RULES_DIR"]

DEFAULT_RULES_DIR = Path(__file__).resolve().parent / "rules"

# 影响范围等级：申报值 -> 序数
_SCOPE_RANK = {
    "single-instance": 1,
    "single-service": 2,
    "single-az": 3,
    "multi-az": 4,
    "global": 5,
}

_CRITICALITY_RANK = {"P3": 0, "P2": 1, "P1": 2, "P0": 3}

# 已知字段的默认值。显式归一化，避免"字段没写"被误判成"条件不成立"。
_DEFAULTS: dict[str, Any] = {
    "meta.implementer": "",
    "meta.reviewer": "",
    "meta.reviewer_same_as_implementer": False,
    "meta.change_record_id": "",
    "meta.type": "normal",
    "meta.emergency_reason": "",
    "operation.irreversible": False,
    "operation.elevated_privilege": False,
    "operation.privilege_justification": "",
    "operation.data_snapshot": False,
    "operation.estimated_min": 0,
    "operation.steps_count": 0,
    "operation.has_rollback_data_plan": False,
    "data.is_stateful": False,
    "data.affects_data_plane": False,
    "data.has_consistency_check": False,
    "data.volume_gb": None,
    "rollback.available": False,
    "rollback.automated": False,
    "rollback.duration_min": None,
    "rollback.trigger": "",
    "verification.method": "none",
    "verification.quantifiable": False,
    "scheduling.concurrent_changes": [],
    "scheduling.backup_window_overlap": False,
    "scheduling.cross_team_dependency": False,
    "scheduling.cross_team_confirmed": False,
    "scheduling.team_available": True,
}


def _parse_dt(value: Any) -> datetime | None:
    if not value:
        return None
    if isinstance(value, datetime):
        return value
    try:
        return datetime.fromisoformat(str(value))
    except ValueError:
        return None


def _parse_hhmm(value: str) -> _time | None:
    try:
        hh, mm = str(value).split(":")
        return _time(int(hh), int(mm))
    except Exception:
        return None


def _freeze_level(window_start: datetime, window_end: datetime, periods: list[dict]) -> tuple[str, str, str]:
    """返回 (level, name, reason)。level ∈ none/soft/hard。"""
    best = ("none", "", "")
    rank = {"none": 0, "soft": 1, "hard": 2}
    for p in periods or []:
        ps, pe = _parse_dt(p.get("start")), _parse_dt(p.get("end"))
        if not ps or not pe:
            continue
        # 封网期按天生效：把结束日扩到当天 23:59:59
        pe = pe.replace(hour=23, minute=59, second=59)
        if window_start <= pe and window_end >= ps:
            level = str(p.get("level", "soft"))
            if rank.get(level, 0) > rank[best[0]]:
                best = (level, str(p.get("name", "")), str(p.get("reason", "")))
    return best


def build_context(plan: dict[str, Any], calendar: dict[str, Any] | None = None) -> tuple[dict[str, Any], list[str]]:
    """把原始方案归一化成规则可直接求值的上下文，并返回缺失的关键字段。"""
    cal = calendar or {}
    ctx: dict[str, Any] = copy.deepcopy(plan or {})

    # ---- 归一化默认值 ----
    for dotted, default in _DEFAULTS.items():
        head, _, tail = dotted.partition(".")
        section = ctx.setdefault(head, {})
        if not isinstance(section, dict):
            section = ctx[head] = {}
        if tail not in section or section[tail] is None:
            section[tail] = copy.deepcopy(default)

    meta = ctx.setdefault("meta", {})
    window = ctx.setdefault("window", {})
    operation = ctx.setdefault("operation", {})
    data = ctx.setdefault("data", {})
    rollback = ctx.setdefault("rollback", {})
    verification = ctx.setdefault("verification", {})
    scheduling = ctx.setdefault("scheduling", {})
    blast = ctx.setdefault("blast", {})
    targets = ctx.get("targets") or []
    if not isinstance(targets, list):
        targets = []
    ctx["targets"] = targets
    deps = ctx.get("deps") or []
    if not isinstance(deps, list):
        deps = []
    ctx["deps"] = deps

    missing: list[str] = []
    for path in ("meta.id", "meta.title", "meta.implementer", "meta.reviewer",
                 "meta.change_record_id", "window.start", "window.end", "operation.description"):
        head, _, tail = path.partition(".")
        value = (ctx.get(head) or {}).get(tail)
        if value in (None, "", [], {}):
            missing.append(path)
    if not targets:
        missing.append("targets")

    # ---- 时间窗派生 ----
    start, end = _parse_dt(window.get("start")), _parse_dt(window.get("end"))
    window["minutes"] = int((end - start).total_seconds() // 60) if start and end else None

    if start and end:
        level, name, reason = _freeze_level(start, end, cal.get("freeze_periods", []))
    else:
        level, name, reason = "none", "", ""
    window["freeze_level"] = level
    window["freeze_name"] = name
    window["freeze_reason"] = reason

    bh = cal.get("business_hours", {}) or {}
    bh_start, bh_end = _parse_hhmm(bh.get("start", "08:00")), _parse_hhmm(bh.get("end", "19:00"))
    in_bh = False
    if start and bh_start and bh_end:
        t = start.time()
        weekday_ok = (not bh.get("weekdays_only", True)) or start.weekday() < 5
        in_bh = weekday_ok and bh_start <= t <= bh_end
    window["is_business_hours"] = in_bh

    period_days = set(cal.get("period_end_days", [1, 29, 30, 31]) or [])
    crosses = False
    if start and end:
        cur = start.date()
        while cur <= end.date():
            if cur.day in period_days:
                crosses = True
                break
            cur = cur.fromordinal(cur.toordinal() + 1)
    window["crosses_period_end"] = crosses

    if window.get("declared_start") and window.get("declared_end"):
        window["matches_declared"] = (
            _parse_dt(window["declared_start"]) == start and _parse_dt(window["declared_end"]) == end
        )
    else:
        window["matches_declared"] = True

    # ---- 目标与依赖派生 ----
    criticalities = [str(t.get("criticality", "P3")).upper() for t in targets]
    kinds = {str(t.get("kind", "unknown")) for t in targets}
    max_crit = max(criticalities, key=lambda c: _CRITICALITY_RANK.get(c, 0)) if criticalities else "P3"
    has_primary = any(str(t.get("role", "")).lower() in ("primary", "master", "leader") for t in targets)
    cross_az = len({str(t.get("region") or t.get("zone") or t.get("az") or "") for t in targets}) > 1

    ctx["targets"] = {
        "count": len(targets),
        "max_criticality": max_crit,
        "has_primary": has_primary,
        "cross_az": cross_az,
        "kinds": len(kinds),
        "items": targets,
    }
    ctx["deps"] = {"count": len(deps), "items": deps}

    # ---- 爆炸半径一致性 ----
    declared = str(blast.get("declared", "single-instance"))
    declared_rank = _SCOPE_RANK.get(declared, 1)
    actual_rank = 1
    if len(targets) > 1:
        actual_rank = max(actual_rank, 2)
    if has_primary:
        actual_rank = max(actual_rank, 3)
    if len(kinds) > 1:
        actual_rank = max(actual_rank, 3)
    if cross_az:
        actual_rank = max(actual_rank, 4)
    if max_crit == "P0" and len(deps) >= 3:
        actual_rank = max(actual_rank, 4)

    blast["declared"] = declared
    blast["declared_rank"] = declared_rank
    blast["actual_rank"] = actual_rank
    blast["mismatch"] = actual_rank > declared_rank

    # ---- 步骤数 ----
    steps = operation.get("steps") or operation.get("commands") or []
    if isinstance(steps, str):
        steps = [s for s in steps.splitlines() if s.strip()]
    operation["steps_count"] = len(steps) if isinstance(steps, list) else 0

    # ---- 时间预算 ----
    rollback_min = int(rollback.get("duration_min") or 0)
    operation_min = int(operation.get("estimated_min") or 0)
    verification_min = int(verification.get("duration_min") or cal.get("default_verification_min", 20) or 0)
    total_recovery = operation_min + rollback_min + verification_min
    headroom = (window["minutes"] - total_recovery) if window["minutes"] is not None else None

    ctx["time"] = {
        "operation_min": operation_min,
        "rollback_min": rollback_min,
        "verification_min": verification_min,
        "total_recovery_min": total_recovery,
        "headroom_min": headroom,
        "min_headroom_min": int(cal.get("min_headroom_min", 30) or 30),
    }

    return ctx, missing


def review(plan: dict[str, Any], rules_dir: str | Path | None = None) -> Report:
    """对一份变更方案做预审，返回完整报告。"""
    rules_dir = Path(rules_dir) if rules_dir else DEFAULT_RULES_DIR
    rules, version = load_rule_packs(rules_dir)
    calendar = load_calendar(rules_dir)

    ctx, missing = build_context(plan, calendar)

    findings: list[Finding] = []
    for rule in rules:
        hit, evidence = evaluate(ctx, rule.when)
        if hit:
            findings.append(Finding(rule=rule, evidence=" ；".join(evidence)))

    findings.sort(key=lambda f: (not f.rule.redline, -f.rule.score, f.rule.id))

    redline_hit = any(f.rule.redline for f in findings)

    # 先按维度累加，再按维度封顶，最后求和。这样规则集增长不会推高整体分数。
    dimension_raw: dict[str, int] = {}
    for f in findings:
        dimension_raw[f.rule.dimension] = dimension_raw.get(f.rule.dimension, 0) + f.rule.score
    dimension_raw = dict(sorted(dimension_raw.items(), key=lambda kv: -kv[1]))

    dimension_scores = {
        dim: min(raw, DIMENSION_CAP.get(dim, 20)) for dim, raw in dimension_raw.items()
    }
    dimension_scores = dict(sorted(dimension_scores.items(), key=lambda kv: -kv[1]))

    score = min(100, sum(dimension_scores.values()))
    if redline_hit:
        score = max(score, REDLINE_SCORE_FLOOR)

    gate = gate_for_score(score, redline_hit)

    derived = {
        "window_minutes": ctx["window"].get("minutes"),
        "freeze_level": ctx["window"].get("freeze_level"),
        "freeze_name": ctx["window"].get("freeze_name"),
        "headroom_min": ctx["time"].get("headroom_min"),
        "total_recovery_min": ctx["time"].get("total_recovery_min"),
        "targets_count": ctx["targets"].get("count"),
        "declared_scope": ctx["blast"].get("declared"),
        "actual_scope_rank": ctx["blast"].get("actual_rank"),
    }

    return Report(
        plan=ctx,
        score=score,
        gate=gate,
        findings=findings,
        dimension_scores=dimension_scores,
        dimension_raw=dimension_raw,
        derived=derived,
        missing=missing,
        rules_total=len(rules),
        ruleset_version=version,
    )
