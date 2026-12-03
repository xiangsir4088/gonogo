# 变更方案字段手册（change-schema）

变更方案是一份 YAML（或 JSON）文档。规则引擎只对**结构化字段**求值——报告里的每一个分数都能追溯到一条具体规则和一个具体字段值。

> 字段不填不会报错，但会出现在报告的 `missing_fields` 里；关键缺失字段（见 §9）本身也会参与定级。

## 顶层结构总览

```yaml
meta:         # 变更基本信息与责任人
window:       # 执行时间窗
targets:      # 受影响对象列表
deps:         # 下游依赖系统
blast:        # 影响范围（申报值，引擎会推演实际值）
data:         # 数据面风险
operation:    # 作业过程
verification: # 验证方案
rollback:     # 回滚方案
scheduling:   # 调度与协同
_uncertain:   # （LLM 抽取时）无法确定的字段路径
```

## 1. `meta` —— 基本信息

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | string | 变更标识，如 `CHG-2026-0918-0233` |
| `title` | string | 一句话标题 |
| `type` | string | `normal` \| `emergency` |
| `implementer` | string | 实施人 |
| `reviewer` | string | 复核人（与实施人同人会被规则命中） |
| `change_record_id` | string | 变更日历中的单号，空串表示不在日历内 |
| `emergency_reason` | string | 紧急变更理由（type=emergency 时） |

## 2. `window` —— 时间窗

| 字段 | 类型 | 说明 |
|---|---|---|
| `start` / `end` | ISO 8601 | 实际执行窗口，如 `2026-09-18T23:00:00` |
| `declared_start` / `declared_end` | ISO 8601 | 申报窗口（与实际不一致 = 虚报窗口，会命中规则） |
| `timezone` | string | 如 `Asia/Shanghai` |

派生：窗口时长（分钟）、封网等级（硬/软/未命中）、是否业务高峰、是否跨日历期末尾。

## 3. `targets` —— 受影响对象

列表，每项：

| 字段 | 类型 | 取值 |
|---|---|---|
| `name` | string | 对象名 |
| `kind` | string | `database` \| `middleware` \| `host` \| `network` \| `application` \| `storage` |
| `criticality` | string | `P0` \| `P1` \| `P2` \| `P3` |
| `role` | string | `primary` \| `standby` \| `replica` \| `standalone` |
| `region` | string | 如 `cn-south-1a` |

## 4. `deps` —— 下游依赖

字符串列表：`deps: [交易核心, 风控引擎]`。

## 5. `blast` —— 影响范围

| 字段 | 类型 | 取值 |
|---|---|---|
| `declared` | string | `single-instance` \| `single-service` \| `single-az` \| `multi-az` \| `global` |

派生：引擎按 targets 的 kind/criticality/role 推演**实际影响等级**，与申报值不一致即命中「影响范围虚报」类规则。

## 6. `data` —— 数据面风险

| 字段 | 类型 | 说明 |
|---|---|---|
| `volume_gb` | number | 涉及数据量 |
| `is_stateful` | bool | 是否有状态 |
| `affects_data_plane` | bool | 是否影响数据面 |
| `has_consistency_check` | bool | 是否有一致性校验 |

## 7. `operation` —— 作业过程

| 字段 | 类型 | 说明 |
|---|---|---|
| `description` | string | 作业内容一句话 |
| `steps` | string[] | 作业步骤 |
| `irreversible` | bool | 是否不可逆操作 |
| `elevated_privilege` | bool | 是否需要提权 |
| `privilege_justification` | string | 提权理由（elevated_privilege=true 时需要） |
| `data_snapshot` | bool | 作业前是否做快照 |
| `estimated_min` | number | 预计耗时（分钟） |

## 8. `verification` / `rollback` / `scheduling`

`verification`（验证方案）：

| 字段 | 类型 |
|---|---|
| `method` | `automated` \| `manual` \| `none` |
| `quantifiable` | bool（是否有可量化通过标准） |
| `duration_min` | number |
| `steps` | string[] |

`rollback`（回滚方案）：

| 字段 | 类型 |
|---|---|
| `available` | bool |
| `automated` | bool |
| `duration_min` | number |
| `trigger` | string（回滚触发条件） |

`scheduling`（调度与协同）：

| 字段 | 类型 | 说明 |
|---|---|---|
| `concurrent_changes` | string[] | 同窗口并行的变更单号 |
| `backup_window_overlap` | bool | 是否与备份窗口重叠 |
| `cross_team_dependency` | bool | 是否跨团队依赖 |
| `cross_team_confirmed` | bool | 跨团队是否已确认（有依赖未确认会命中规则） |
| `team_available` | bool | 窗口内是否有人值守 |

## 9. 关键缺失字段

以下字段缺失会进入报告的 `missing_fields`，并由规则扣分——设计意图是「没写清楚」本身就是风险：

```
meta.id  meta.title  meta.implementer  meta.reviewer
meta.change_record_id  window.start  window.end  operation.description  targets
```

## 10. 完整最小示例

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
  description: 主库加二级索引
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

三份从 APPROVE 到 BLOCK 的完整示例见仓库 `examples/` 目录，`python -m gonogo demo` 可批量出报告。
