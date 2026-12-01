"""条件 DSL 的单元测试。

这一层是规则库的地基：如果 DSL 求值有偏差，上面所有规则都会静默地判错，
而报告仍然会正常生成 —— 这是最危险的一类 bug。
"""

from __future__ import annotations

import unittest

from gonogo.rules import RuleLoadError, describe, evaluate


class TestLeafOperators(unittest.TestCase):
    def test_eq_ne(self):
        ctx = {"a": 1, "b": "x"}
        self.assertTrue(evaluate(ctx, {"field": "a", "eq": 1})[0])
        self.assertFalse(evaluate(ctx, {"field": "a", "eq": 2})[0])
        self.assertTrue(evaluate(ctx, {"field": "b", "ne": "y"})[0])

    def test_numeric_comparison(self):
        ctx = {"n": 5}
        for op, val, want in [
            ("gt", 4, True), ("gt", 5, False),
            ("gte", 5, True), ("lt", 6, True),
            ("lte", 5, True), ("lt", 5, False),
        ]:
            with self.subTest(op=op, val=val):
                self.assertIs(evaluate(ctx, {"field": "n", op: val})[0], want)

    def test_numeric_comparison_on_nonnumeric_is_false(self):
        """字符串和数字比较不能抛异常，也不能误判为真。"""
        self.assertFalse(evaluate({"n": "abc"}, {"field": "n", "gt": 1})[0])
        self.assertFalse(evaluate({"n": None}, {"field": "n", "gt": 1})[0])

    def test_in_not_in(self):
        ctx = {"c": "P0"}
        self.assertTrue(evaluate(ctx, {"field": "c", "in": ["P0", "P1"]})[0])
        self.assertFalse(evaluate(ctx, {"field": "c", "not_in": ["P0", "P1"]})[0])

    def test_contains(self):
        ctx = {"lst": [1, 2, 3], "s": "abcdef"}
        self.assertTrue(evaluate(ctx, {"field": "lst", "contains": 2})[0])
        self.assertTrue(evaluate(ctx, {"field": "s", "contains": "cd"})[0])
        self.assertFalse(evaluate(ctx, {"field": "lst", "contains": 9})[0])
        self.assertTrue(evaluate(ctx, {"field": "lst", "not_contains": 9})[0])

    def test_empty_not_empty(self):
        ctx = {"e": "", "l": [], "v": "x", "n": None}
        self.assertTrue(evaluate(ctx, {"field": "e", "empty": True})[0])
        self.assertTrue(evaluate(ctx, {"field": "l", "empty": True})[0])
        self.assertTrue(evaluate(ctx, {"field": "n", "empty": True})[0])
        self.assertTrue(evaluate(ctx, {"field": "v", "not_empty": True})[0])

    def test_missing_field_is_empty_not_crash(self):
        """字段缺失必须等价于空，而不是抛异常。"""
        self.assertTrue(evaluate({}, {"field": "nope.deep", "empty": True})[0])
        self.assertFalse(evaluate({}, {"field": "nope.deep", "not_empty": True})[0])
        self.assertFalse(evaluate({}, {"field": "nope.deep", "eq": 1})[0])

    def test_truthy_falsy(self):
        ctx = {"t": True, "f": False, "z": 0}
        self.assertTrue(evaluate(ctx, {"field": "t", "truthy": True})[0])
        self.assertTrue(evaluate(ctx, {"field": "f", "falsy": True})[0])
        self.assertTrue(evaluate(ctx, {"field": "z", "falsy": True})[0])
        self.assertTrue(evaluate({}, {"field": "gone", "falsy": True})[0])

    def test_regex(self):
        ctx = {"t": "CHG-2026-0915-0107"}
        self.assertTrue(evaluate(ctx, {"field": "t", "regex": r"^CHG-\d{4}"})[0])
        self.assertFalse(evaluate(ctx, {"field": "t", "regex": r"^INC-"})[0])

    def test_bad_regex_is_false_not_crash(self):
        self.assertFalse(evaluate({"t": "x"}, {"field": "t", "regex": "([unclosed"})[0])


class TestCombinators(unittest.TestCase):
    def test_all_requires_every_child(self):
        ctx = {"a": 1, "b": 2}
        cond = {"all": [{"field": "a", "eq": 1}, {"field": "b", "eq": 2}]}
        self.assertTrue(evaluate(ctx, cond)[0])
        cond2 = {"all": [{"field": "a", "eq": 1}, {"field": "b", "eq": 9}]}
        self.assertFalse(evaluate(ctx, cond2)[0])

    def test_any_needs_one_child(self):
        ctx = {"a": 1, "b": 2}
        self.assertTrue(evaluate(ctx, {"any": [{"field": "a", "eq": 9}, {"field": "b", "eq": 2}]})[0])
        self.assertFalse(evaluate(ctx, {"any": [{"field": "a", "eq": 9}, {"field": "b", "eq": 9}]})[0])

    def test_not_inverts(self):
        ctx = {"a": 1}
        self.assertTrue(evaluate(ctx, {"not": {"field": "a", "eq": 2}})[0])
        self.assertFalse(evaluate(ctx, {"not": {"field": "a", "eq": 1}})[0])

    def test_nested(self):
        ctx = {"a": 1, "b": 2, "c": 3}
        cond = {"all": [
            {"any": [{"field": "a", "eq": 1}, {"field": "b", "eq": 99}]},
            {"not": {"field": "c", "eq": 99}},
        ]}
        self.assertTrue(evaluate(ctx, cond)[0])

    def test_empty_condition_never_hits(self):
        """空条件不能命中 —— 否则一条写漏 when 的规则会命中所有变更。"""
        self.assertFalse(evaluate({"a": 1}, {})[0])


class TestEvidenceAndDescribe(unittest.TestCase):
    def test_all_collects_evidence_from_every_child(self):
        ok, ev = evaluate({"a": 1, "b": 2}, {"all": [
            {"field": "a", "eq": 1}, {"field": "b", "eq": 2},
        ]})
        self.assertTrue(ok)
        self.assertEqual(len(ev), 2)
        self.assertTrue(any("a" in e for e in ev))

    def test_failed_all_returns_no_evidence(self):
        ok, ev = evaluate({"a": 1}, {"all": [{"field": "a", "eq": 9}]})
        self.assertFalse(ok)
        self.assertEqual(ev, [])

    def test_describe_renders_human_readable(self):
        text = describe({"all": [
            {"field": "operation.irreversible", "eq": True},
            {"field": "rollback.available", "eq": False},
        ]})
        self.assertIn("operation.irreversible", text)
        self.assertIn("rollback.available", text)
        self.assertIn("且", text)

    def test_describe_not(self):
        self.assertIn("不满足", describe({"not": {"field": "a", "eq": 1}}))


class TestMalformedCondition(unittest.TestCase):
    def test_operator_less_condition_raises(self):
        """既无组合器也无算子的条件必须报错，不能静默通过。"""
        with self.assertRaises(RuleLoadError):
            evaluate({"a": 1}, {"field": "a"})


if __name__ == "__main__":
    unittest.main(verbosity=2)
