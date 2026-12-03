# MCP 接入：把变更预审挂进你的 Agent 客户端

GoNoGo 自带一个**零依赖**的 MCP server（stdio 传输），可以把预审能力接进任何支持 MCP 的客户端：Claude Desktop、Cursor 等。

## 安全边界（先读这个）

- **只读**。不连数据库、不发网络请求、不写任何文件。
- 工具调用前不做任何副作用动作。
- **定级全部来自确定性规则引擎；本服务不调用任何 LLM。**

## 1. 配置客户端

前提：已安装 `gonogox`（见 quickstart.md），`python` 在 PATH 里。

Claude Desktop / Cursor 的 `mcpServers` 配置：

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

保存后重启客户端即可看到 4 个 `gonogo_*` 工具。

## 2. 四个工具

### `gonogo_review`

对一份生产变更方案做风险预审，返回门禁结论（APPROVE / REVIEW / ESCALATE / BLOCK）、风险分、维度扣分与逐条整改建议。

入参二选一：
- `plan`：结构化变更方案对象（字段见 docs/change-schema.md）
- `plan_yaml`：变更方案的 YAML/JSON 文本

适用问法：「这个变更能不能上」「帮我看看这个变更方案的风险」。

### `gonogo_list_rules`

列出当前规则集的所有规则（含禁飞项），用于解释某条结论是依据什么给出的——答辩/申诉时用。

### `gonogo_freeze_check`

检查一个时间窗口是否落在封网期内、是否属于业务高峰：

入参：`start`、`end`（ISO 8601，如 `2026-10-02T01:00:00`）。

适用问法：「下周三凌晨能不能做变更」。返回封网等级（硬封网 / 软封网 / 未命中）、是否业务高峰、窗口时长与顺延建议。

### `gonogo_extraction_prompt`

返回把自由文本方案抽取成结构化字段的提示词。提示词明确**禁止模型判断风险等级**——定级必须交给规则引擎。

## 3. 典型工作流

```
用户：帮我看下这个变更方案能不能上生产（粘贴方案原文）
  ↓
LLM 调 gonogo_extraction_prompt → 把原文抽成结构化字段
  ↓
LLM 调 gonogo_review（传 plan_yaml）→ 引擎返回门禁结论与命中明细
  ↓
LLM 只负责把命中原因讲成人话，不改结论、不降分
```

## 4. 手动验证 server（可选）

不依赖任何 MCP 客户端，直接用 stdio JSON-RPC 验证：

```bash
echo '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{}}' | python -m gonogo.mcp_server
echo '{"jsonrpc":"2.0","id":2,"method":"tools/list","params":{}}'    | python -m gonogo.mcp_server
```

返回 `serverInfo` 与 4 个工具定义即为正常。
