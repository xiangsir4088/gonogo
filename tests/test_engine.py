"""引擎与评分不变量测试。

这里测的不是"某条规则对不对"，而是**引擎本身的性质**：
可复现、可解释、量纲稳定。这些性质一旦破坏，报告会照常生成但结论不再可信。
"""

from __future__ import annotations

import copy
import unittest

from gonogo.engine import DEFAULT_RULES_DIR, build_context, review
from gonogo.models import DIMENSION_CAP, REDLINE_SCORE_FLOOR, gate_for_score
from gonogo.rules import load_calendar


def base_plan() -> dict:
    """一份"体检合格"的基线方案：不改动时应判 APPROVE。"""
    return {
        "meta": {
            "id": "CHG-TEST-0001",
            "title": "单元测试用变更",
            "type": "normal",
            "implementer": "ops.a",
            "reviewer": "dba.b",
            "change_record_id": "CHG-TEST-0001",
        },
        "window": {
            "start": "2026-09-15T01:00:00",
            "end": "2026-09-15T04:00:00",
        },
        "targets": [
            {"name": "node-01", "kind": "database", "criticality": "P2",
             "role": "replica", "region": "cn-south-1a"},
        ],
        "deps": ["报表平台"],
        "blast": {"declared": "single-instance"},
        "data": {"is_stateful": True, "affects_data_plane": True,
                 "has_consistency_check": True, "volume_gb": 100},
        "operation": {
            "description": "重建副本索引",
            "steps": ["基线记录", "执行重建", "行数比对", "切换路由", "观察"],
            "irreversible": False,
            "elevated_privilege": False,
            "data_snapshot": True,
            "estimated_min": 90,
        },
        "verification": {"method": "automated", "quantifiable": True, "duration_min": 20},
        "rollback": {"available": True, "automated": True, "duration_min": 15,
                     "trigger": "P99 劣化超 30% 立即回退"},
        "scheduling": {"concurrent_changes": [], "backup_window_overlap": False,
                       "cross_team_dependency": False, "cross_team_confirmed": True,
                       "team_available": True},
    }


class TestGateMapping(unittest.TestCase):
    def test_score_boundaries(self):
        for score, want in [(0, "APPROVE"), (19, "APPROVE"), (20, "REVIEW"),
                            (44, "REVIEW"), (45, "ESCALATE"), (69, "ESCALATE"),
                            (70, "BLOCK"), (100, "BLOCK")]:
            with self.subTest(score=score):
                self.assertEqual(gate_for_score(score), want)

    def test_redline_always_blocks(self):
        """无论分数多少，命中禁飞项必须 BLOCK。"""
        for score in (0, 10, 30, 50):
            with self.subTest(score=score):
                self.assertEqual(gate_for_score(score, redline_hit=True), "BLOCK")


class TestGoldenPath(unittest.TestCase):
    def test_clean_plan_approves(self):
        """引擎必须敢说"通过"。一个永远不通过的评审器等于没有评审器。"""
        report = review(base_plan())
        self.assertEqual(report.gate, "APPROVE")
        self.assertEqual(report.score, 0)
        self.assertEqual(report.findings, [])
        self.assertFalse(report.redlines)

    def test_ruleset_loaded(self):
        report = review(base_plan())
        self.assertGreater(report.rules_total, 0)
        self.assertTrue(report.ruleset_version)


class TestScoreInvariants(unittest.TestCase):
    def test_dimension_cap_prevents_score_drift(self):
        """核心不变量：单维度原始扣分可以超过封顶，但计入总分时不得超过封顶。

        这是"规则集增长不会推高所有方案分数"的机制保证。
        """
        plan = base_plan()
        # 让 rollback 维度同时命中 4 条规则，原始分 40，超过封顶 25
        plan["rollback"] = {"available": True, "automated": False, "trigger": ""}
        plan["verification"] = {"method": "manual", "quantifiable": False}
        report = review(plan)

        raw = report.dimension_raw.get("rollback", 0)
        capped = report.dimension_scores.get("rollback", 0)
        self.assertGreaterEqual(raw, 40, f"预期 rollback 原始分 >= 40，实际 {raw}")
        self.assertEqual(capped, DIMENSION_CAP["rollback"])
        self.assertGreaterEqual(raw, capped)

    def test_zero_is_a_value_not_a_missing_field(self):
        """记录一个容易踩的语义边界：duration_min: 0 视为"已填写 0 分钟"，

        而不是"未填写"。因此 C6-006（未评估回滚耗时）不会命中。
        这条断言的作用是把这个行为固定下来 —— 如果将来改成"0 也算未填写"，
        这里会失败，提醒维护者去评估对既有报告的影响。
        """
        plan = base_plan()
        plan["rollback"] = {"available": True, "automated": False, "duration_min": 0}
        report = review(plan)
        self.assertNotIn("C6-006", [f.rule.id for f in report.findings])

    def test_missing_duration_triggers_c6_006(self):
        """真正未填写（键不存在）时必须命中 C6-006。"""
        plan = base_plan()
        plan["rollback"] = {"available": True, "automated": False}
        report = review(plan)
        self.assertIn("C6-006", [f.rule.id for f in report.findings])

    def test_no_dimension_exceeds_its_cap(self):
        """任何方案下，任一维度的计分都不得超过该维度封顶。"""
        plan = base_plan()
        plan["rollback"] = {"available": False}
        plan["verification"] = {"method": "none", "quantifiable": False}
        plan["operation"]["irreversible"] = True
        plan["operation"]["steps"] = []
        plan["window"] = {"start": "2026-10-02T01:00:00", "end": "2026-10-02T02:00:00"}
        report = review(plan)
        for dim, score in report.dimension_scores.items():
            with self.subTest(dim=dim):
                self.assertLessEqual(score, DIMENSION_CAP.get(dim, 20))

    def test_score_never_exceeds_100(self):
        plan = base_plan()
        plan["rollback"] = {"available": False}
        plan["verification"] = {"method": "none"}
        plan["operation"]["irreversible"] = True
        plan["operation"]["elevated_privilege"] = True
        plan["operation"]["privilege_justification"] = ""
        plan["data"]["has_consistency_check"] = False
        plan["window"] = {"start": "2026-10-02T01:00:00", "end": "2026-10-02T01:30:00"}
        report = review(plan)
        self.assertLessEqual(report.score, 100)
        self.assertGreaterEqual(report.score, 0)
        self.assertEqual(report.score, min(100, sum(report.dimension_scores.values())))

    def test_redline_sets_score_floor(self):
        """命中禁飞项时分数必须有下限，否则会出现"分数低但结论是拒绝"的自相矛盾。"""
        plan = base_plan()
        plan["operation"]["irreversible"] = True
        plan["rollback"] = {"available": False}
        report = review(plan)
        self.assertEqual(report.gate, "BLOCK")
        self.assertTrue(report.redlines)
        self.assertGreaterEqual(report.score, REDLINE_SCORE_FLOOR)
        self.assertIn("R-001", [f.rule.id for f in report.findings])

    def test_every_point_traces_to_a_rule(self):
        """可解释性：分数必须等于各维度计分之和，且每个维度都来自具体规则。"""
        plan = base_plan()
        plan["rollback"] = {"available": True, "automated": False,
                            "duration_min": 0, "trigger": ""}
        report = review(plan)
        self.assertEqual(report.score, sum(report.dimension_scores.values()))
        dims_from_findings = {f.rule.dimension for f in report.findings}
        self.assertTrue(set(report.dimension_scores) <= dims_from_findings)


class TestDeterminism(unittest.TestCase):
    def test_same_plan_same_report(self):
        """可审计的前提：同一份方案必须永远得到同一份报告。"""
        plan = base_plan()
        plan["rollback"] = {"available": False}
        r1, r2 = review(plan), review(copy.deepcopy(plan))
        self.assertEqual(r1.score, r2.score)
        self.assertEqual(r1.gate, r2.gate)
        self.assertEqual([f.rule.id for f in r1.findings],
                         [f.rule.id for f in r2.findings])

    def test_input_plan_not_mutated(self):
        """预审是只读操作，不得修改调用方传入的方案对象。"""
        plan = base_plan()
        before = copy.deepcopy(plan)
        review(plan)
        self.assertEqual(plan, before)

    def test_findings_sorted_redline_first_then_score(self):
        plan = base_plan()
        plan["operation"]["irreversible"] = True
        plan["rollback"] = {"available": False}
        report = review(plan)
        keys = [(not f.rule.redline, -f.rule.score) for f in report.findings]
        self.assertEqual(keys, sorted(keys))


class TestDerivedFacts(unittest.TestCase):
    def test_window_minutes(self):
        ctx, _ = build_context(base_plan(), load_calendar(DEFAULT_RULES_DIR))
        self.assertEqual(ctx["window"]["minutes"], 180)

    def test_hard_freeze_detected(self):
        """国庆封网期 2026-09-28 ~ 10-08 必须被识别为硬封网。"""
        plan = base_plan()
        plan["window"] = {"start": "2026-10-02T01:00:00", "end": "2026-10-02T03:00:00"}
        report = review(plan)
        self.assertEqual(report.derived["freeze_level"], "hard")
        self.assertIn("C3-001", [f.rule.id for f in report.findings])

    def test_soft_freeze_detected(self):
        plan = base_plan()
        plan["window"] = {"start": "2026-09-25T01:00:00", "end": "2026-09-25T03:00:00"}
        report = review(plan)
        self.assertEqual(report.derived["freeze_level"], "soft")

    def test_negative_headroom_detected(self):
        """窗口装不下 作业+回滚+验证 时必须报负余量，并命中 C3-004。"""
        plan = base_plan()
        plan["window"] = {"start": "2026-09-15T01:00:00", "end": "2026-09-15T02:00:00"}
        plan["operation"]["estimated_min"] = 90
        plan["rollback"]["duration_min"] = 30
        plan["verification"]["duration_min"] = 20
        report = review(plan)
        self.assertEqual(report.derived["total_recovery_min"], 140)
        self.assertEqual(report.derived["headroom_min"], -80)
        self.assertIn("C3-004", [f.rule.id for f in report.findings])

    def test_blast_radius_mismatch_detected(self):
        """申报单实例、实际跨可用区 -> 必须判定影响范围虚报。"""
        plan = base_plan()
        plan["targets"] = [
            {"name": "n1", "kind": "database", "criticality": "P2",
             "role": "replica", "region": "cn-south-1a"},
            {"name": "n2", "kind": "database", "criticality": "P2",
             "role": "replica", "region": "cn-south-1b"},
        ]
        ctx, _ = build_context(plan, load_calendar(DEFAULT_RULES_DIR))
        self.assertTrue(ctx["targets"]["cross_az"])
        self.assertTrue(ctx["blast"]["mismatch"])
        report = review(plan)
        self.assertIn("C4-001", [f.rule.id for f in report.findings])

    def test_missing_fields_reported(self):
        """字段缺失必须被显式列出，而不是被当作"条件不成立"静默吞掉。"""
        report = review({"meta": {"id": "CHG-X"}})
        self.assertIn("meta.title", report.missing)
        self.assertIn("window.start", report.missing)
        self.assertIn("targets", report.missing)

    def test_period_end_detection(self):
        plan = base_plan()
        plan["window"] = {"start": "2026-09-30T22:00:00", "end": "2026-10-01T02:00:00"}
        ctx, _ = build_context(plan, load_calendar(DEFAULT_RULES_DIR))
        self.assertTrue(ctx["window"]["crosses_period_end"])


class TestSerialization(unittest.TestCase):
    def test_to_dict_shape_is_stable(self):
        """JSON 输出是下游集成（MCP / 工单系统）的契约，结构不能漂移。"""
        report = review(base_plan())
        d = report.to_dict()
        for key in ("change", "verdict", "dimension_scores", "derived",
                    "missing_fields", "findings", "stats"):
            self.assertIn(key, d)
        for key in ("gate", "gate_label", "score", "redline_hit", "action"):
            self.assertIn(key, d["verdict"])

    def test_report_is_json_serializable(self):
        import json

        report = review(base_plan())
        json.dumps(report.to_dict(), ensure_ascii=False)  # 不抛异常即通过


if __name__ == "__main__":
    unittest.main(verbosity=2)
