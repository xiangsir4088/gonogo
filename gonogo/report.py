"""报告渲染：Markdown / JSON / HTML。"""

from __future__ import annotations

import html
import json
from typing import Any

from .models import DIMENSION_LABEL, SEVERITY_LABEL, Report

__all__ = ["render_json", "render_markdown", "render_html"]

_GATE_COLOR = {
    "APPROVE": ("#3B6D11", "#EAF3DE", "#C0DD97"),
    "REVIEW": ("#185FA5", "#E6F1FB", "#B5D4F4"),
    "ESCALATE": ("#854F0B", "#FAEEDA", "#FAC775"),
    "BLOCK": ("#A32D2D", "#FCEBEB", "#F09595"),
}

_SEVERITY_COLOR = {
    "critical": ("#A32D2D", "#FCEBEB"),
    "high": ("#854F0B", "#FAEEDA"),
    "medium": ("#185FA5", "#E6F1FB"),
    "low": ("#5F5E5A", "#F1EFE8"),
}


def render_json(report: Report, indent: int = 2) -> str:
    return json.dumps(report.to_dict(), ensure_ascii=False, indent=indent)


def render_markdown(report: Report) -> str:
    d = report.to_dict()
    change, verdict = d["change"], d["verdict"]
    lines: list[str] = []

    lines.append(f"# 变更预审报告 · {change.get('id') or '未编号'}")
    lines.append("")
    lines.append(f"**变更标题**：{change.get('title') or '—'}")
    lines.append(f"**变更类型**：{'紧急变更' if change.get('type') == 'emergency' else '计划性变更'}")
    lines.append(f"**规则集版本**：{d['stats']['ruleset_version']}（评估 {d['stats']['rules_evaluated']} 条，命中 {d['stats']['rules_hit']} 条）")
    lines.append("")
    lines.append("## 结论")
    lines.append("")
    lines.append(f"> ### {verdict['gate_label']}")
    lines.append(f"> ")
    lines.append(f"> **风险分 {verdict['score']} / 100**" + ("　·　**命中禁飞项**" if verdict["redline_hit"] else ""))
    lines.append(f"> ")
    lines.append(f"> {verdict['action']}")
    lines.append("")
    lines.append("| 维度 | 扣分 |")
    lines.append("|---|---|")
    if report.dimension_scores:
        for dim, sc in report.dimension_scores.items():
            lines.append(f"| {DIMENSION_LABEL.get(dim, dim)} | {sc} |")
    else:
        lines.append("| 无 | 0 |")
    lines.append("")
    lines.append("| 关键推演 | 数值 |")
    lines.append("|---|---|")
    for label, key in (
        ("申报窗口时长", "window_minutes"),
        ("作业+回滚+验证总耗时", "total_recovery_min"),
        ("窗口恢复余量", "headroom_min"),
        ("封网期命中", "freeze_level"),
        ("作业目标数", "targets_count"),
        ("申报影响范围", "declared_scope"),
    ):
        value = report.derived.get(key)
        if key == "freeze_level":
            value = {"none": "未命中", "soft": "软封网", "hard": "硬封网"}.get(value, value)
            if report.derived.get("freeze_name"):
                value = f"{value}（{report.derived['freeze_name']}）"
        elif key in ("window_minutes", "total_recovery_min", "headroom_min") and value is not None:
            value = f"{value} 分钟"
        lines.append(f"| {label} | {value if value is not None else '—'} |")
    lines.append("")

    if report.missing:
        lines.append("## 待补充信息")
        lines.append("")
        for m in report.missing:
            lines.append(f"- `{m}`")
        lines.append("")

    lines.append(f"## 命中明细（{len(report.findings)} 条）")
    lines.append("")
    if not report.findings:
        lines.append("未命中任何规则。")
        lines.append("")
    for f in report.findings:
        tag = "🚫 禁飞项" if f.rule.redline else SEVERITY_LABEL.get(f.rule.severity, f.rule.severity)
        lines.append(f"### {f.rule.id} · {f.rule.title}")
        lines.append("")
        lines.append(f"- **维度**：{DIMENSION_LABEL.get(f.rule.dimension, f.rule.dimension)}　**扣分**：{f.rule.score}　**等级**：{tag}")
        lines.append(f"- **证据**：{f.evidence}")
        if f.rule.why:
            lines.append(f"- **为什么算风险**：{f.rule.why}")
        if f.rule.fix:
            lines.append(f"- **整改建议**：{f.rule.fix}")
        lines.append("")

    lines.append("---")
    lines.append("")
    lines.append("本报告由 GoNoGo 规则引擎生成，用于变更评审的决策支持，不替代变更委员会的审批判断。")
    lines.append("所有定级均由确定性规则给出，可复现、可审计、可申诉。")
    return "\n".join(lines)


def _esc(value: Any) -> str:
    return html.escape("" if value is None else str(value))


def render_html(report: Report, title: str | None = None) -> str:
    d = report.to_dict()
    change, verdict = d["change"], d["verdict"]
    fg, bg, border = _GATE_COLOR.get(report.gate, _GATE_COLOR["REVIEW"])
    page_title = title or f"变更预审报告 · {change.get('id') or '未编号'}"

    rows = []
    for label, key in (
        ("申报窗口时长", "window_minutes"),
        ("作业 + 回滚 + 验证总耗时", "total_recovery_min"),
        ("窗口恢复余量", "headroom_min"),
        ("封网期命中", "freeze_level"),
        ("作业目标数", "targets_count"),
        ("申报影响范围", "declared_scope"),
    ):
        value = report.derived.get(key)
        cls = ""
        if key == "freeze_level":
            value = {"none": "未命中", "soft": "软封网", "hard": "硬封网"}.get(value, value)
            if report.derived.get("freeze_name"):
                value = f"{value}（{report.derived['freeze_name']}）"
            if report.derived.get(key) == "hard":
                cls = "warn"
        elif key in ("window_minutes", "total_recovery_min", "headroom_min") and value is not None:
            value = f"{value} 分钟"
            if key == "headroom_min" and isinstance(report.derived.get(key), int) and report.derived[key] < 30:
                cls = "warn"
        rows.append(
            f'<tr><td class="k">{_esc(label)}</td><td class="v {cls}">{_esc(value if value is not None else "—")}</td></tr>'
        )

    dims = []
    max_dim = max(report.dimension_scores.values()) if report.dimension_scores else 1
    for dim, sc in report.dimension_scores.items():
        pct = round(sc / max_dim * 100)
        dims.append(
            '<div class="dim">'
            f'<div class="dim-head"><span>{_esc(DIMENSION_LABEL.get(dim, dim))}</span><span class="dim-sc">{sc}</span></div>'
            f'<div class="bar"><i style="width:{pct}%"></i></div>'
            "</div>"
        )
    if not dims:
        dims.append('<p class="muted">未命中任何维度扣分。</p>')

    cards = []
    for f in report.findings:
        sfg, sbg = _SEVERITY_COLOR.get(f.rule.severity, _SEVERITY_COLOR["medium"])
        badge = (
            f'<span class="badge redline">禁飞项</span>' if f.rule.redline
            else f'<span class="badge" style="color:{sfg};background:{sbg}">{_esc(SEVERITY_LABEL.get(f.rule.severity, f.rule.severity))}</span>'
        )
        cards.append(
            f'<article class="finding{" redline" if f.rule.redline else ""}">'
            f'<header><code>{_esc(f.rule.id)}</code><h3>{_esc(f.rule.title)}</h3>'
            f'<div class="meta">{badge}<span class="dim-tag">{_esc(DIMENSION_LABEL.get(f.rule.dimension, f.rule.dimension))}</span>'
            f'<span class="score">+{f.rule.score}</span></div></header>'
            f'<p class="evidence"><b>证据</b>{_esc(f.evidence)}</p>'
            + (f'<p><b>为什么算风险</b>{_esc(f.rule.why)}</p>' if f.rule.why else "")
            + (f'<p class="fix"><b>整改建议</b>{_esc(f.rule.fix)}</p>' if f.rule.fix else "")
            + "</article>"
        )
    if not cards:
        cards.append('<p class="muted">未命中任何规则。该方案在规则集覆盖范围内未发现风险项。</p>')

    missing_html = ""
    if report.missing:
        items = "".join(f"<code>{_esc(m)}</code>" for m in report.missing)
        missing_html = f'<section><h2>待补充信息</h2><div class="missing">{items}</div></section>'

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{_esc(page_title)}</title>
<style>
  :root {{
    --ink:#2C2C2A; --muted:#888780; --line:#E4E2DA; --surface:#FFFFFF; --page:#F7F6F2;
  }}
  * {{ box-sizing:border-box; }}
  body {{ margin:0; background:var(--page); color:var(--ink);
    font:14px/1.7 -apple-system,"Segoe UI","PingFang SC","Microsoft YaHei",sans-serif; }}
  .wrap {{ max-width:880px; margin:0 auto; padding:40px 24px 64px; }}
  .doc {{ background:var(--surface); border:1px solid var(--line); border-radius:14px; overflow:hidden; }}
  .doc-head {{ padding:28px 32px; border-bottom:1px solid var(--line); }}
  .eyebrow {{ font-size:12px; letter-spacing:.08em; color:var(--muted); text-transform:uppercase; }}
  h1 {{ font-size:21px; font-weight:600; margin:6px 0 10px; line-height:1.4; }}
  .head-meta {{ display:flex; flex-wrap:wrap; gap:6px 18px; font-size:12px; color:var(--muted); }}
  .verdict {{ padding:28px 32px; background:{bg}; border-bottom:1px solid {border}; }}
  .verdict-top {{ display:flex; align-items:baseline; gap:14px; flex-wrap:wrap; }}
  .verdict-label {{ font-size:24px; font-weight:600; color:{fg}; }}
  .verdict-score {{ font-size:13px; color:{fg}; opacity:.85; }}
  .verdict-action {{ margin:12px 0 0; font-size:13.5px; color:{fg}; max-width:70ch; }}
  section {{ padding:24px 32px; border-bottom:1px solid var(--line); }}
  section:last-of-type {{ border-bottom:0; }}
  h2 {{ font-size:13px; font-weight:600; letter-spacing:.04em; color:var(--muted);
    text-transform:uppercase; margin:0 0 16px; }}
  .cols {{ display:grid; grid-template-columns:1fr 1fr; gap:28px; }}
  table {{ width:100%; border-collapse:collapse; font-size:13px; }}
  td {{ padding:7px 0; border-bottom:1px dashed var(--line); vertical-align:top; }}
  tr:last-child td {{ border-bottom:0; }}
  td.k {{ color:var(--muted); width:58%; }}
  td.v {{ text-align:right; font-variant-numeric:tabular-nums; font-weight:500; }}
  td.v.warn {{ color:#A32D2D; }}
  .dim {{ margin-bottom:14px; }}
  .dim-head {{ display:flex; justify-content:space-between; font-size:12.5px; margin-bottom:5px; }}
  .dim-sc {{ color:var(--muted); font-variant-numeric:tabular-nums; }}
  .bar {{ height:6px; background:#EDEBE4; border-radius:3px; overflow:hidden; }}
  .bar i {{ display:block; height:100%; background:#534AB7; border-radius:3px; }}
  .finding {{ border:1px solid var(--line); border-radius:10px; padding:16px 18px; margin-bottom:12px; }}
  .finding.redline {{ border-color:#F09595; background:#FFFBFB; }}
  .finding header {{ display:flex; flex-wrap:wrap; align-items:center; gap:10px; margin-bottom:10px; }}
  .finding h3 {{ font-size:14px; font-weight:600; margin:0; flex:1 1 auto; }}
  .finding code {{ font-size:11.5px; color:var(--muted); background:#F1EFE8; padding:2px 7px; border-radius:5px; }}
  .badge {{ font-size:11.5px; padding:2px 8px; border-radius:5px; }}
  .badge.redline {{ color:#A32D2D; background:#FCEBEB; }}
  .dim-tag {{ font-size:11.5px; color:var(--muted); }}
  .score {{ margin-left:auto; font-size:13px; font-weight:600; font-variant-numeric:tabular-nums; color:#534AB7; }}
  .finding p {{ margin:8px 0 0; font-size:13px; color:#444441; }}
  .finding p b {{ display:block; font-size:11.5px; color:var(--muted); font-weight:500; margin-bottom:2px; }}
  .finding p.evidence {{ font-family:ui-monospace,Consolas,monospace; font-size:12.5px; color:#2C2C2A; }}
  .finding p.fix {{ background:#F5F4EF; border-radius:8px; padding:10px 12px; }}
  .missing {{ display:flex; flex-wrap:wrap; gap:8px; }}
  .missing code {{ font-size:12px; background:#F1EFE8; padding:4px 9px; border-radius:6px; color:#5F5E5A; }}
  .muted {{ color:var(--muted); font-size:13px; margin:0; }}
  footer {{ padding:20px 32px; background:#FAF9F5; font-size:12px; color:var(--muted); line-height:1.8; }}
  @media (max-width:720px) {{ .cols {{ grid-template-columns:1fr; gap:20px; }} .wrap {{ padding:20px 12px 40px; }} }}
  @media print {{ body {{ background:#fff; }} .doc {{ border:0; }} .wrap {{ padding:0; max-width:none; }} }}
</style>
</head>
<body>
<div class="wrap">
  <div class="doc">
    <div class="doc-head">
      <div class="eyebrow">GoNoGo · 变更起飞前检查单</div>
      <h1>{_esc(change.get("title") or "未命名变更")}</h1>
      <div class="head-meta">
        <span>变更单 {_esc(change.get("id") or "—")}</span>
        <span>{_esc("紧急变更" if change.get("type") == "emergency" else "计划性变更")}</span>
        <span>规则集 v{_esc(d["stats"]["ruleset_version"])}</span>
        <span>评估 {d["stats"]["rules_evaluated"]} 条规则 · 命中 {d["stats"]["rules_hit"]} 条</span>
      </div>
    </div>

    <div class="verdict">
      <div class="verdict-top">
        <span class="verdict-label">{_esc(verdict["gate_label"])}</span>
        <span class="verdict-score">风险分 {verdict["score"]} / 100{"　·　命中禁飞项" if verdict["redline_hit"] else ""}</span>
      </div>
      <p class="verdict-action">{_esc(verdict["action"])}</p>
    </div>

    <section>
      <h2>关键推演</h2>
      <div class="cols">
        <table>{"".join(rows)}</table>
        <div>{"".join(dims)}</div>
      </div>
    </section>

    {missing_html}

    <section>
      <h2>命中明细（{len(report.findings)} 条）</h2>
      {"".join(cards)}
    </section>

    <footer>
      本报告由 GoNoGo 规则引擎生成，用于变更评审的决策支持，不替代变更委员会的审批判断。
      所有定级均由确定性规则给出，可复现、可审计、可申诉；语言模型仅参与字段抽取与原因解释，不参与定级。
    </footer>
  </div>
</div>
</body>
</html>
"""
