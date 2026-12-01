"""GoNoGo MCP Server（零依赖，stdio 传输）。

把变更预审能力接进任何支持 MCP 的客户端（Claude Desktop / Cursor / 自家 Agent 平台）：

    {
      "mcpServers": {
        "gonogo": {
          "command": "python",
          "args": ["-m", "gonogo.mcp_server"]
        }
      }
    }

设计约束（很重要）：
  · 只读。不连数据库、不发网络请求、不写任何文件。
  · 做工具调用前不做任何副作用动作。
  · 定级全部来自确定性规则引擎；本服务不调用任何 LLM。
"""

from __future__ import annotations

import json
import sys
from typing import Any

from .engine import DEFAULT_RULES_DIR, review
from .models import DIMENSION_LABEL, GATE_LABEL
from .rules import load_calendar, load_rule_packs

PROTOCOL_VERSION = "2024-11-05"
SERVER_INFO = {"name": "gonogo", "version": "0.1.0"}

TOOLS: list[dict[str, Any]] = [
    {
        "name": "gonogo_review",
        "description": (
            "对一份生产变更方案做风险预审，返回门禁结论（APPROVE/REVIEW/ESCALATE/BLOCK）、"
            "风险分、维度扣分与逐条整改建议。定级由确定性规则引擎完成，可复现可审计。"
            "当用户问『这个变更能不能上』『帮我看看这个变更方案的风险』时调用。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "plan": {
                    "type": "object",
                    "description": "结构化的变更方案对象，字段见 gonogo_review 的文档与 README。",
                },
                "plan_yaml": {
                    "type": "string",
                    "description": "变更方案的 YAML/JSON 文本。二选一，plan 优先。",
                },
            },
            "anyOf": [{"required": ["plan"]}, {"required": ["plan_yaml"]}],
        },
    },
    {
        "name": "gonogo_list_rules",
        "description": "列出当前规则集的所有规则（含禁飞项），用于解释某条结论是依据什么给出的。",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "gonogo_freeze_check",
        "description": (
            "检查一个时间窗口是否落在封网期内，以及是否属于业务高峰时段。"
            "当用户问『下周三凌晨能不能做变更』时调用。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "start": {"type": "string", "description": "ISO 8601，如 2026-10-02T01:00:00"},
                "end": {"type": "string", "description": "ISO 8601，如 2026-10-02T05:00:00"},
            },
            "required": ["start", "end"],
        },
    },
    {
        "name": "gonogo_extraction_prompt",
        "description": (
            "返回用于把自由文本变更方案抽取成结构化字段的提示词。"
            "注意：该提示词明确禁止模型判断风险等级——定级必须交给规则引擎。"
        ),
        "inputSchema": {"type": "object", "properties": {}},
    },
]


def _text(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, str):
        payload = json.dumps(payload, ensure_ascii=False, indent=2)
    return {"content": [{"type": "text", "text": payload}]}


def _parse_plan(args: dict[str, Any]) -> dict[str, Any]:
    plan = args.get("plan")
    if isinstance(plan, dict):
        return plan
    raw = args.get("plan_yaml")
    if not raw:
        raise ValueError("必须提供 plan 或 plan_yaml 之一")
    try:
        import yaml  # type: ignore

        doc = yaml.safe_load(raw)
    except Exception:
        doc = json.loads(raw)
    if not isinstance(doc, dict):
        raise ValueError("变更方案解析结果不是对象")
    return doc


def call_tool(name: str, args: dict[str, Any]) -> dict[str, Any]:
    if name == "gonogo_review":
        report = review(_parse_plan(args), rules_dir=DEFAULT_RULES_DIR)
        return _text(report.to_dict())

    if name == "gonogo_list_rules":
        rules, version = load_rule_packs(DEFAULT_RULES_DIR)
        return _text(
            {
                "ruleset_version": version,
                "total": len(rules),
                "rules": [
                    {
                        "id": r.id,
                        "pack": r.pack,
                        "title": r.title,
                        "dimension": DIMENSION_LABEL.get(r.dimension, r.dimension),
                        "score": r.score,
                        "severity": r.severity,
                        "redline": r.redline,
                    }
                    for r in rules
                ],
            }
        )

    if name == "gonogo_freeze_check":
        from .engine import build_context

        ctx, _ = build_context(
            {"window": {"start": args.get("start"), "end": args.get("end")}},
            load_calendar(DEFAULT_RULES_DIR),
        )
        w = ctx["window"]
        level = w.get("freeze_level", "none")
        return _text(
            {
                "freeze_level": level,
                "freeze_label": {"none": "未命中封网期", "soft": "软封网期", "hard": "硬封网期"}[level],
                "freeze_name": w.get("freeze_name") or None,
                "freeze_reason": w.get("freeze_reason") or None,
                "is_business_hours": w.get("is_business_hours"),
                "crosses_period_end": w.get("crosses_period_end"),
                "window_minutes": w.get("minutes"),
                "advisory": (
                    "硬封网期内不接受计划性生产变更，请顺延窗口或改走紧急变更流程。"
                    if level == "hard"
                    else "软封网期允许低风险变更，但需升级一级审批并补齐回滚验证记录。"
                    if level == "soft"
                    else "未命中封网期。仍需确认窗口内有余量覆盖作业+回滚+验证的总耗时。"
                ),
            }
        )

    if name == "gonogo_extraction_prompt":
        from .cli import EXTRACT_PROMPT

        return _text(EXTRACT_PROMPT.replace("{PLAN_TEXT}", "（粘贴变更方案原文）"))

    raise ValueError(f"未知工具: {name}")


def handle(request: dict[str, Any]) -> dict[str, Any] | None:
    method = request.get("method")
    rid = request.get("id")

    if method in ("notifications/initialized", "notifications/cancelled"):
        return None

    if method == "initialize":
        result: Any = {
            "protocolVersion": PROTOCOL_VERSION,
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": SERVER_INFO,
        }
    elif method == "ping":
        result = {}
    elif method == "tools/list":
        result = {"tools": TOOLS}
    elif method == "tools/call":
        params = request.get("params") or {}
        try:
            result = call_tool(params.get("name", ""), params.get("arguments") or {})
        except Exception as exc:  # 工具内部错误按 MCP 约定返回 isError
            result = {"content": [{"type": "text", "text": f"执行失败: {exc}"}], "isError": True}
    else:
        return {
            "jsonrpc": "2.0",
            "id": rid,
            "error": {"code": -32601, "message": f"Method not found: {method}"},
        }

    if rid is None:
        return None
    return {"jsonrpc": "2.0", "id": rid, "result": result}


def main() -> int:
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            request = json.loads(line)
        except json.JSONDecodeError:
            continue
        response = handle(request)
        if response is not None:
            sys.stdout.write(json.dumps(response, ensure_ascii=False) + "\n")
            sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
