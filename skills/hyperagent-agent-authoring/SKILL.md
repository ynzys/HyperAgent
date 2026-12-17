---
name: hyperagent-agent-authoring
description: 编写、校验并安装 HyperAgent Agent（AGENT.md）。用于创建自定义专家、把一项工作做成可选择的 Agent，或从本地目录/Git 安装 Agent。不要用于编写普通 Skill，也不要用于只配置 MCP。
---

# HyperAgent Agent 开发指南

用本 Skill 创建或安装一个可在 HyperAgent 中选择运行的 Agent。先判断是否真的需要 Agent；很多任务用 Skill 加 MCP 就够了。

## 先选形态

| 形态 | 是什么 | 什么时候用 |
|------|--------|------------|
| Skill | 方法、规范、模板 | 主对话需要一段可加载的专业知识 |
| MCP | 外部工具来源 | 需要连接已配置的外部服务 |
| Agent | 有名字的执行主体 | 用户要把整件事交给一个专家，由它按自己的提示词和工具闭环完成 |

不要把 Agent 做成“带目录的长提示词”。Agent 的价值是：**身份 + 何时委派的描述 + 专属提示词 + 明确收窄的工具**。提示词能用一句话说清时，就写一句话。

Composer 里每个 Agent 一行：名称、直接运行（单选）和允许委派（可多选）。`直接运行` 让该专家成为本轮主执行者；`允许委派` 可同时勾选多个专家，主 Agent 通过 `task` 按任务选择调用谁。委派不是强制的，是否调用、调用哪一个，取决于用户提示词和专家 `description`。

## 最小可运行包

一个 Agent 就是一个目录，目录名必须和 `name` 完全一致：

```text
my-agent/
└── AGENT.md
```

最小 `AGENT.md`：

```md
---
schema_version: 2
name: my-agent
version: 0.1.0
description: 用一句话说明这个专家做什么、何时该交给它。
capabilities:
  inherit: parent
  native:
    allow:
      - read_file
      - glob
      - write_file
      - edit_file
    deny: []
  builtin:
    allow: []
  mcp:
    requires: []
    prefers: []
skills:
  external:
    requires: []
    prefers: []
  bundled: []
scripts:
  bundled: []
max_turns: 60
---

用自然语言写清它该交付什么、写到哪里。
```

运行时允许省略没有使用的可选字段，但本 Skill 创建的 Agent 必须保留示例中的完整映射结构和空列表，包括 `capabilities`、`tools`、`skills` 和 `scripts`，避免产生多种清单形态。完整字段见 `references/manifest.md`。可直接复制 `templates/AGENT.md` 后仅替换字段值与正文。

新 Agent 默认将 `max_turns` 设为 `60`。该值限制模型调用轮数，复杂设计专家可以在多个阶段调用工具、根据结果修正并验证；过低的限制容易在任务尚未完成时中止。若省略 `max_turns`，运行时不设置 Agent 级轮数上限，因此只有在明确需要且另有 token、时间或运行预算护栏时才省略。运行轮数上限不能代替对工具 schema 的准确理解，提示词应要求先核对工具输入契约，避免用多轮试字段名的方式探测参数。

## 编写规则

1. **UTF-8**，以 YAML frontmatter 开头。目录里不要放符号链接。
2. **`name`** 只能是小写字母、数字和连字符，例如 `html-slide-simple`。
3. **`version`** 使用语义化版本，例如 `0.1.0`。
4. **`description`** 给主 Agent 看，用来决定要不要委派；写成可执行的专长，不要写成广告。
5. **正文** 才是专家自己的系统提示词，不能为空。先写交付物，再写必要约束。不要把 Skill、脚本、工作流和校验器堆进去，除非已经证明缺它们就会失败。
6. **工具是白名单**。`capabilities.native.allow` 为空时，这个 Agent 没有文件/命令类 native 工具。需要写文件就必须显式允许 `write_file`。
7. **声明不会扩大权限**。父 Run 是纯聊天或拒绝写入时，Agent 不能因为清单里写了 `write_file` 就获得写入权。
8. **未知字段会被拒绝**。schema v2 支持 `tools.external` 和 `tools.bundled`，按 `references/manifest.md` 声明。不要写 `source`、`permissions`、`cli` 或 `scripts.external`。
9. 内置能力 ID 必须来自 `list_builtin_capabilities`。外部 Skill 使用 `global/<name>` 或 `project/<name>` 完整 ID。MCP `requires` 和 `prefers` 都可在依赖项中提供 `install` JSON 配置，Agent 安装时会在指定作用域注册配置，并以该 MCP server ID 覆盖该作用域中已有的同 ID 配置；Agent 安装会强制启用服务，`trusted` 默认设为 `true`，JSON 显式 `trusted: false` 时保留。没有 `install` 时按依赖作用域检查是否已有可用服务，缺少的必需依赖会显示提醒。不得在 Agent 包中写入凭证。外部 Tool 包使用 `tools.external` 的 `global/<id>` 或 `project/<id>` 完整 ID；Agent 自带工具放 `tools.bundled`，无需独立安装。包内方法放 `skills.bundled`，包内脚本放 `scripts.bundled`，声明的目录必须真实存在且含有资源文件。
10. 文件工具的 `/` 是当前项目根目录，不是操作系统盘符。要写到项目里，使用 `/filename.html` 或 `/subdir/index.html`。
11. 需要固定模型时，使用 `model: {profile: "本机唯一 Profile 名称", id: "模型 ID"}`。Profile 名称在系统内唯一且匹配不区分大小写。`id` 必须是该 Profile 的默认模型或已登记模型。`profile` 留空字符串表示沿用当前运行端点，只选择 `id` 中的模型。省略 `model` 时，直接模式继承当前对话模型，委派模式继承父运行模型。旧版字符串格式仅为已有 Agent 提供兼容读取，新 Agent 应使用对象格式。不得把 API Key 或端点凭证写进 Agent 包。

需要写文件时，至少允许：

```yaml
native:
  allow:
    - read_file
    - glob
    - write_file
    - edit_file
```

可选 native 工具只有：`ls`、`read_file`、`glob`、`grep`、`write_file`、`edit_file`、`delete`、`execute`、`task`、`write_todos`。`write_todos` 用于维护当前 Run 的任务清单。历史 manifest 中的 `delete_file` 会兼容映射为 `delete`。一般不要给专家 `task`；当前运行时也会阻止专家再委派。

## 安装 Agent

在 HyperAgent 中打开 **设置 → Agents**。

1. 选择安装范围：**全局** 或 **项目**。内置范围只读，不能往里面安装。
2. 点添加，选择 **本地目录** 或 **Git 仓库**。
3. 本地安装时，选中包含 `AGENT.md` 的那个目录，不要选它的上级目录。
4. Git 安装时填写仓库 URL；Agent 在子目录里时再填子目录。
5. 同名已存在时，确认覆盖；否则会保留旧版本。
6. 安装成功后，清单里应能看到该 Agent，状态为可用。

解析优先级是 **项目 > 全局 > 内置**。删掉覆盖项后，会回到下一层同名版本。

已排队的 Run 使用安装当时冻结的快照；之后再改 `AGENT.md` 只影响新的 Run。

## 在对话里使用

1. 打开一个项目对话。
2. 在输入框工具栏点 **选择 Agent**。
3. 找到刚安装的 Agent。名称过长会省略，悬停可看 `description`。
4. 点右侧单选框 **直接运行**，或勾选 **允许委派**；委派可同时勾选多个专家。
5. 发送任务。提示词要写清目标，必要时写明交给哪个专家、不要做什么。

`直接运行`：本轮由该专家作为主 Agent 执行；一次只能选一个。
`允许委派`：主 Agent 保留控制权，把勾选的专家注册为 `task` 目标。可以勾选多个，由主 Agent 按任务选择调用；也可以一个都不调用。

编写 `description` 时写成“何时该交给它”，不要写成广告。委派模式默认不挂 `general-purpose` 工人。若在 Settings → Agents 打开该开关，主模型可能先调它而不是专家；测专家路由时请保持关闭。简单日常任务不必做成 Agent。

## 验收

安装前先确认：

- 目录名与 `name` 一致
- `AGENT.md` 能被 HyperAgent 解析，而不是只有 Markdown 预览看起来正常
- YAML 无重复键，`capabilities`、`skills`、`scripts` 是完整映射，依赖 ID 与作用域有效
- `scripts.bundled` 路径确实存在。没有 `install` 配置的 required MCP 依赖必须可用；缺失依赖必须在报告中列明
- 正文能单独看懂交付物，不依赖未声明的工具
- 若目标是生成文件，清单里已允许 `write_file`，且项目权限不是纯聊天

安装后用一个真实小任务跑通：能被选中、能开始 Run、需要写文件时确实写出文件。失败时先看设置页的无效原因，再看 Run 时间线，不要先加更长的提示词。
