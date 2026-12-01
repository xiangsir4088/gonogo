# 规则编写指南

> **最有价值的贡献不是代码，是规则。**
>
> 如果你在生产环境踩过一个坑，并且能把它写成「满足什么条件 → 扣多少分 → 为什么 → 怎么改」，那就是一条好规则。

## 一条规则的完整结构

```yaml
pack: timing                # 所属规则包（= 文件名去掉扩展名）
name: 时间窗与封网           # 包的中文名（每个文件只在顶部写一次）
version: 0.1.0              # 规则集版本
rules:
  - id: C3-008              # 全局唯一，不能与任何其他规则重名
    title: 变更窗口落在发版冻结窗口内
    dimension: timing       # 归属维度，必须是已登记的六个之一
    score: 18               # 分值 1..30（禁飞项 60..100）
    severity: high          # critical | high | medium | low
    redline: false          # true = 禁飞项，命中直接 BLOCK
    when:                   # 条件树
      all:
        - field: window.freeze_level
          eq: hard
        - field: targets.max_criticality
          in: [P0, P1]
    why: 说不清为什么这条规则存在，就不该有这条规则。
    fix: 给出可执行的整改动作，而不是"请加强管理"。
```

## 六个维度只能选一个

| dimension | 中文名 | 事后一定会被问的问题 | 封顶 |
|---|---|---|---|
| `process` | 流程与权限一致性 | "谁批的？凭什么用这个账号？" | 15 |
| `timing` | 时间窗与封网 | "为什么挑这个时候？窗口够吗？" | 20 |
| `blast` | 作业半径 | "你以为影响一个实例，实际影响多少？" | 20 |
| `scheduling` | 调度与协同 | "同一时间还有谁在动这套系统？" | 15 |
| `rollback` | 可回滚与可验证 | "出事怎么退？怎么知道出事了？" | 25 |
| `data` | 数据面风险 | "数据还对不对？多久能发现？" | 20 |

**选维度的方法**：想象事故已经发生，复盘会上有人问出上面那张表里的问题——你这条规则在回答哪个问题，就归哪个维度。

## 条件 DSL

### 组合器

```yaml
when:
  all: [...]          # 全部满足（AND）
when:
  any: [...]          # 任一满足（OR）
when:
  not: {...}          # 取反
```

可任意嵌套：

```yaml
when:
  all:
    - any:
        - {field: operation.irreversible, eq: true}
        - {field: operation.estimated_min, gt: 240}
    - not:
        field: rollback.available
        eq: true
```

### 算子

| 算子 | 语义 | 示例 |
|---|---|---|
| `eq` `ne` | 等于 / 不等于 | `{field: meta.type, eq: normal}` |
| `gt` `gte` `lt` `lte` | 数值比较（**非数值一律判否，不报错**） | `{field: targets.count, gt: 3}` |
| `in` `not_in` | 属于 / 不属于列表 | `{field: targets.max_criticality, in: [P0, P1]}` |
| `contains` `not_contains` | 列表或字符串包含 | `{field: kinds, contains: database}` |
| `empty` `not_empty` | 为空 / 非空 | `{field: rollback.trigger, empty: true}` |
| `exists` | 字段存在且非 null | `{field: rollback.duration_min, exists: true}` |
| `truthy` `falsy` | 真值 / 假值 | `{field: window.is_business_hours, truthy: true}` |
| `regex` | 正则匹配（**正则写错判否，不报错**） | `{field: meta.id, regex: '^CHG-\d{4}-'}` |

### ⚠️ 三条必须知道的语义

**① 一个叶子只能有一个算子。**

```yaml
# ❌ 错的：只有 empty 会生效，eq 被静默忽略
when: {field: rollback.duration_min, empty: true, eq: 0}

# ✅ 对的：拆成 all
when:
  all:
    - {field: rollback.duration_min, empty: true}
    - {field: meta.type, eq: normal}
```

这条错误已经由加载期校验拦截（会报"一个条件里出现多个算子"）。**不要试图绕过它**——如果它报了，说明规则本来的意思就不明确。

**② 字段缺失等价于"空"，不抛异常。**

```yaml
# 方案里根本没写 rollback.trigger
{field: rollback.trigger, empty: true}     # → 命中
{field: rollback.trigger, eq: false}       # → 不命中（不会崩）
{field: rollback.trigger, exists: true}    # → 不命中
```

设计动机：填写不全的方案是**常态**。如果引擎因缺字段崩掉，它就变成了"必须先填完整才能用"的工具——而在变更紧迫的时候，没人会先填完整再看。

**想让缺失被抓住，就用 `empty` / `not_empty`；想区分"填了 0"和"没填"，用 `exists`。**

**③ `0` 是一个值，不是"没填"。**

```yaml
# rollback.duration_min: 0  →  empty 判定为 False（不命中）
# rollback.duration_min 未写  →  empty 判定为 True（命中）
```

`falsy` 会把 `0`、`""`、`[]`、`false`、`None`、缺失**全部**判为真。如果你要的是"没填"，用 `empty`，不要用 `falsy`。

## 可用字段

### 方案里由提交人填写

```
meta.type                    normal | emergency
meta.implementer             实施人
meta.reviewer                独立复核人（与实施人相同时引擎会派生标记）
meta.change_record_id        变更单号
meta.emergency_reason        紧急变更原因
window.start / window.end    ISO 8601
window.declared_start/end    申报窗口（用于比对实际执行时间是否越界）
targets[].name/kind/criticality/role/region
deps[]                       下游依赖方
blast.declared               single-instance | single-service | single-az | multi-az | global
data.volume_gb
data.is_stateful             有状态
data.affects_data_plane      触及数据面
data.has_consistency_check   有数据一致性校验
operation.description / operation.steps[]
operation.irreversible       不可逆
operation.elevated_privilege 使用特权账号
operation.privilege_justification  提权依据（单号 / 有效期）
operation.data_snapshot      有快照或影子表
operation.estimated_min      预估作业耗时
verification.method          automated | manual | none
verification.quantifiable    验证可量化
verification.duration_min
rollback.available / rollback.automated
rollback.duration_min / rollback.trigger
scheduling.concurrent_changes[]     同窗口并发变更
scheduling.backup_window_overlap    与备份窗口重叠
scheduling.cross_team_dependency    跨团队依赖
scheduling.cross_team_confirmed     协同已确认
scheduling.team_available           窗口内有人
```

### ⚠️ 引擎派生（**不要手工填写，写了也会被覆盖**）

```
window.minutes               窗口时长（分钟）
window.freeze_level          none | soft | hard
window.freeze_name           命中的封网期名称
window.is_business_hours     是否业务高峰时段
window.crosses_period_end    是否跨越月结 / 季结
window.matches_declared      实际窗口是否落在申报窗口内
targets.count                目标数量
targets.max_criticality      P0..P3 中的最高等级
targets.has_primary          是否包含主节点 / 主库
targets.cross_az             是否跨可用区
targets.kinds                涉及的不同组件类型数量
deps.count                   依赖方数量
blast.declared_rank          申报影响范围序数（1..5）
blast.actual_rank            实际推导影响范围序数
blast.mismatch               申报是否小于实际
time.total_recovery_min      作业 + 回滚 + 验证 总耗时
time.headroom_min            窗口余量（可为负）
```

## 分值怎么定

| 分值区间 | 用在什么情况 | 现有例子 |
|---|---|---|
| **60–100** | 禁飞项：这件事**不该在这个条件下发生** | `R-001` 不可逆 + 无回滚（90）、`R-002` 硬封网期改 P0/P1（88） |
| **21–30** | 单维度内的高危信号，基本可以打满该维度 | `C3-001` 窗口落在硬封网期（30）、`C6-001` 未提供回滚方案（25） |
| **11–20** | 明确缺失或明确冲突 | `C5-001` 并发变更冲突（18）、`C3-002` 软封网期（15）、`C4-004` 涉及主节点（12） |
| **4–10** | 质量不足，需要补但不算硬伤 | `C6-004` 验证不可量化（8）、`C1-001` 未指定实施人（4） |

**上限 30**（非禁飞项）。超过 30 说明这条规则实际上应该是禁飞项，或者应该拆成多条。

**维度封顶会让"多写几条"失效**：同一维度里规则写得再多，计入总分也不会超过该维度封顶（例如 `rollback` 最多 25）。所以**不要靠重复表达来加重权重**——如果某个信号真的重要，把它做成禁飞项。

## 提交前自检

```bash
# 1. 规则库体检（必填字段、维度合法性、分值范围、禁飞项位置、条件可求值）
python -m unittest tests.test_ruleset -v

# 2. 全量测试（确认没有破坏不变量）
python -m unittest discover -s tests -t .

# 3. 用示例方案看一眼实际效果
python -m gonogo rules
python -m gonogo review examples/02-moderate-review.yaml
```

第 3 步很重要：**新规则不应该让 `01-clean-approve.yaml` 从"通过"变成"需评审"。** 如果变了，要么你的规则抓到了基线方案里真实存在的问题（那应该同时修基线），要么你的规则过宽。

## PR 描述请回答三个问题

1. **这个坑你或你身边的人踩过吗？** —— 没有实际案例的规则是想象出来的规则
2. **它造成的实际影响是什么？** —— 停机多久？影响多少用户？还是只是"不优雅"？
3. **为什么现有规则没覆盖到？** —— 避免与既有规则重复

## 反模式

| ❌ 不要这样 | 为什么 | ✅ 应该这样 |
|---|---|---|
| `why` 写"这是最佳实践" | 最佳实践会被推翻，事故原因不会 | 写清"如果不这样做，会出现什么具体后果" |
| `fix` 写"请加强管理" | 无法执行 | 写"填出 X、补上 Y、演练 Z" |
| 一条规则塞多个判断 | 命中后无法定位到底哪里出了问题 | 拆成多条，每条一个信号 |
| 用 `any` 把完全无关的条件并起来 | 只为了让规则"更容易命中" | 规则容易命中不是目标，判得准才是 |
| 分值随手写 20 | 会让维度封顶被过早打满，掩盖其他信号 | 按上面那张表定档 |
| 把同维度规则拆成 5 条来加重权重 | 封顶机制下无效，只增加维护成本 | 真重要就做成禁飞项 |
| 规则依赖某个人 / 某个团队的约定 | 换个组织就失效 | 依赖可观测的事实字段 |

## 行业规则包

默认规则集是通用基线。行业规则应放在**独立的包文件**里（例如 `finance.yaml`），通过 `--rules` 指向不同目录来切换：

```bash
python -m gonogo review plan.yaml --rules rules/finance
```

这样做的原因：通用规则集的每次修改都会影响所有使用者，而行业规则（等保、监管报送、电信割接规范）只需要影响特定人群。**把两者混在一个目录里，是社区规则库最常见的腐化方式。**
