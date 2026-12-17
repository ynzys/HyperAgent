---
name: hyperagent-resource-authoring
description: Creates complete, valid HyperAgent Skill, Agent, and structured local Tool packages, registers MCP dependencies declared by Agent packages, or registers an existing MCP server configuration. Use when the user asks to build, modify, validate, or install one of these resources.
---

# HyperAgent Resource Authoring

Use this Skill for resource creation and updates. It defines the repository-specific contracts. The user controls package depth, so include only files that support the requested outcome.

## Workflow

1. Identify whether the request is for a Skill, an Agent, a structured local Tool, or standalone configuration of an existing MCP server. Agent packages may declare MCP install configurations.
2. Confirm the resource name, purpose, scope, and requested depth when any are unclear.
3. Read the applicable reference in this Skill and inspect same-name resources only in the requested scope. Inspect only the resource catalogs needed for the requested type and declared dependencies. For Agent capabilities, use `list_builtin_capabilities`; for external Skill, Tool, and MCP dependencies, inspect their catalog in the declared scope. On Web, non-administrators must use project scope and cannot list or read distribution Agents.
4. Build or update the complete file tree in the project authoring directory. Before creating a Tool package, check its staging directory with `ls`. If it exists, read its manifest and declared CLI entry points, then repair the package in place with file tools. If it does not exist, use `create_tool` once to generate the manifest and package files, then inspect the staging files. Keep unrelated files intact when editing an existing package.
5. Check manifest syntax, exact frontmatter fields and types, package paths, dependency ID formats and availability, tool declarations, and internal links. Distinguish a valid package from one whose required runtime dependencies are unavailable. For a core script, use at most one focused smoke test when execution is authorized and needed.
6. Install a new complete Skill, Agent, or Tool package, or update an existing package, exactly once after staging is final. The Manager validates and registers the package. Do not copy files to installed resource directories manually or mutate the resource again after a successful package operation.
7. Treat the successful install result as the registration check. Report what was and was not tested.

## Package Handling

- A Skill is a directory with `SKILL.md` as its entry point. Add `references/`, `scripts/`, `assets/`, or templates only when needed.
- An Agent is a directory with a schema version 2 `AGENT.md`. It may bundle Skills, scripts, structured Tool packages, and direct CLI entrypoints using manifest-relative paths. Declare external Tool dependencies under `tools.external` and Agent-owned entries under `tools.bundled`.
- A Tool bundled under an Agent's `tools.bundled` belongs to that Agent package. It can be a structured directory with `tool.json` or a direct Python/Node.js script or executable entrypoint. Direct entrypoints expose a generic `args: string[]` interface. Register or replace the complete Agent package with `install_agent` or `update_agent`. `builtin:agent-management` governs these Agent package operations. Use `builtin:tool-management` and `create_tool`/`install_tool`/`update_tool` only for independent structured Tool packages shared outside an Agent.
- A structured local Tool is a directory with a schema v2 `tool.json`, JSON Schema inputs, and fixed CLI command definitions. A directly registered CLI uses a generic argument-array interface and does not need a `tool.json`. Local CLI execution is Desktop-only and runs as the current user.
- `create_tool` validates and writes a new Tool package to the project authoring directory. Existing staging packages and recoverable validation failures return structured results. Follow `next_step`, repair with file tools, and do not repeat the same create call. It does not install or execute code. Review the package, then use `install_tool` once.
- A full package must be installed from its directory or ZIP. `create_skill` only saves `SKILL.md` and does not carry package resources.
- For a new full Skill package, use `install_skill` once after all package files are ready. To update an existing Skill, use `update_skill` once with the complete replacement package. Never use `execute`, `write_file`, or `edit_file` to copy files into `.hyperagent/skills`.
- Both `update_skill` and `update_agent` replace the entire installed package and remove files omitted from the replacement. Do not call another resource mutation after a successful package install or update.
- Install Tool packages with `install_tool` and update them with `update_tool`. New and replaced packages are trusted and enabled by default. Tell the user CLI code runs with current-user permissions and inherits HyperAgent's process environment. The user can revoke trust or disable the package in Tool Settings.
- New Skill, Agent, and Tool packages use `replace_existing=false`. Before replacing an existing Skill or Agent package, explain that files omitted from the replacement are removed and proceed only with explicit user authorization. Standalone MCP registration rejects an existing server ID unless `replace_existing=true`. Agent MCP installation uses the `install` object's MCP server ID and target scope, replacing an existing configuration with that same ID and scope. The Agent package name does not affect MCP replacement.
- Package directory sources may be relative to the active project on Web and Desktop. For install/update tools, pass `.hyperagent/...` without a leading slash. File tools use `/.hyperagent/...` to address the same project path. Web paths must resolve inside that project. Desktop also accepts absolute local paths. Web global scope is available only to an authorized administrator.
- Never put API keys, passwords, tokens, or other secrets in package files.

## Validation

Validate structure and references before installation. Agent installation registers MCP configurations declared under `capabilities.mcp.requires` and `capabilities.mcp.prefers` when they include an `install` object. It does not install server software or test connectivity. Check external Skill, MCP, and built-in capability references against the available catalogs, report unmet prerequisites that have no install object, and never put credentials in package files. Do not create a broad test suite or run browser-based checks unless the user requests them. A single representative smoke test for a core script is appropriate only when execution is authorized and useful. A structurally valid package is not proof that its task behavior works.

For exact Skill, Agent, and Tool contracts, read `references/skill-package.md`, `references/agent-manifest.md`, and `references/tool-package.md`. For MCP registration boundaries, read `references/mcp-configuration.md`.
