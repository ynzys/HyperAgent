# HyperAgent CLI 本地工具设计

状态：本地 CLI 支持结构化 Tool 包和直接注册的普通 CLI。Agent 可通过 `tools.bundled` 声明结构化包或直接 CLI 入口。

## 工具接口

结构化本地工具的模型接口是具名工具、描述和 JSON Schema，执行定义由 `tool.json` 声明。普通 CLI 注册只保存可执行文件路径和用途说明，模型通过通用 `args: string[]` 传入 argv。注册时不执行 CLI；模型需要了解用法时可传入 `--help`，把返回文本作为参考，不将其解析成 Schema。

```json
{
  "schema_version": 2,
  "id": "video-tools",
  "version": "1.0.0",
  "description": "Video project tools",
  "tools": [{
    "name": "prepare_video",
    "description": "Build and preview a video project",
    "input_schema": {
      "type": "object",
      "properties": {"project": {"type": "string"}},
      "required": ["project"],
      "additionalProperties": false
    },
    "cli": {
      "executable": "python",
      "args": ["{package_root}/scripts/video_cli.py", "prepare"],
      "working_directory": "project"
    },
    "timeout_seconds": 1200
  }]
}
```

HyperAgent 使用 `shell=False` 和参数数组启动进程。参数中的 `{package_root}` 与 `{project_root}` 由 Runtime 从已安装包目录和当前项目解析。输入以 UTF-8 JSON 对象写入 stdin，stdout 必须返回一个 JSON 值，诊断写入 stderr。CLI 不需要处理统一的 `tool` 字段分发。

工具保持 Schema 校验、1 MiB 输入限制、256 KiB stdout/stderr 限制、64 层 JSON 限制、1 到 1800 秒超时、取消和进程树终止。`working_directory` 可设为 `package` 或 `project`。Agent 包 CLI 应通过自己的 `__file__` 定位包资源，项目读写使用当前工作目录。HyperAgent 不向 CLI 注入 Agent 根目录或项目根目录环境变量。

## Agent 自带工具

Agent 的 `tools.bundled` 可以声明包内结构化 Tool 目录或 CLI 入口文件。HyperAgent 安装 Agent 包后，Run 从已安装 Agent 包内解析并执行这些 CLI。普通 CLI 注册保存在 HyperAgent 的全局或项目工具注册信息中，CLI 文件留在原位置。

独立 Tool 仍可按全局或项目作用域安装，Agent 通过 `tools.external` 引用。Agent 随包 Tool 与独立 Tool 共享同一 Schema 校验器、CLI Runner、审批、取消与事件记录。

## 安全与权限

- CLI 按当前用户权限运行，JSON Schema 和子进程隔离不构成沙箱。Tool 安装仍需用户信任，调用沿用现有审批和 `run_agent_script` 权限。
- 命令与参数来自已安装清单，拒绝任意命令拼接，也不经 shell。
- 可执行文件路径必须是 PATH 命令或包内相对路径。包内路径穿越、链接逃逸和缺失文件在安装/注册时拒绝。
- Web Runtime 不执行本地 CLI 工具，仍使用配置的 MCP。
- MCP、原生 HyperAgent 工具与静态内置能力继续使用各自机制。

## 迁移

结构化 Tool 包继续使用 schema version 2 `tool.json`。普通 CLI 注册不要求该文件，也不从 `--help` 推断 Schema。Agent 的 `tools.bundled` 兼容结构化目录和直接 CLI 入口文件。
