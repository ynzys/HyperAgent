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
| `max_turns` | 否 | 1 到 100；达到后稳定中止 |

不要写：`tools`、`source`、`permissions`、`cli`、`optional`（v1）、`scripts.external`。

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

`ls` `read_file` `glob` `grep` `write_file` `edit_file` `delete_file` `execute` `task`

## skills 与 scripts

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
```

- `skills.bundled` 必须是 Agent 目录内的相对路径，且该目录含 `SKILL.md`。
- `skills.external` 引用用户环境里已安装的 Skill，不会把 Skill 复制到全局。
- `scripts.bundled` 必须是 Agent 目录内的脚本目录。
- 包内 Skill/脚本只挂到该 Agent，不污染全局目录。

## 运行边界

- Agent 只能使用父 Run 已授权能力的子集。
- 专家不能再声明子 Agent；运行时禁止递归委派。
- 文件工具的 `/` 映射到当前项目根。
- `execute` 是宿主 shell，不是沙箱；能不用命令写文件时，优先用 `write_file` / `edit_file`。
- 安装来源由 HyperAgent 记录，用户不能在清单里自称 `builtin`。