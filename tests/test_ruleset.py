"""规则库体检（ruleset lint）。

规则库是这个项目的核心资产，也是最容易被社区 PR 悄悄改坏的地方。
这组测试既是"随包发布的质量门禁"，也是给贡献者的自检脚本：

    python -m unittest tests.test_ruleset

对应地，本文件里的负向用例（SyntheticRuleDir）验证的是**校验器本身是否真的有效** ——
如果这些用例失败，说明体检变成了橡皮图章。
"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from gonogo.engine import DEFAULT_RULES_DIR
from gonogo.models import DIMENSION_LABEL
from gonogo.rules import RuleLoadError, evaluate, load_calendar, load_rule_packs

# 单条规则允许的最大分值。
# 超过这个值意味着一条规则就能把方案推到接近 BLOCK，掩盖其他维度的判断。
MAX_SINGLE_RULE_SCORE = 30
# 禁飞项的最低分值（禁飞项不参与累加，但仍应体现其严重性）
MIN_REDLINE_SCORE = 60


def _write(dirpath: Path, name: str, text: str) -> None:
    (dirpath / name).write_text(text, encoding="utf-8")


class SyntheticRuleDir(unittest.TestCase):
    """在临时目录里构造畸形规则库，验证加载器会拒绝而不是放行。"""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def test_duplicate_rule_id_rejected(self):
        _write(self.dir, "a.yaml", "pack: a\nrules:\n  - id: X-1\n    title: t\n    when: {field: a, eq: 1}\n")
        _write(self.dir, "b.yaml", "pack: b\nrules:\n  - id: X-1\n    title: t2\n    when: {field: a, eq: 1}\n")
        with self.assertRaises(RuleLoadError):
            load_rule_packs(self.dir)

    def test_missing_id_rejected(self):
        _write(self.dir, "a.yaml", "pack: a\nrules:\n  - title: 没有 id\n    when: {field: a, eq: 1}\n")
        with self.assertRaises(RuleLoadError):
            load_rule_packs(self.dir)

    def test_empty_dir_rejected(self):
        with self.assertRaises(RuleLoadError):
            load_rule_packs(self.dir)

    def test_nonexistent_dir_rejected(self):
        with self.assertRaises(RuleLoadError):
            load_rule_packs(self.dir / "nope")

    def test_underscore_files_are_skipped(self):
        """以 _ 开头的文件（封网日历等）不能当规则加载。"""
        _write(self.dir, "_cal.yaml", "freeze_periods: []\n")
        _write(self.dir, "a.yaml", "pack: a\nrules:\n  - id: A-1\n    title: t\n    when: {field: a, eq: 1}\n")
        rules, _ = load_rule_packs(self.dir)
        self.assertEqual([r.id for r in rules], ["A-1"])

    def test_empty_when_rejected_at_load(self):
        """空 when 会在加载期被拒绝 —— 它本该命中所有变更或从不命中，二者都是灾难。"""
        _write(self.dir, "a.yaml", "pack: a\nrules:\n  - id: A-1\n    title: t\n    when: {}\n")
        with self.assertRaises(RuleLoadError):
            load_rule_packs(self.dir)

    def test_missing_when_rejected_at_load(self):
        _write(self.dir, "a.yaml", "pack: a\nrules:\n  - id: A-1\n    title: t\n")
        with self.assertRaises(RuleLoadError):
            load_rule_packs(self.dir)

    def test_operator_less_condition_rejected_at_load(self):
        """条件缺算子必须在**加载期**就报错，不能等到求值时才发现。"""
        _write(self.dir, "a.yaml", "pack: a\nrules:\n  - id: A-1\n    title: t\n    when: {field: a}\n")
        with self.assertRaises(RuleLoadError):
            load_rule_packs(self.dir)

    def test_multiple_operators_in_one_leaf_rejected(self):
        """一个叶子写两个算子时只有第一个生效 —— 必须拒绝这种静默歧义。"""
        _write(self.dir, "a.yaml",
               "pack: a\nrules:\n  - id: A-1\n    title: t\n"
               "    when: {field: a, empty: true, eq: 1}\n")
        with self.assertRaises(RuleLoadError):
            load_rule_packs(self.dir)

    def test_unknown_key_rejected(self):
        """拼错的算子名（例如 eqq）必须被抓住，否则规则永不命中且无人察觉。"""
        _write(self.dir, "a.yaml", "pack: a\nrules:\n  - id: A-1\n    title: t\n    when: {field: a, eqq: 1}\n")
        with self.assertRaises(RuleLoadError):
            load_rule_packs(self.dir)

    def test_empty_combinator_list_rejected(self):
        _write(self.dir, "a.yaml", "pack: a\nrules:\n  - id: A-1\n    title: t\n    when: {all: []}\n")
        with self.assertRaises(RuleLoadError):
            load_rule_packs(self.dir)

    def test_combinator_with_sibling_key_rejected(self):
        _write(self.dir, "a.yaml",
               "pack: a\nrules:\n  - id: A-1\n    title: t\n"
               "    when: {all: [{field: a, eq: 1}], field: b}\n")
        with self.assertRaises(RuleLoadError):
            load_rule_packs(self.dir)

    def test_not_without_body_rejected(self):
        _write(self.dir, "a.yaml", "pack: a\nrules:\n  - id: A-1\n    title: t\n    when: {not: {}}\n")
        with self.assertRaises(RuleLoadError):
            load_rule_packs(self.dir)

    def test_error_message_names_the_rule(self):
        """报错信息里必须带规则编号，否则规则一多就找不着是谁写错了。"""
        _write(self.dir, "a.yaml", "pack: a\nrules:\n  - id: BAD-7\n    title: t\n    when: {field: a}\n")
        with self.assertRaises(RuleLoadError) as cm:
            load_rule_packs(self.dir)
        self.assertIn("BAD-7", str(cm.exception))

    def test_json_rules_load_without_yaml(self):
        """没装 PyYAML 时，JSON 规则必须仍然可用。"""
        _write(self.dir, "a.yaml", '{"pack":"a","rules":[{"id":"A-1","title":"t","when":{"field":"a","eq":1}}]}')
        rules, version = load_rule_packs(self.dir)
        self.assertEqual(len(rules), 1)
        self.assertEqual(rules[0].id, "A-1")
        self.assertTrue(version)

    def test_yaml_absent_falls_back_to_json_with_real_yaml_installed(self):
        """强制把 PyYAML 置为不可用，验证降级路径真的存在。

        这条测试存在的理由：README 声称"零运行时依赖，无 PyYAML 时用 JSON"。
        如果这个降级路径从未被执行过，这句声称就只是一个愿望。
        在 CI 里靠 `pip uninstall PyYAML` 也能测，但那会污染整台机器的环境；
        这里用 mock 精确地把 `_yaml` 置空，影响范围只在这一个测试内。
        """
        import gonogo.rules as R

        _write(self.dir, "a.yaml", '{"pack":"a","rules":[{"id":"A-1","title":"t","when":{"field":"a","eq":1}}]}')
        original = R._yaml
        R._yaml = None
        try:
            rules, _ = load_rule_packs(self.dir)
            self.assertEqual([r.id for r in rules], ["A-1"])
            # 规则仍可正常求值
            self.assertTrue(R.evaluate({"a": 1}, rules[0].when)[0])
        finally:
            R._yaml = original

    def test_yaml_absent_rejects_real_yaml_syntax(self):
        """没有 PyYAML 时，真正的 YAML 语法（非 JSON 子集）必须报错，而不是被静默忽略。

        这条是上一条的对照：防止"降级"变成"假装能解析"。
        """
        import gonogo.rules as R

        # 块状 YAML 不是合法 JSON
        _write(self.dir, "a.yaml", "pack: a\nrules:\n  - id: A-1\n    title: t\n")
        original = R._yaml
        R._yaml = None
        try:
            with self.assertRaises(Exception):
                load_rule_packs(self.dir)
        finally:
            R._yaml = original


class TestShippedRuleset(unittest.TestCase):
    """随包规则库的质量门禁。"""

    @classmethod
    def setUpClass(cls):
        cls.rules, cls.version = load_rule_packs(DEFAULT_RULES_DIR)
        cls.calendar = load_calendar(DEFAULT_RULES_DIR)

    def test_ruleset_is_not_empty(self):
        self.assertGreaterEqual(len(self.rules), 30, "规则库过小，覆盖不足")

    def test_ids_unique(self):
        ids = [r.id for r in self.rules]
        self.assertEqual(len(ids), len(set(ids)))

    def test_every_rule_has_required_fields(self):
        for r in self.rules:
            with self.subTest(rule=r.id):
                self.assertTrue(r.id.strip())
                self.assertTrue(r.title.strip(), f"{r.id} 缺 title")
                self.assertTrue(r.why.strip(), f"{r.id} 缺 why —— 没有 why 的规则无法被申诉")
                self.assertTrue(r.fix.strip(), f"{r.id} 缺 fix —— 没有 fix 的规则只制造摩擦")
                self.assertTrue(r.when, f"{r.id} 的 when 为空，会静默失效")

    def test_dimensions_are_known(self):
        for r in self.rules:
            with self.subTest(rule=r.id):
                self.assertIn(r.dimension, DIMENSION_LABEL,
                              f"{r.id} 使用了未登记的维度 {r.dimension}")

    def test_positive_scores_within_range(self):
        for r in self.rules:
            with self.subTest(rule=r.id):
                self.assertGreater(r.score, 0, f"{r.id} 分值为 0，等于没写")
                self.assertLessEqual(r.score, 100)

    def test_non_redline_rules_cannot_alone_block(self):
        """非禁飞项单条不得达到 BLOCK 阈值（70），否则一条规则就能否定整个方案。"""
        for r in self.rules:
            if r.redline:
                continue
            with self.subTest(rule=r.id):
                self.assertLessEqual(r.score, MAX_SINGLE_RULE_SCORE,
                                     f"{r.id} 分值 {r.score} 过高，应改为禁飞项或拆分")

    def test_redlines_are_heavy_and_flagged(self):
        redlines = [r for r in self.rules if r.redline]
        self.assertTrue(redlines, "必须存在禁飞项")
        for r in redlines:
            with self.subTest(rule=r.id):
                self.assertGreaterEqual(r.score, MIN_REDLINE_SCORE)

    def test_redline_flag_only_in_dedicated_pack(self):
        """禁飞项必须集中在 redlines 包 —— 便于评审与版本管理。"""
        for r in self.rules:
            if r.redline:
                with self.subTest(rule=r.id):
                    self.assertEqual(r.pack, "redlines")

    def test_condition_trees_are_evaluable(self):
        """每条规则的 when 都必须能在空上下文上求值而不抛异常。"""
        for r in self.rules:
            with self.subTest(rule=r.id):
                ok, ev = evaluate({}, r.when)
                self.assertIsInstance(ok, bool)
                self.assertIsInstance(ev, list)

    def test_calendar_present_and_shaped(self):
        periods = self.calendar.get("freeze_periods")
        self.assertIsInstance(periods, list)
        self.assertTrue(periods, "封网日历为空，时间窗规则将失去意义")
        for p in periods:
            with self.subTest(period=p.get("name")):
                self.assertIn(p.get("level"), ("soft", "hard"))
                self.assertTrue(p.get("start"))
                self.assertTrue(p.get("end"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
