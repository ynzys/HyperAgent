# Agent 清单字段

本文是 `hyperagent-agent-authoring` 的字段手册。编写时以 HyperAgent 当前运行时为准：只接受 `schema_version: 2`，未知字段拒绝解析。

## 允许出现的 frontmatter

| 字段 | 必填 | 含义 |
|------|------|------|
| `schema_version` | 是 | 必须是数字 `2` |
| `name` | 是 | 小写 kebab-case，且等于目录名 |
| `version` | 是 | 语义化版本，如 `0.1.0` |
| `description` | 是 | 给主 Agent 的委派说明，不能为空 |
| `model` | 否 | 缺省或 `inherit` 时继承当前对话模型 |
| `capabilities` | 否 | 工具声明；缺省等于继承父会话后再按白名单过滤 |
| `skills` | 否 | 外部 Skill 或包内 Skill |
| `scripts` | 否 | 仅支持包内脚本目录 |
| `tools` | 否 | 已安装的外部工具包依赖，或 Agent 包内自带的结构化工具包 |
| `max_turns` | 否 | 1 到 100；达到后稳定中止。开发规范默认设为 `60`；省略表示不设 Agent 轮数上限 |

`max_turns` 统计模型调用轮数，不是 MCP 工具调用次数。除非任务有明确理由且另有 token、时间或运行预算护栏，否则新 Agent 应使用 `max_turns: 60`；不要用很低的值（例如 `12`）限制需要多步规划、工具调用和结果校验的专家任务。只有确认允许无轮数上限，并且已有其他成本/循环保护时，才省略该字段。

不要写：`source`、`permissions`、`cli`、`optional`（v1）、`scripts.external`。`tools` 是 schema v2 支持的字段，按下方格式声明。

## capabilities

```yaml
capabilities:
  inherit: parent
  native:
    allow: [read_file, glob, write_file, edit_file]
    deny: []
  builtin:
    allow:
      - builtin:web-access
  mcp:
    requires:
      - server: industry-context
        scope: global
        tools:
          - industry_context
    prefers: []
```

- `inherit` 只能是 `parent`。
- `native.allow` 是白名单。空列表表示这个 Agent 不使用 native 文件/命令工具。
- `native.deny` 不能与 `allow` 重叠。
- `builtin.allow` 必须是 `builtin:` 前缀，例如 `builtin:web-access`。
- MCP `requires` 缺少则拒绝启动；`prefers` 缺少则降级继续。
- MCP `server` 是已在 **设置 → MCP** 中配置的服务名，不能靠 Agent 包自动安装 MCP。
- `scope` 可选 `global` 或 `project`；`tools` 可以是列表，或省略表示该服务全部工具。

native 只能从下面选择：

`ls` `read_file` `glob` `grep` `write_file` `edit_file` `delete` `execute` `task` `write_todos`

## skills、scripts 与 tools

```yaml
skills:
  external:
    requires: []
    prefers: []
  bundled:
    - skills/my-method
scripts:
  bundled:
    - scripts/
tools:
  external:
    requires: [project/media-tools]
    prefers: []
  bundled:
    - tools/video-tools
```

- `skills.bundled` 必须是 Agent 目录内的相对路径，且该目录含 `SKILL.md`。
- `skills.external` 引用格式为 `global/<name>` 或 `project/<name>`，并且引用的 Skill 必须已安装在对应作用域。
- `scripts.bundled` 必须是 Agent 目录内真实存在且包含资源文件的脚本目录。
- `tools.external.requires` 和 `tools.external.prefers` 使用 `global/<id>` 或 `project/<id>`。required 工具包缺失、未信任或未启用时，Agent 无法启动；preferred 工具包不可用时，Agent 可继续运行。
- `tools.bundled` 可引用 Agent 目录内的结构化工具包目录或直接 CLI 入口文件。结构化包包含 schema v2 `tool.json`、JSON Schema 和固定 CLI 定义。直接入口支持 Python/Node.js 脚本和 `.exe`/`.com` 可执行文件，使用通用 `args: string[]` 接口，不要求 `tool.json`。
- `tools.bundled` 随 Agent 安装、更新和删除，不需要独立安装到全局或项目工具目录。
- Agent 自带 CLI 工具仅在 Desktop Runtime 执行。Web Runtime 不启动本地工具进程。
- 包内 Skill、脚本和工具只挂到该 Agent，不污染独立的工具目录。

创建 Agent 时保留模板中的所有映射组。`skills` 必须包含 `external.requires`、`external.prefers` 和 `bundled`；`scripts` 必须包含 `bundled`；`tools` 必须包含 `external.requires`、`external.prefers` 和 `bundled`。无条目时写空列表。内置能力必须从 `list_builtin_capabilities` 返回的 ID 中选择。安装前检查 MCP 是否存在、启用且可信，并检查外部 Skill 与工具包的作用域引用是否能解析。缺失 required 依赖会阻止 Agent 启动，必须在安装前告知用户并在结果中列明。

## 运行边界

- Agent 只能使用父 Run 已授权能力的子集。
- 专家不能再声明子 Agent；运行时禁止递归委派。
- 文件工具的 `/` 映射到当前项目根。
- `execute` 是宿主 shell，不是沙箱；能不用命令写文件时，优先用 `write_file` / `edit_file`。
- 安装来源由 HyperAgent 记录，用户不能在清单里自称 `builtin`。
