# Agent Manifest Contract

HyperAgent Agent packages use a directory containing `AGENT.md`. The manifest must use `schema_version: 2`, and the directory name must match the lowercase kebab-case `name`. `version` must follow SemVer 2.0.0. `description` tells the parent Agent when this specialist should be selected. The Markdown body contains the specialist's own execution instructions and must be non-empty.

Allowed frontmatter fields are `schema_version`, `name`, `version`, `description`, `model`, `capabilities`, `skills`, `scripts`, `tools`, and `max_turns`. Unknown fields are rejected. Do not add `source`, `permissions`, `cli`, or `scripts.external`.

Use this v2 structure. `capabilities`, `skills`, `scripts`, and `tools` are mappings, not flat lists.

```yaml
---
schema_version: 2
name: project-specialist
version: 0.1.0
description: Handles a clearly scoped project task when the parent delegates it.
capabilities:
  inherit: parent
  native:
    allow:
      - read_file
      - glob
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
tools:
  external:
    requires: []
    prefers: []
  bundled: []
max_turns: 60
---

Write the Agent's execution instructions here.
```

For packages created by the capability builder, preserve every mapping group shown in the canonical example and use empty lists when a group has no entries. The runtime accepts omitted optional groups for compatibility, but the authoring standard always emits the full structure. Never replace a mapping with a list such as `capabilities: [read_file, write_file]` or `skills: [skills/method]`.

The optional `model` field selects a model Profile and model ID using one object shape. Omit it to inherit the current conversation's effective endpoint and model in direct mode, or the parent Run's model in delegate mode. When present, `profile` is the unique name of a Model Profile configured on this HyperAgent installation and `id` is the default or a registered model ID for that Profile. An empty `profile` reuses the inherited endpoint while selecting the specified configured model ID.

```yaml
model:
  profile: "Company OpenAI Compatible"
  id: "reasoning-model"
```

```yaml
model:
  profile: ""
  id: "reasoning-model"
```

The directly selected Agent uses its declared model selection for the whole Run. A delegated Agent uses its own selection for its child model. Model API keys and endpoint credentials remain in the local Model Profile and must never be included in Agent package files. The runtime resolves the Profile name when the Run starts, then freezes the selected Profile and model for that Run.

The native tool allowlist may contain only `ls`, `read_file`, `glob`, `grep`, `write_file`, `edit_file`, `delete`, `execute`, `task`, and `write_todos`. Grant only tools required for the described work. A profile cannot expand the parent Run's permissions. Do not grant `task` to a new Agent because recursive delegation is not supported. `write_todos` lets an Agent maintain the current Run's checklist. Avoid `execute` unless command execution is essential and the user accepts the host-shell permission model.

Built-in capabilities must use IDs returned by `list_builtin_capabilities`. External Skill IDs must use `global/<name>` or `project/<name>` and must refer to an installed Skill in that scope. MCP dependencies use a server ID and may declare `scope: global` or `scope: project`. Both `requires` and `prefers` entries may include an `install` object containing a standard MCP JSON document with an `mcpServers` mapping that contains only that entry's server ID. Agent installation registers the configuration in the selected scope, forces it enabled, and defaults trust to true while preserving an explicit `trusted: false`. It replaces an existing configuration only when both target scope and MCP server ID match. The Agent package name does not affect MCP replacement. Without `install`, configuration is left alone and unavailable required dependencies are reported. Registration does not install the server program or test connectivity. Never include credentials in the Agent package. External Tool references use `global/<id>` or `project/<id>`. Required external Tools must be registered, trusted, and enabled. Bundled Tools may reference either a structured Tool directory with a schema v2 `tool.json` or a direct `.py`, `.pyw`, `.js`, `.mjs`, `.cjs`, `.exe`, or `.com` CLI entrypoint inside the Agent package. A direct entrypoint receives a generic `args: string[]` interface. Bundled Skills and scripts also use Agent-relative paths. Every bundled Skill path must contain a valid `SKILL.md`; every bundled script path must be an existing directory containing the required files. Required dependencies prevent startup when missing or unavailable. Optional dependencies must be described as degradable. Local CLI Tools run only in Desktop Runtime.

Set `max_turns: 60` by default. Lower values need a task-specific reason because tool planning, construction, and validation may require multiple model turns.
