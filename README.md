# GoNoGo —— 生产变更起飞前检查单

> **不要让 LLM 决定变更能不能上生产。**
>
> GoNoGo 用**确定性规则引擎**给变更定级，LLM 只做两件不涉及判断的事：把非结构化方案抽成字段、把命中原因讲成人话。

[![tests](https://img.shields.io/badge/tests-95%20passed-brightgreen)](#测试)
[![license](https://img.shields.io/badge/license-MIT-blue)](#许可证)
[![python](https://img.shields.io/badge/python-3.9%2B-blue)]()
[![deps](https://img.shields.io/badge/runtime%20deps-0-success)]()

---

## 这个项目解决什么问题

行业里一个被反复引用的数字是：**60% 以上的生产事故由变更引入**。但真正的问题不是"变更多"，而是：

> **变更能不能上生产，通常由"谁嗓门大"决定，而不是由一套可复现的标准决定。**

现有的 AIOps 工具要么只做**事后告警归类**（事故已经发生了），要么把定级这件事交给 LLM——而 LLM 的定级不可复现、不可审计、不可申诉。**在生产环境，这三条中任意一条不满足，这套东西就没法过评审。**

GoNoGo 的立场很明确：

| 环节 | 由谁负责 | 为什么 |
|---|---|---|
| **抽取** | LLM（可选） | 把"把用户表加个索引，凌晨搞一下"变成结构化字段，这活儿 LLM 干得好 |
| **定级** | **确定性规则引擎** | 同一份方案必须永远得到同一个结论 —— 可复现、可审计、可申诉 |
| **解释** | LLM（可选） | 把命中原因讲成评审会上能听懂的话 |

一句话：**LLM 负责把话说明白，规则引擎负责把话说死。**

---

## 60 秒上手

```bash
git clone https://github.com/xiangsir4088/gonogo
cd gonogo
pip install -e ".[yaml]"        # 或 pip install -e .  然后用 JSON 规则/方案
```

```bash
# 看规则集
python -m gonogo rules

# 预审一份变更方案
python -m gonogo review examples/03-blocked-redline.yaml

# 出 HTML 报告
python -m gonogo review examples/02-moderate-review.yaml -f html -o out/report.html

# 三个示例批量出报告
python -m gonogo demo
```

输出：

```
核心账务库存储引擎替换（Oracle → 国产一体机）首个生产分区切换
→ 拒绝受理，需重新设计　风险分 100/100　命中 19/36 条规则
```

**退出码可直接用作流水线门禁：**

| 退出码 | 结论 | 含义 |
|---|---|---|
| `0` | APPROVE | 常规审批 |
| `3` | REVIEW | 提交变更委员会评审 |
| `4` | ESCALATE | 升级审批 + 加严措施（回滚预演 / 业务方书面知情 / 三岗值守） |
| `5` | BLOCK | 拒绝受理，需重新设计 |

```bash
python -m gonogo review change.yaml -f json || exit $?   # 在 CI 里卡住高风险变更
```

---

## 作为 MCP Server 接入 Agent

GoNoGo 自带一个**零依赖、只读**的 MCP Server（stdio 传输），可以直接接进任何支持 MCP 的客户端：

```json
{
  "mcpServers": {
    "gonogo": {
      "command": "python",
      "args": ["-m", "gonogo.mcp_server"]
    }
  }
}
```

提供的工具：

| 工具 | 用途 |
|---|---|
| `gonogo_review` | 对变更方案定级，返回门禁结论、风险分、维度扣分、逐条整改建议 |
| `gonogo_list_rules` | 列出当前规则集，用于解释"这个结论依据什么" |
| `gonogo_freeze_check` | 查一个时间窗口是否落在封网期 / 业务高峰 |
| `gonogo_extraction_prompt` | 返回抽取提示词（该提示词**显式禁止**模型判断风险等级） |

接入之后，你可以直接问 Agent：

> "把 `changes/2026-10-02-storage-swap.yaml` 审一下，能不能上？"
> "10 月 2 号凌晨能不能做变更？"
> "结论是拒绝受理，依据是哪几条规则？"

**有意的设计约束**：这个 Server 不连数据库、不发网络请求、不写任何文件、不调用任何 LLM。变更预审是一个**纯函数**——同样的输入永远给同样的输出。要拿它接 CMDB 或工单系统，由你的 Agent 去取数据，取完再喂进来。

---

## 六个维度，36 条规则

规则不是拍出来的，是按"变更出事时，事后复盘一定会问的问题"倒推的：

| 维度 | 事后一定会被问的问题 | 规则数 | 其中禁飞项 | 维度封顶 |
|---|---|---|---|---|
| **流程与权限一致性** | "谁批的？凭什么用这个账号？" | 7 | 1 | 15 |
| **时间窗与封网** | "为什么挑这个时候？窗口够吗？" | 8 | 1 | 20 |
| **作业半径** | "你以为影响一个实例，实际影响多少？" | 7 | 1 | 20 |
| **调度与协同** | "同一时间还有谁在动这套系统？" | 4 | 0 | 15 |
| **可回滚与可验证** | "出事怎么退？怎么知道出事了？" | 7 | 1 | 25 |
| **数据面风险** | "数据还对不对？多久能发现？" | 3 | 1 | 20 |
| | | **36** | **5** | |

**5 条禁飞项**（命中任一即 `BLOCK`，不参与加权）：

| 规则 | 维度 | 内容 |
|---|---|---|
| `R-001` | rollback | 不可逆操作且未提供回滚方案 |
| `R-002` | timing | 硬封网期内的高风险业务变更 |
| `R-003` | blast | 同时操作多可用区主节点 |
| `R-004` | data | 数据面不可逆变更且无快照 / 影子表 |
| `R-005` | process | 特权账号操作、无可追溯授权、且操作不可逆 |

> **禁飞项为什么不加权？** 因为它们不是"风险偏高"，而是"这件事本身就不该在这个条件下发生"。加权意味着可以通过别的地方做得好来"抵消"——而这三条没有可抵消的余地。

### 维度封顶：一个不显眼但关键的设计

分数**不是**把所有命中规则的分数加起来，而是：

```
先按维度累加 → 再按维度封顶 → 最后求和
```

**为什么必须这样做**：规则库是社区共建的，会不断变长。如果直接累加分数，那么"加一条新规则"这件事本身就会让所有方案的分数集体虚高——分数随规则数量漂移，**历史报告之间不再可比**。按维度封顶之后，新增规则只会让同一维度内的判定更细，不会改变量纲。

这让 0.1.0 版本和 2.0 版本的报告可以放在一起比较。对一个要被写进审计材料的工具来说，这是刚需。

---

## 每一条结论都能追溯到一条规则

```json
{
  "verdict": {
    "gate": "BLOCK",
    "gate_label": "拒绝受理，需重新设计",
    "score": 100,
    "redline_hit": true,
    "action": "不予受理。请按命中项的整改建议重新设计方案后再次提交。"
  },
  "dimension_scores":     { "rollback": 25, "timing": 20, "blast": 20, "data": 20, "process": 15, "scheduling": 15 },
  "dimension_scores_raw": { "rollback": 135, "timing": 133, "blast": 122, "process": 97, "data": 95, "scheduling": 50 },
  "derived": {
    "freeze_level": "hard", "freeze_name": "国庆封网期",
    "window_minutes": 180, "total_recovery_min": 190, "headroom_min": -10,
    "declared_scope": "single-instance", "actual_scope_rank": 4
  },
  "findings": [
    {
      "rule_id": "R-001",
      "title": "不可逆操作且未提供回滚方案",
      "dimension_label": "可回滚与可验证",
      "redline": true,
      "evidence": "operation.irreversible = True ；rollback.available = False",
      "why": "不可逆 + 不可回滚 = 只能靠运气。这类变更一旦命中问题，恢复手段只剩数据恢复，而数据恢复的时间通常远超变更窗口。",
      "fix": "要么改成可逆方案（先加新、后切流、再下线），要么补齐备份与恢复演练记录并把窗口按恢复时长重新申报。"
    }
  ]
}
```

（以上为 `examples/03-blocked-redline.yaml` 的真实输出。注意 `dimension_scores_raw.rollback` 是 135，而计入总分的 `dimension_scores.rollback` 是 25——这就是封顶在起作用。）

**没有不可解释的黑箱分。** 每一条 `finding` 都带：规则编号、命中的字段与取值（`evidence`）、为什么这是问题（`why`）、怎么改（`fix`）。

这是 GoNoGo 和"让 LLM 给个风险等级"最本质的区别：评审会上有人质疑结论时，你不需要说"模型是这么觉得的"，你可以把 `evidence` 直接投屏。

---

## 定制规则：改 YAML，不写 Python

规则是一套声明式 DSL，社区贡献者只需要写 YAML：

```yaml
pack: timing
version: 0.1.0
rules:
  - id: C3-008                      # 全局唯一
    title: 变更窗口落在发版冻结窗口内
    dimension: timing               # 六个维度之一
    score: 18
    severity: high
    redline: false                  # true 表示禁飞项
    when:                           # 组合器：all / any / not
      all:
        - field: window.freeze_level
          eq: hard
        - field: targets.max_criticality
          in: [P0, P1]
    why: 说不清为什么这条规则存在，就不该有这条规则。
    fix: 给出可执行的整改动作，而不是"请加强管理"。
```

可用算子：`eq` `ne` `gt` `gte` `lt` `lte` `in` `not_in` `contains` `not_contains` `empty` `not_empty` `exists` `truthy` `falsy` `regex`

字段路径按点号取值（如 `operation.irreversible`、`targets.cross_az`），**字段缺失一律等价于空值**，不会抛异常——漏填的字段应该被"未填写"类规则抓住，而不是让引擎崩掉。

**注意**：`why` 和 `fix` 是**必填**的，`when` 为空会被规则库体检拦下。一条不解释自己为什么存在的规则，只会给评审会制造摩擦。

详见 [`docs/rule-authoring.md`](docs/rule-authoring.md)。

---

## 封网日历

`gonogo/rules/_freeze-calendar.yaml` 维护硬封网 / 软封网 / 业务高峰 / 结算日：

```yaml
freeze_periods:
  - name: 国庆封网期
    level: hard                     # hard = 不接受计划性变更；soft = 需升级审批
    start: 2026-09-28
    end: 2026-10-08
    reason: 节假日业务连续性保护
```

**这是每个组织差异最大的地方，请务必替换成你自己的日历。** 内置日历仅作示例。

---

## 测试与自检

```bash
python verify.py                                  # 一键自检（本地与 CI 同一条命令）
python -m unittest discover -s tests -t .         # 95 个测试
python -m unittest tests.test_ruleset -v          # 只跑规则库体检
```

`verify.py` 做四件事，任何一件失败都以非零退出码结束：规则库加载与维度分布 · 全量测试 · 三个示例的门禁结论 · 三种报告格式的渲染。它用 `sys.executable` 跑子进程，**不写死解释器路径**，换虚拟环境不用改代码。

测试不是"覆盖率装饰"，测的是**引擎的数学性质**：

| 测试组 | 断言的是什么 |
|---|---|
| `test_dsl.py` | 条件求值：数字比较、缺失字段、组合器、畸形条件的报错 |
| `test_engine.py` | **可复现性**（同输入同输出）、**不变量**（维度封顶、分数 ≤ 100、禁飞项分数下限）、**只读性**（不改调用方入参）、派生事实（封网、余量、影响范围虚报） |
| `test_ruleset.py` | 规则库体检：必填字段、维度合法性、单条规则不得独自 BLOCK、禁飞项必须在专用包、加载期条件校验；**并含负向用例**验证体检器本身有效 |
| `test_cli_mcp.py` | 退出码契约、JSON 结构契约、MCP 协议响应、Server 只读 |

> **关于 `SyntheticRuleDir`**：这组测试在临时目录里构造**畸形规则库**（重复 id、缺 id、空 when、缺算子、拼错的算子名、一个叶子两个算子），验证加载器会拒绝而不是放行。
>
> **一个只对合规输入生效的校验器，等于橡皮图章。** 所以校验器本身也要被测试——包括"把 PyYAML 置为不可用后，降级到 JSON 是否真的可行，以及真 YAML 语法是否会被正确拒绝"。

---

## 项目结构

```
gonogo/
  models.py       数据模型 + 评分规则（维度封顶、门禁阈值）
  rules.py        规则加载 + 条件校验 + 条件 DSL 求值
  engine.py       预审引擎：归一化 → 求值 → 定级
  report.py       报告渲染（Markdown / JSON / HTML）
  cli.py          命令行入口 + 抽取提示词
  mcp_server.py   MCP Server（零依赖 stdio）
  rules/          36 条规则 + 封网日历
examples/         三份示例方案（通过 / 评审 / 拒绝）
tests/            95 个测试
docs/             架构说明 + 规则编写指南
verify.py         一键自检（规则库 + 测试 + 示例 + 渲染）
```

---

## 设计取舍（写在明面上）

| 取舍 | 选择 | 理由 |
|---|---|---|
| 定级用 LLM 还是规则？ | **规则** | LLM 定级不可复现、不可审计、不可申诉——过不了生产评审 |
| 要不要加权平均？ | **维度累加 + 封顶** | 避免规则集增长导致分数漂移，保证历史报告可比 |
| 缺字段怎么办？ | **等价于空值** | 让"未填写"类规则抓住它，而不是让引擎崩掉 |
| 要不要自动连 CMDB / 工单？ | **不连** | 保持纯函数。取数是 Agent 的事，判断才是 GoNoGo 的事 |
| 要不要自动执行变更？ | **永远不** | 这个项目只回答"能不能上"，绝不回答"我替你上" |

---

## Roadmap

- [ ] `gonogo diff`：同一方案两个版本的风险分对比（"改完之后好转了吗"）
- [ ] 规则集版本锁定与变更日志，支持审计追溯
- [ ] 行业规则包：金融（等保 / 监管报送）、电信、能源
- [ ] `gonogo stats`：批量预审历史，输出组织级变更风险画像
- [ ] 更多 MCP 工具：`gonogo_simulate`（"如果顺延到下周三，分数会变吗"）

---

## 贡献

最有价值的贡献**不是代码，是规则**。

如果你在生产环境踩过一个坑，并且能把它写成"满足什么条件 → 扣多少分 → 为什么 → 怎么改"，那就是一条好规则。提交前请跑一遍规则库体检：

```bash
python -m unittest tests.test_ruleset -v
```

**提交规则时请在 PR 描述里回答三个问题**：① 这个坑你或你身边的人踩过吗？② 它造成的实际影响是什么？③ 为什么现有规则没覆盖到？

---

## 许可证

MIT
