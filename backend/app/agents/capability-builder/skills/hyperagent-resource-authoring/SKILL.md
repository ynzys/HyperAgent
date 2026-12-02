---
name: hyperagent-resource-authoring
description: Creates complete, valid HyperAgent Skill and Agent packages or registers an existing MCP server configuration. Use when the user asks to build, modify, validate, or install one of these resources.
---

# HyperAgent Resource Authoring

Use this Skill for resource creation and updates. It defines the repository-specific contracts. The user controls package depth, so include only files that support the requested outcome.

## Workflow

1. Identify whether the request is for a Skill, an Agent, or configuration of an existing MCP server.
2. Confirm the resource name, purpose, scope, and requested depth when any are unclear.
3. Read the applicable reference in this Skill and inspect same-name resources only in the requested scope. Inspect only the resource catalogs needed for the requested type and declared dependencies. For Agent capabilities, use `list_builtin_capabilities`; for external Skill and MCP dependencies, inspect their catalog in the declared scope. On Web, non-administrators must use project scope and cannot list or read distribution Agents.
4. Build or update the complete file tree in the project authoring directory. Keep unrelated files intact when editing an existing package.
5. Check manifest syntax, exact frontmatter fields and types, package paths, dependency ID formats and availability, tool declarations, and internal links. Distinguish a valid package from one whose required runtime dependencies are unavailable. For a core script, use at most one focused smoke test when execution is authorized and needed.
6. Install a new complete Skill or Agent package, or update an existing package, exactly once after staging is final. The Manager validates and registers the package. Do not copy files to installed resource directories manually or mutate the resource again after a successful package operation.
7. Treat the successful install result as the registration check. Report what was and was not tested.

## Package Handling

- A Skill is a directory with `SKILL.md` as its entry point. Add `references/`, `scripts/`, `assets/`, or templates only when needed.
- An Agent is a directory with a schema version 2 `AGENT.md`. It may bundle Skills and scripts using manifest-relative paths.
- A full package must be installed from its directory or ZIP. `create_skill` only saves `SKILL.md` and does not carry package resources.
- For a new full Skill package, use `install_skill` once after all package files are ready. To update an existing Skill, use `update_skill` once with the complete replacement package. Never use `execute`, `write_file`, or `edit_file` to copy files into `.hyperagent/skills`.
- Both `update_skill` and `update_agent` replace the entire installed package and remove files omitted from the replacement. Do not call another resource mutation after a successful package install or update.
- New packages use `replace_existing=false`. Before replacing an existing Skill or Agent, explain that files omitted from the replacement are removed and proceed only with explicit user authorization. MCP registration also rejects an existing ID by default. Set its `replace_existing=true` only when the user explicitly authorizes replacing that configuration.
- Package directory sources may be relative to the active project on Web and Desktop. For install/update tools, pass `.hyperagent/...` without a leading slash. File tools use `/.hyperagent/...` to address the same project path. Web paths must resolve inside that project. Desktop also accepts absolute local paths. Web global scope is available only to an authorized administrator.
- Never put API keys, passwords, tokens, or other secrets in package files.

## Validation

Validate structure and references before installation. The Manager performs deterministic format checks, but Skill and Agent package installation does not guarantee that runtime dependencies are present, enabled, or trusted. Check external Skill, MCP, and built-in capability references against the available catalogs, and report unmet prerequisites. Do not install dependencies, create a broad test suite, or run browser-based checks unless the user requests them. A single representative smoke test for a core script is appropriate only when execution is authorized and useful. A structurally valid package is not proof that its task behavior works.

For exact Skill and Agent contracts, read `references/skill-package.md` and `references/agent-manifest.md`. For MCP registration boundaries, read `references/mcp-configuration.md`.
