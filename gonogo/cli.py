"""GoNoGo 命令行入口。

    python -m gonogo review examples/change-risky.yaml
    python -m gonogo review examples/change-risky.yaml --format html -o out/report.html
    python -m gonogo rules
    python -m gonogo prompt
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from .engine import DEFAULT_RULES_DIR, build_context, review
from .models import DIMENSION_LABEL, GATE_LABEL
from .report import render_html, render_json, render_markdown
from .rules import load_calendar, load_rule_packs


def _load_plan(path: Path) -> dict[str, Any]:
    text = path.read_text(encoding="utf-8")
    try:
        import yaml  # type: ignore

        doc = yaml.safe_load(text)
    except Exception:
        doc = json.loads(text)
    if not isinstance(doc, dict):
        raise SystemExit(f"[错误] {path} 不是一个变更方案对象")
    return doc


def _cmd_review(args: argparse.Namespace) -> int:
    plan_path = Path(args.plan)
    if not plan_path.is_file():
        print(f"[错误] 找不到变更方案文件: {plan_path}", file=sys.stderr)
        return 2

    report = review(_load_plan(plan_path), rules_dir=args.rules)

    if args.format == "json":
        output = render_json(report)
    elif args.format == "html":
        output = render_html(report)
    else:
        output = render_markdown(report)

    if args.out:
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(output, encoding="utf-8")
        print(f"已输出: {out_path}")
    else:
        print(output)

    if args.format != "json":
        print(
            f"\n[结论] {GATE_LABEL.get(report.gate, report.gate)}　风险分 {report.score}/100　"
            f"命中 {len(report.findings)}/{report.rules_total} 条规则",
            file=sys.stderr,
        )

    # 退出码可用于流水线门禁：0=放行, 3=需评审, 4=需升级, 5=拒绝
    return {"APPROVE": 0, "REVIEW": 3, "ESCALATE": 4, "BLOCK": 5}[report.gate]


def _cmd_rules(args: argparse.Namespace) -> int:
    rules, version = load_rule_packs(args.rules)
    packs: dict[str, list] = {}
    for r in rules:
        packs.setdefault(r.pack, []).append(r)

    if args.json:
        print(json.dumps(
            {
                "ruleset_version": version,
                "total": len(rules),
                "packs": {
                    name: [
                        {"id": r.id, "title": r.title, "dimension": r.dimension,
                         "score": r.score, "severity": r.severity, "redline": r.redline}
                        for r in items
                    ]
                    for name, items in packs.items()
                },
            },
            ensure_ascii=False, indent=2,
        ))
        return 0

    print(f"规则集版本 {version}　共 {len(rules)} 条规则\n")
    for name, items in packs.items():
        print(f"■ {name}（{len(items)} 条）")
        for r in sorted(items, key=lambda x: x.id):
            mark = " [禁飞项]" if r.redline else ""
            dim = DIMENSION_LABEL.get(r.dimension, r.dimension)
            print(f"    {r.id}  +{r.score:<3} {r.title}{mark}　·　{dim}")
        print()

    cal = load_calendar(args.rules)
    periods = cal.get("freeze_periods", [])
    if periods:
        print(f"■ 封网日历（{len(periods)} 段）")
        for p in periods:
            print(f"    {p.get('start')} ~ {p.get('end')}　{p.get('level')}　{p.get('name')}")
    return 0


EXTRACT_PROMPT = """你是变更管理助手。你的任务只有一个：从下面的变更方案里抽取结构化字段。

严格约束：
1. 你不得判断风险等级、不得给出审批建议、不得使用"高风险""建议拒绝"这类评价性表达。
   定级由确定性规则引擎完成，你的输出会直接喂给它。
2. 只输出一个 JSON 对象，不要任何解释文字、不要 markdown 代码围栏。
3. 无法从原文确定的字段，填 null（布尔填 false，列表填 []），并在 "_uncertain" 里列出字段名。
   绝对不要猜测。

输出 JSON 结构：
{
  "meta": {"id","title","type","implementer","reviewer","change_record_id","emergency_reason"},
  "window": {"start","end","declared_start","declared_end","timezone"},
  "targets": [{"name","kind","criticality","role","region"}],
  "deps": ["下游系统名"],
  "blast": {"declared"},
  "data": {"volume_gb","is_stateful","affects_data_plane","has_consistency_check"},
  "operation": {"description","steps","irreversible","elevated_privilege",
                "privilege_justification","data_snapshot","estimated_min"},
  "verification": {"method","quantifiable","duration_min","steps"},
  "rollback": {"available","automated","duration_min","trigger"},
  "scheduling": {"concurrent_changes","backup_window_overlap",
                 "cross_team_dependency","cross_team_confirmed","team_available"},
  "_uncertain": ["无法确定的字段路径"]
}

字段取值约定：
- meta.type: normal | emergency
- targets[].criticality: P0 | P1 | P2 | P3
- targets[].role: primary | standby | replica | standalone
- targets[].kind: database | middleware | host | network | application | storage
- blast.declared: single-instance | single-service | single-az | multi-az | global
- verification.method: automated | manual | none
- 时间格式：ISO 8601，例如 2026-09-19T01:00:00

--- 变更方案原文 ---
{PLAN_TEXT}
"""


def _cmd_prompt(args: argparse.Namespace) -> int:
    text = EXTRACT_PROMPT
    if args.plan:
        plan_path = Path(args.plan)
        if not plan_path.is_file():
            print(f"[错误] 找不到文件: {plan_path}", file=sys.stderr)
            return 2
        text = text.replace("{PLAN_TEXT}", plan_path.read_text(encoding="utf-8"))
    else:
        text = text.replace("{PLAN_TEXT}", "（把你的变更方案原文粘贴到这里）")

    if args.out:
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(text, encoding="utf-8")
        print(f"已输出: {out_path}")
    else:
        print(text)
    return 0


def _cmd_demo(args: argparse.Namespace) -> int:
    ex_dir = Path(args.examples)
    plans = sorted(ex_dir.glob("*.yaml")) + sorted(ex_dir.glob("*.yml"))
    if not plans:
        print(f"[错误] {ex_dir} 下没有示例方案", file=sys.stderr)
        return 2
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)

    print(f"{'方案':<34}{'结论':<22}{'分数':>5}  命中")
    print("-" * 78)
    for p in plans:
        report = review(_load_plan(p), rules_dir=args.rules)
        html_path = out_dir / f"{p.stem}.html"
        html_path.write_text(render_html(report), encoding="utf-8")
        md_path = out_dir / f"{p.stem}.md"
        md_path.write_text(render_markdown(report), encoding="utf-8")
        name = p.stem + (p.suffix)
        print(f"{name:<34}{GATE_LABEL.get(report.gate, report.gate):<22}{report.score:>5}  "
              f"{len(report.findings)}/{report.rules_total}")
    print(f"\nHTML 报告已写入: {out_dir.resolve()}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="gonogo",
        description="GoNoGo —— 生产变更起飞前检查单。用确定性规则给变更定级，LLM 只负责抽取与解释。",
    )
    p.add_argument("--rules", default=str(DEFAULT_RULES_DIR), help="规则目录（默认内置规则集）")
    sub = p.add_subparsers(dest="command", required=True)

    r = sub.add_parser("review", help="对一份变更方案执行预审")
    r.add_argument("plan", help="变更方案文件（YAML 或 JSON）")
    r.add_argument("-f", "--format", choices=("md", "json", "html"), default="md")
    r.add_argument("-o", "--out", help="输出文件路径；不填则打印到标准输出")
    r.set_defaults(func=_cmd_review)

    lr = sub.add_parser("rules", help="列出当前规则集")
    lr.add_argument("--json", action="store_true", help="以 JSON 输出")
    lr.set_defaults(func=_cmd_rules)

    pr = sub.add_parser("prompt", help="打印用于 LLM 抽取字段的提示词（LLM 不定级）")
    pr.add_argument("plan", nargs="?", help="变更方案原文（可选）")
    pr.add_argument("-o", "--out", help="输出文件路径")
    pr.set_defaults(func=_cmd_prompt)

    dm = sub.add_parser("demo", help="对 examples/ 下所有示例批量生成报告")
    dm.add_argument("--examples", default="examples")
    dm.add_argument("--out", default="out")
    dm.set_defaults(func=_cmd_demo)

    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
