"""GoNoGo 数据模型。

设计原则：报告里的每一个分数都必须能追溯到一条具体规则和一个具体字段值。
没有不可解释的黑箱分。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

__all__ = [
    "Finding",
    "Report",
    "Rule",
    "DIMENSION_LABEL",
    "GATE_LABEL",
    "GATE_ORDER",
    "SEVERITY_LABEL",
    "SEVERITY_ORDER",
    "gate_for_score",
]

GATE_ORDER = ("APPROVE", "REVIEW", "ESCALATE", "BLOCK")

GATE_LABEL = {
    "APPROVE": "常规审批",
    "REVIEW": "提交变更委员会评审",
    "ESCALATE": "升级审批 + 加严措施",
    "BLOCK": "拒绝受理，需重新设计",
}

GATE_ACTION = {
    "APPROVE": "按现有审批流执行；执行前确认回滚脚本可用、验证项与阈值已就位。",
    "REVIEW": "提交变更委员会，重点复核命中项；补齐证据后再安排窗口。",
    "ESCALATE": "升级一级审批，并要求：① 回滚脚本预演通过 ② 业务方书面知情 ③ 窗口内三岗值守。",
    "BLOCK": "不予受理。请按命中项的整改建议重新设计方案后再次提交。",
}

DIMENSION_LABEL = {
    "process": "流程与权限一致性",
    "timing": "时间窗与封网",
    "blast": "作业半径",
    "scheduling": "调度与协同",
    "rollback": "可回滚与可验证",
    "data": "数据面风险",
}

SEVERITY_LABEL = {
    "critical": "严重",
    "high": "高",
    "medium": "中",
    "low": "低",
}

SEVERITY_ORDER = {"critical": 0, "high": 1, "medium": 2, "low": 3}

# 每个维度最多能扣多少分。
#
# 为什么必须封顶：规则集是社区共建的，会不断变长。如果直接累加每条规则的分数，
# 那么"加一条新规则"这件事本身就会让所有方案的分数集体虚高 —— 分数会随规则数量
# 漂移，历史报告之间不再可比。按维度封顶之后，新增规则只会让同一维度内的判定
# 更细，不会改变量纲。
DIMENSION_CAP = {
    "process": 15,
    "timing": 20,
    "blast": 20,
    "scheduling": 15,
    "rollback": 25,
    "data": 20,
}

# 命中禁飞项时，分数下限（保证落在 BLOCK 区间，与结论一致）
REDLINE_SCORE_FLOOR = 70

# 分数 -> 门禁结论
_GATE_CUTS = ((70, "BLOCK"), (45, "ESCALATE"), (20, "REVIEW"), (0, "APPROVE"))


def gate_for_score(score: int, redline_hit: bool = False) -> str:
    """根据分数决定门禁结论。命中禁飞项直接 BLOCK。"""
    if redline_hit:
        return "BLOCK"
    for cut, gate in _GATE_CUTS:
        if score >= cut:
            return gate
    return "APPROVE"


@dataclass
class Rule:
    """一条规则。社区贡献的就是这个东西。"""

    id: str
    title: str
    pack: str
    dimension: str
    score: int
    severity: str = "medium"
    redline: bool = False
    when: dict[str, Any] = field(default_factory=dict)
    why: str = ""
    fix: str = ""


@dataclass
class Finding:
    """一次规则命中。"""

    rule: Rule
    evidence: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "rule_id": self.rule.id,
            "title": self.rule.title,
            "pack": self.rule.pack,
            "dimension": self.rule.dimension,
            "dimension_label": DIMENSION_LABEL.get(self.rule.dimension, self.rule.dimension),
            "score": self.rule.score,
            "severity": self.rule.severity,
            "redline": self.rule.redline,
            "evidence": self.evidence,
            "why": self.rule.why,
            "fix": self.rule.fix,
        }


@dataclass
class Report:
    """一份完整的预审报告。"""

    plan: dict[str, Any]
    score: int
    gate: str
    findings: list[Finding] = field(default_factory=list)
    dimension_scores: dict[str, int] = field(default_factory=dict)
    dimension_raw: dict[str, int] = field(default_factory=dict)
    derived: dict[str, Any] = field(default_factory=dict)
    missing: list[str] = field(default_factory=list)
    rules_total: int = 0
    ruleset_version: str = "0.1.0"

    @property
    def gate_label(self) -> str:
        return GATE_LABEL.get(self.gate, self.gate)

    @property
    def gate_action(self) -> str:
        return GATE_ACTION.get(self.gate, "")

    @property
    def redlines(self) -> list[Finding]:
        return [f for f in self.findings if f.rule.redline]

    @property
    def blockers(self) -> list[Finding]:
        """分数最高的前三条，用于报告摘要。"""
        return sorted(self.findings, key=lambda f: (-f.rule.score, f.rule.id))[:3]

    def to_dict(self) -> dict[str, Any]:
        return {
            "change": {
                "id": self.plan.get("meta", {}).get("id"),
                "title": self.plan.get("meta", {}).get("title"),
                "type": self.plan.get("meta", {}).get("type", "normal"),
            },
            "verdict": {
                "gate": self.gate,
                "gate_label": self.gate_label,
                "score": self.score,
                "redline_hit": bool(self.redlines),
                "action": self.gate_action,
            },
            "dimension_scores": self.dimension_scores,
            "dimension_scores_raw": self.dimension_raw,
            "dimension_cap": DIMENSION_CAP,
            "derived": self.derived,
            "missing_fields": self.missing,
            "findings": [f.to_dict() for f in self.findings],
            "stats": {
                "rules_evaluated": self.rules_total,
                "rules_hit": len(self.findings),
                "ruleset_version": self.ruleset_version,
            },
        }
