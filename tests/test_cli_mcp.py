"""CLI 与 MCP 接口测试。

这两个是 GoNoGo 对外暴露的两个边界：
  · CLI 的**退出码**会被 CI/CD 流水线当门禁用，错一个数字就会放行不该放行的变更。
  · MCP 的**协议响应**会被 Agent 消费，结构错误会让 Agent 拿到空结果还以为通过了。
"""

from __future__ import annotations

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from gonogo import mcp_server
from gonogo.cli import EXTRACT_PROMPT, main

ROOT = Path(__file__).resolve().parent.parent
EXAMPLES = ROOT / "examples"

# 示例文件 -> 期望退出码（同时验证门禁映射）
EXPECTED_EXIT = {
    "01-clean-approve.yaml": 0,
    "02-moderate-review.yaml": 3,
    "03-blocked-redline.yaml": 5,
}


def _run(argv: list[str]) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = main(argv)
    return code, out.getvalue(), err.getvalue()


class TestCli(unittest.TestCase):
    def test_examples_exist(self):
        for name in EXPECTED_EXIT:
            self.assertTrue((EXAMPLES / name).is_file(), f"缺少示例 {name}")

    def test_exit_codes_match_gate(self):
        """退出码是流水线门禁的契约：0 放行 / 3 评审 / 4 升级 / 5 拒绝。"""
        for name, want in EXPECTED_EXIT.items():
            with self.subTest(plan=name):
                code, _, _ = _run(["review", str(EXAMPLES / name)])
                self.assertEqual(code, want)

    def test_review_prints_markdown_by_default(self):
        code, out, _ = _run(["review", str(EXAMPLES / "01-clean-approve.yaml")])
        self.assertEqual(code, 0)
        self.assertIn("变更预审报告", out)
        self.assertIn("常规审批", out)

    def test_review_json_is_valid_json(self):
        _, out, _ = _run(["review", str(EXAMPLES / "02-moderate-review.yaml"), "-f", "json"])
        doc = json.loads(out)
        self.assertIn("verdict", doc)
        self.assertEqual(doc["verdict"]["gate"], "REVIEW")

    def test_review_html_contains_no_unrendered_placeholders(self):
        _, out, _ = _run(["review", str(EXAMPLES / "03-blocked-redline.yaml"), "-f", "html"])
        self.assertIn("<html", out.lower())
        self.assertNotIn("{score}", out)
        self.assertNotIn("None", out)

    def test_review_writes_output_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "nested" / "r.html"
            code, _, _ = _run(["review", str(EXAMPLES / "01-clean-approve.yaml"),
                               "-f", "html", "-o", str(target)])
            self.assertEqual(code, 0)
            self.assertTrue(target.is_file())
            self.assertIn("变更预审报告", target.read_text(encoding="utf-8"))

    def test_missing_plan_returns_2_not_crash(self):
        code, _, err = _run(["review", "does-not-exist.yaml"])
        self.assertEqual(code, 2)
        self.assertIn("找不到", err)

    def test_rules_command(self):
        code, out, _ = _run(["rules"])
        self.assertEqual(code, 0)
        self.assertIn("规则集版本", out)

    def test_rules_command_json(self):
        code, out, _ = _run(["rules", "--json"])
        self.assertEqual(code, 0)
        doc = json.loads(out)
        self.assertGreater(doc["total"], 0)
        self.assertIn("packs", doc)

    def test_prompt_forbids_llm_from_grading(self):
        """提示词必须显式禁止模型判断风险等级 —— 这是本项目最重要的设计约束。"""
        self.assertIn("不得判断风险等级", EXTRACT_PROMPT)
        code, out, _ = _run(["prompt"])
        self.assertEqual(code, 0)
        self.assertIn("不得判断风险等级", out)
        self.assertNotIn("{PLAN_TEXT}", out)

    def test_demo_generates_reports(self):
        with tempfile.TemporaryDirectory() as tmp:
            code, out, _ = _run(["demo", "--examples", str(EXAMPLES), "--out", tmp])
            self.assertEqual(code, 0)
            produced = sorted(p.name for p in Path(tmp).glob("*"))
            self.assertEqual(len(produced), len(EXPECTED_EXIT) * 2)  # 每个方案 md + html
            self.assertTrue(any(p.endswith(".html") for p in produced))


class TestMcpProtocol(unittest.TestCase):
    def test_initialize(self):
        resp = mcp_server.handle({"jsonrpc": "2.0", "id": 1, "method": "initialize"})
        self.assertEqual(resp["id"], 1)
        self.assertEqual(resp["result"]["serverInfo"]["name"], "gonogo")
        self.assertIn("tools", resp["result"]["capabilities"])

    def test_notification_returns_none(self):
        self.assertIsNone(mcp_server.handle(
            {"jsonrpc": "2.0", "method": "notifications/initialized"}))

    def test_tools_list(self):
        resp = mcp_server.handle({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
        names = {t["name"] for t in resp["result"]["tools"]}
        self.assertEqual(names, {"gonogo_review", "gonogo_list_rules",
                                 "gonogo_freeze_check", "gonogo_extraction_prompt"})
        for t in resp["result"]["tools"]:
            self.assertIn("inputSchema", t)
            self.assertTrue(t["description"])

    def test_unknown_method_returns_jsonrpc_error(self):
        resp = mcp_server.handle({"jsonrpc": "2.0", "id": 3, "method": "nope/nope"})
        self.assertEqual(resp["error"]["code"], -32601)

    def test_review_tool_from_yaml_text(self):
        resp = mcp_server.handle({
            "jsonrpc": "2.0", "id": 4, "method": "tools/call",
            "params": {"name": "gonogo_review", "arguments": {
                "plan_yaml": (EXAMPLES / "01-clean-approve.yaml").read_text(encoding="utf-8")}},
        })
        payload = json.loads(resp["result"]["content"][0]["text"])
        self.assertEqual(payload["verdict"]["gate"], "APPROVE")
        self.assertEqual(payload["verdict"]["score"], 0)

    def test_review_tool_from_plan_object(self):
        """直接传结构化对象也必须可用（Agent 通常已把方案抽成 JSON）。"""
        plan = {
            "meta": {"id": "CHG-MCP-1", "title": "对象入参", "implementer": "a",
                     "reviewer": "b", "change_record_id": "CHG-MCP-1"},
            "window": {"start": "2026-09-15T01:00:00", "end": "2026-09-15T04:00:00"},
            "targets": [{"name": "n1", "kind": "database", "criticality": "P2",
                         "role": "replica", "region": "cn-south-1a"}],
            "operation": {"steps": ["a", "b"], "estimated_min": 30,
                          "data_snapshot": True},
            "verification": {"method": "automated", "quantifiable": True,
                             "duration_min": 10},
            "rollback": {"available": True, "automated": True, "duration_min": 10,
                         "trigger": "错误率 >1% 回退"},
        }
        resp = mcp_server.handle({
            "jsonrpc": "2.0", "id": 4, "method": "tools/call",
            "params": {"name": "gonogo_review", "arguments": {"plan": plan}},
        })
        payload = json.loads(resp["result"]["content"][0]["text"])
        self.assertFalse(payload["verdict"]["redline_hit"])
        self.assertIn(payload["verdict"]["gate"], ("APPROVE", "REVIEW", "ESCALATE"))

    def test_review_tool_prefers_plan_over_yaml(self):
        """两个参数同时给时，结构化 plan 优先。"""
        resp = mcp_server.handle({
            "jsonrpc": "2.0", "id": 4, "method": "tools/call",
            "params": {"name": "gonogo_review", "arguments": {
                "plan": {"meta": {"id": "CHG-PRIORITY", "title": "优先"}},
                "plan_yaml": "this: is: not: valid",
            }},
        })
        payload = json.loads(resp["result"]["content"][0]["text"])
        self.assertEqual(payload["change"]["id"], "CHG-PRIORITY")

    def test_review_tool_on_blocked_plan(self):
        resp = mcp_server.handle({
            "jsonrpc": "2.0", "id": 5, "method": "tools/call",
            "params": {"name": "gonogo_review", "arguments": {
                "plan_yaml": (EXAMPLES / "03-blocked-redline.yaml").read_text(encoding="utf-8")}},
        })
        payload = json.loads(resp["result"]["content"][0]["text"])
        self.assertEqual(payload["verdict"]["gate"], "BLOCK")
        self.assertTrue(payload["verdict"]["redline_hit"])

    def test_review_tool_requires_a_plan(self):
        """不传方案必须报错，不能返回一个"看起来通过"的空报告。"""
        resp = mcp_server.handle({
            "jsonrpc": "2.0", "id": 6, "method": "tools/call",
            "params": {"name": "gonogo_review", "arguments": {}},
        })
        self.assertTrue(resp["result"].get("isError"))
        self.assertIn("必须提供", resp["result"]["content"][0]["text"])

    def test_unknown_tool_is_error(self):
        resp = mcp_server.handle({
            "jsonrpc": "2.0", "id": 7, "method": "tools/call",
            "params": {"name": "no_such_tool", "arguments": {}},
        })
        self.assertTrue(resp["result"].get("isError"))

    def test_freeze_check_hard_period(self):
        resp = mcp_server.handle({
            "jsonrpc": "2.0", "id": 8, "method": "tools/call",
            "params": {"name": "gonogo_freeze_check",
                       "arguments": {"start": "2026-10-02T01:00:00",
                                     "end": "2026-10-02T04:00:00"}},
        })
        payload = json.loads(resp["result"]["content"][0]["text"])
        self.assertEqual(payload["freeze_level"], "hard")
        self.assertTrue(payload["advisory"])

    def test_freeze_check_clear_period(self):
        resp = mcp_server.handle({
            "jsonrpc": "2.0", "id": 9, "method": "tools/call",
            "params": {"name": "gonogo_freeze_check",
                       "arguments": {"start": "2026-09-15T01:00:00",
                                     "end": "2026-09-15T04:00:00"}},
        })
        payload = json.loads(resp["result"]["content"][0]["text"])
        self.assertEqual(payload["freeze_level"], "none")

    def test_list_rules_tool(self):
        resp = mcp_server.handle({
            "jsonrpc": "2.0", "id": 10, "method": "tools/call",
            "params": {"name": "gonogo_list_rules", "arguments": {}},
        })
        payload = json.loads(resp["result"]["content"][0]["text"])
        self.assertGreater(payload["total"], 0)
        self.assertTrue(any(r["redline"] for r in payload["rules"]))

    def test_server_is_read_only(self):
        """服务器不得写文件：调用后工作目录内容应保持不变。"""
        cwd = Path.cwd()
        before = sorted(p.name for p in cwd.iterdir())
        mcp_server.handle({"jsonrpc": "2.0", "id": 11, "method": "tools/call",
                           "params": {"name": "gonogo_list_rules", "arguments": {}}})
        after = sorted(p.name for p in Path.cwd().iterdir())
        self.assertEqual(before, after)


if __name__ == "__main__":
    unittest.main(verbosity=2)
