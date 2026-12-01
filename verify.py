#!/usr/bin/env python3
"""GoNoGo 一键自检 —— 本地和 CI 跑同一条命令。

    python verify.py

step 注册制（与 ghostauthor 同款）：每个检查注册为一个 step，
逐一执行、逐一打印 [ok]/[fail]，跳过谁、为什么，必须打印。
任何一步失败，最终以非零退出码结束（0 = 全部通过）。

设计约定：**不写死任何解释器路径或环境假设**。本脚本用运行它自己的
`sys.executable` 去跑子进程，因此换解释器 / 换虚拟环境都不需要改代码。
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PY = sys.executable

# 示例文件 -> 期望门禁结论 -> 期望退出码
EXPECTED = {
    "01-clean-approve.yaml": ("APPROVE", 0),
    "02-moderate-review.yaml": ("REVIEW", 3),
    "03-blocked-redline.yaml": ("BLOCK", 5),
}

_STEPS: list[tuple[str, callable]] = []
_skipped: list[str] = []
_failures: list[str] = []
_results: list[str] = []


def step(fn):
    """注册一个检查步骤。函数名即步骤名。"""
    _STEPS.append((fn.__name__.removeprefix("step_").replace("_", " "), fn))
    return fn


def _ok(msg: str) -> None:
    print(f"      \u2713 {msg}")
    _results.append("ok")


def _fail(msg: str) -> None:
    print(f"      \u2717 {msg}")
    _failures.append(msg)


def _skip(reason: str) -> None:
    print(f"      \u25cb skip: {reason}")
    _skipped.append(reason)
    _results.append("skip")


def _run(args: list[str], **kw) -> subprocess.CompletedProcess:
    return subprocess.run([PY, *args], cwd=ROOT, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", **kw)


# ---------------------------------------------------------------- 规则库

@step
def step_ruleset_load() -> None:
    """规则库能否加载，各维度分布是否正常。"""
    from collections import Counter

    try:
        from gonogo.models import DIMENSION_LABEL
        from gonogo.rules import load_rule_packs
    except Exception as exc:
        _fail(f"导入 gonogo 失败: {exc}")
        return

    try:
        rules, version = load_rule_packs(ROOT / "gonogo" / "rules")
    except Exception as exc:
        _fail(f"规则库加载失败: {exc}")
        return

    _ok(f"规则集 {version}，共 {len(rules)} 条")
    counts = Counter(r.dimension for r in rules)
    for dim, n in counts.most_common():
        redlines = sum(1 for r in rules if r.dimension == dim and r.redline)
        print(f"        {DIMENSION_LABEL.get(dim, dim):<10} {n:>2} 条"
              + (f"（含禁飞项 {redlines}）" if redlines else ""))
    if len(counts) < 2:
        _fail("维度数异常（<2），规则集可能没有正确加载")


@step
def step_redlines() -> None:
    """禁飞项必须存在——一票否决是核心语义。"""
    from gonogo.rules import load_rule_packs

    rules, _ = load_rule_packs(ROOT / "gonogo" / "rules")
    redlines = [r for r in rules if r.redline]
    if not redlines:
        _fail("规则库中没有禁飞项")
    else:
        _ok(f"禁飞项 {len(redlines)} 条：{', '.join(r.id for r in redlines)}")


@step
def step_calendar() -> None:
    """封网日历存在且非空，时间窗规则才有意义。"""
    from gonogo.rules import load_calendar

    cal = load_calendar(ROOT / "gonogo" / "rules")
    periods = cal.get("freeze_periods", [])
    if periods:
        _ok(f"封网日历 {len(periods)} 段：{', '.join(p.get('name', '?') for p in periods)}")
    else:
        _fail("封网日历为空")


# ---------------------------------------------------------------- 测试

@step
def step_unit_tests() -> None:
    proc = _run(["-m", "unittest", "discover", "-s", "tests", "-t", "."])
    tail = (proc.stderr or proc.stdout).strip().splitlines()
    summary = next((l for l in reversed(tail) if l.startswith("Ran ")), "（无输出）")
    if proc.returncode == 0:
        _ok(summary)
    else:
        _fail(f"测试失败 —— {summary}")
        for line in tail[-40:]:
            print(f"        {line}")


# ---------------------------------------------------------------- 示例与退出码契约

@step
def step_exit_codes() -> None:
    """三个示例 -> 三档结论 -> 退出码契约（0/3/5）。"""
    for name, (want_gate, want_code) in EXPECTED.items():
        path = ROOT / "examples" / name
        if not path.is_file():
            _fail(f"缺少示例 {name}")
            continue
        proc = _run(["-m", "gonogo", "review", str(path), "-f", "json"])
        if proc.returncode != want_code:
            _fail(f"{name}: 退出码 {proc.returncode}，期望 {want_code}")
            continue
        try:
            out = json.loads(proc.stdout)
        except Exception as exc:
            _fail(f"{name}: JSON 输出无法解析 -> {exc}")
            continue
        if out["verdict"]["gate"] != want_gate:
            _fail(f"{name}: 结论 {out['verdict']['gate']}，期望 {want_gate}")
        else:
            _ok(f"{name:<28} -> {want_gate:<8} 风险分 {out['verdict']['score']:>3}")


@step
def step_bad_input_exit_2() -> None:
    """输入或规则错误 -> exit 2（第五档退出码契约）。"""
    proc = _run(["-m", "gonogo", "review", str(ROOT / "examples" / "no-such-file.yaml")])
    if proc.returncode == 2:
        _ok("不存在的方案文件 -> exit 2")
    else:
        _fail(f"不存在的方案文件 -> exit {proc.returncode}，期望 2")


@step
def step_malformed_rules_rejected() -> None:
    """负向测试：畸形规则（重复 id）在加载期被拒绝而非静默放行。"""
    from gonogo.rules import RuleLoadError, load_rule_packs

    with tempfile.TemporaryDirectory() as tmp:
        dup = Path(tmp) / "dup.yaml"
        dup.write_text(
            "pack: dup-test\n"
            "version: 0.0.0\n"
            "rules:\n"
            "  - id: same-id\n"
            "    title: a\n"
            "    dimension: rollback\n"
            "    score: 1\n"
            "    severity: low\n"
            "    when: {field: x, eq: true}\n"
            "  - id: same-id\n"
            "    title: b\n"
            "    dimension: rollback\n"
            "    score: 1\n"
            "    severity: low\n"
            "    when: {field: x, eq: true}\n",
            encoding="utf-8")
        try:
            load_rule_packs(tmp)
        except RuleLoadError:
            _ok("重复规则 id -> RuleLoadError（加载期拒绝）")
            return
        except Exception as exc:
            _fail(f"重复规则 id 抛了别的异常: {exc!r}")
            return
        _fail("重复规则 id 未被拒绝（静默放行）")


# ---------------------------------------------------------------- 渲染

@step
def step_render() -> None:
    """md / json / html 三种格式都能产出且非空。"""
    with tempfile.TemporaryDirectory() as tmp:
        for fmt, ext in (("md", ".md"), ("json", ".json"), ("html", ".html")):
            out = Path(tmp) / f"r{ext}"
            proc = _run(["-m", "gonogo", "review",
                         str(ROOT / "examples" / "02-moderate-review.yaml"),
                         "-f", fmt, "-o", str(out)])
            if proc.returncode != 3:
                _fail(f"{fmt}: 渲染时退出码 {proc.returncode}，期望 3")
                continue
            if not out.is_file() or out.stat().st_size == 0:
                _fail(f"{fmt}: 输出文件为空或未生成")
                continue
            _ok(f"{fmt:<5} -> {out.stat().st_size:>6} 字节")


@step
def step_html_placeholders() -> None:
    """HTML 里不能有未渲染的占位符 —— 我们踩过的坑。"""
    proc = _run(["-m", "gonogo", "review",
                 str(ROOT / "examples" / "03-blocked-redline.yaml"), "-f", "html"])
    html = proc.stdout
    for token in ("{score}", "{gate}", "None", "Traceback"):
        if token in html:
            _fail(f"HTML 报告里出现未渲染内容: {token!r}")
            return
    _ok("HTML 无未渲染占位符")


# ---------------------------------------------------------------- MCP

@step
def step_mcp_handshake() -> None:
    """真实走 MCP stdio 协议：initialize / tools/list / tools/call。"""
    reqs = "\n".join([
        json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                    "params": {"protocolVersion": "2024-11-05", "clientInfo": {"name": "verify"}}}),
        json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}),
        json.dumps({"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                    "params": {"name": "gonogo_list_rules", "arguments": {}}}),
    ]) + "\n"
    proc = _run(["-m", "gonogo.mcp_server"], input=reqs)
    if proc.returncode != 0:
        _fail(f"MCP server 退出码 {proc.returncode}")
        for line in (proc.stderr or "").strip().splitlines()[-10:]:
            print(f"        {line}")
        return
    replies: dict = {}
    for line in (proc.stdout or "").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except Exception:
            continue
        if "id" in msg:
            replies[msg["id"]] = msg
    if 1 not in replies:
        _fail("initialize 无响应")
        return
    tools = replies.get(2, {}).get("result", {}).get("tools", [])
    names = [t.get("name") for t in tools]
    if len(names) != 4 or not all(str(n).startswith("gonogo_") for n in names):
        _fail(f"tools/list 异常: {names}")
        return
    _ok(f"initialize + tools/list -> {', '.join(names)}")
    call = replies.get(3, {})
    text = json.dumps(call.get("result", {}))
    if call.get("result", {}).get("content") and "id" in text:
        _ok("tools/call gonogo_list_rules -> 返回规则内容")
    else:
        _fail(f"tools/call 异常: {text[:200]}")


# ---------------------------------------------------------------- 打包冒烟

@step
def step_package_smoke() -> None:
    """干净目标目录安装，防 package-data 漏打 rules/*.yaml —— 最可能翻车的一环。"""
    with tempfile.TemporaryDirectory() as tmp:
        args = ["-m", "pip", "install", "--quiet", "--no-deps",
                "--no-build-isolation", "--use-pep517", "--target", tmp, str(ROOT)]
        proc = _run(args)
        if proc.returncode != 0:
            err = (proc.stderr or proc.stdout)
            if "BackendUnavailable" in err or "setuptools.build_meta" in err:
                _skip("解释器未安装 setuptools，离线无法构建后端（CI 需预装 setuptools 后重跑）")
            else:
                _fail(f"pip install 失败: {err.strip().splitlines()[-1:]}")
            return
        installed_rules = list((Path(tmp) / "gonogo" / "rules").glob("*.yaml"))
        if not installed_rules:
            _fail("打包后 gonogo/rules/*.yaml 缺失（package-data 漏打）")
            return
        _ok(f"干净安装成功，rules/*.yaml 打进包里 {len(installed_rules)} 个文件")


# ---------------------------------------------------------------- main

def main() -> int:
    print(f"GoNoGo 自检　解释器 {PY}\n" + "=" * 62)
    for i, (name, fn) in enumerate(_STEPS, 1):
        print(f"[{i}/{len(_STEPS)}] {name}")
        before = len(_failures)
        try:
            fn()
        except Exception as exc:  # pragma: no cover
            _fail(f"步骤异常: {exc!r}")
        if len(_failures) == before and _results and _results[-1] == "ok":
            pass  # ok 已在步骤内打印
        print()

    print("=" * 62)
    ok_n = _results.count("ok")
    print(f"{ok_n}/{len(_STEPS)} 步通过"
          + (f"（跳过 {len(_skipped)}）" if _skipped else ""))
    if _failures:
        print(f"自检未通过，{len(_failures)} 项失败：")
        for f in _failures:
            print(f"  · {f}")
        return 1
    print("自检全部通过。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
