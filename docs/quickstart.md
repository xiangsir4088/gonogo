# Quickstart：10 分钟出一份变更预审报告

前提：一台有 Python 3.9+ 的机器，联网。不需要数据库、不需要 API key、不需要配置文件。

## 1. 安装（约 1 分钟）

```bash
pip install --index-url https://pypi.org/simple --no-cache-dir gonogox
```

包名是 `gonogox`，安装后命令行命令是 `gonogo`。

> 建议在干净的虚拟环境里装，避免镜像源缓存旧版本。如需 YAML 规则/方案支持（推荐）：
>
> ```bash
> pip install "gonogox[yaml]"
> ```

## 2. 跑一个示例（约 1 分钟）

```bash
# 看内置规则集（36 条，含禁飞项与封网日历）
gonogo rules

# 预审一份变更方案
gonogo review examples/03-blocked-redline.yaml
```

如果手头没有示例文件，直接新建一个最小方案 `my-change.yaml`：

```yaml
meta:
  id: CHG-2026-1202-0001
  title: 用户表加索引，凌晨执行
  type: normal
window:
  start: "2026-12-10T01:00:00"
  end: "2026-12-10T02:00:00"
  timezone: Asia/Shanghai
targets:
  - name: user-db
    kind: database
    criticality: P0
    role: primary
operation:
  irreversible: false
  elevated_privilege: false
  estimated_min: 30
verification:
  method: automated
  duration_min: 10
rollback:
  available: true
  automated: true
  duration_min: 5
```

```bash
gonogo review my-change.yaml
```

输出末尾一行是结论：

```
[结论] 常规审批　风险分 12/100　命中 3/36 条规则
```

## 3. 出 HTML 报告（约 1 分钟）

```bash
gonogo review my-change.yaml -f html -o out/report.html
```

`out/report.html` 是一份自包含的单文件报告（无外部依赖，可直接贴进工单或发群里），包含：
门禁结论、风险分、维度扣分明细、逐条命中的证据与整改建议。

## 4. 字段从哪来：LLM 抽取，不定级（约 3 分钟）

方案原文如果是工单邮件、聊天记录这类非结构化文本，用内置提示词让 LLM 抽成结构化字段：

```bash
gonogo prompt my-plan.txt -o extract-prompt.txt
```

把 `extract-prompt.txt` 交给任意 LLM，拿回 JSON 后存成 `my-change.json`，再 `gonogo review my-change.json`。

**分工是固定的：LLM 只抽取字段、不判断风险；定级只由规则引擎完成。** 同一份输入永远得到同一个结论——可复现、可审计、可申诉。

## 5. 接入你自己的流水线（约 3 分钟）

`review` 的退出码专为门禁设计：

| 退出码 | 结论 | 含义 |
|---|---|---|
| 0 | APPROVE | 常规审批 |
| 3 | REVIEW | 提交变更委员会评审 |
| 4 | ESCALATE | 升级审批 + 加严措施 |
| 5 | BLOCK | 拒绝受理，需重新设计 |

```bash
gonogo review my-change.json -f json -o report.json
echo "exit=$?"   # 非 0 即拦截，按团队策略处理
```

自定义规则目录：`gonogo --rules ./my-rules review ...`（规则写法见 docs/rule-authoring.md）。

## 下一步

- **MCP 接入**（Claude Desktop / Cursor）：docs/mcp.md
- **变更方案字段全表**：docs/change-schema.md
- **GoNoGo 不做什么**（边界与不变量）：docs/boundaries.md
- **贡献规则**：docs/rule-authoring.md
