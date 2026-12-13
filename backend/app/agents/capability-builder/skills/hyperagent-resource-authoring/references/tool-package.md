# Structured local Tool package

A Tool package is trusted Python code exposed to an Agent as one or more JSON Schema-described tools. The runtime executes each handler as a child process with the current user's permissions and the HyperAgent process environment. Environment variables, including credentials available to HyperAgent, are readable by the handler. Installation does not execute the handler.

## Package layout

```text
media-tools/
  tool.json
  scripts/search.py
```

`tool.json` uses this shape:

```json
{
  "schema_version": 1,
  "id": "media-tools",
  "version": "1.0.0",
  "description": "Search the approved media catalog",
  "tools": [
    {
      "name": "search_media",
      "description": "Find media matching a query",
      "input_schema": {
        "type": "object",
        "properties": {"query": {"type": "string", "minLength": 1}},
        "required": ["query"],
        "additionalProperties": false
      },
      "handler": "scripts/search.py"
    }
  ]
}
```

Use lowercase kebab-case package IDs and Python-style tool names. Each package may define up to 32 tools. Inputs must use a valid JSON Schema Draft 2020-12 object schema. Remote `$ref` values are rejected. Handler paths must be package-relative `.py` files and cannot traverse outside the package. Optional `timeout_seconds` defaults to 120 and may be set up to 1800 seconds for long-running media or project tools.

## Handler contract

The runtime starts the declared file with the current Python interpreter. It sends one UTF-8 JSON object to stdin:

```json
{"tool":"search_media","arguments":{"query":"river delta"}}
```

The handler writes exactly one JSON value to stdout. Write diagnostics to stderr and exit nonzero on failure. Do not write credentials or other secrets into the package. Tool calls use their declared timeout, with a default of 120 seconds and a maximum of 1800 seconds, a 1 MiB input limit, a 256 KiB stdout/stderr limit, and a 64-level JSON nesting limit. Cancellation terminates the handler process tree. Agent-bundled tools also receive the active project root and their installed Agent package root through the product-prefixed `PROJECT_ROOT` and `AGENT_ROOT` environment variables.

## Agent declaration

An Agent may reference an installed package or include one inside its own package:

```yaml
tools:
  external:
    requires: [project/media-tools]
    prefers: []
  bundled:
    - tools/media-tools
```

External packages must be installed, trusted, and enabled in the specified scope. Bundled packages are validated with the same manifest and handler rules, and stay inside the Agent package. Both forms are exposed only to the Agent that declares them.

On Desktop, a user may also select an enabled, trusted package in the chat composer for the current conversation. The composer filters by package and tool name. The selection stays active until cleared and is carried as `tool:<scope>/<id>` into each Run's capability snapshot. With no selection, standalone chat does not receive local Tool packages. Agent-declared packages continue to load according to the Agent manifest.

New and updated packages install trusted and enabled by default. The user can revoke trust or disable a package in Tool Settings. The runtime still requires an explicit chat selection or an Agent manifest declaration before any Run receives the package.

## Creating a package with Capability Builder

Before calling `create_tool`, check `/.hyperagent/authoring/capability-builder/<package-id>/` with `ls`. If the directory exists, read `tool.json` and its handler files, repair them in place, then install the reviewed package. Do not call `create_tool` again for that ID.

For a new package, call `create_tool` with the package ID, semantic version, description, tool definitions, and a `files` mapping from package-relative paths to UTF-8 text. Put each declared Python handler and any support files in that mapping. The tool writes `tool.json` and those files under `.hyperagent/authoring/capability-builder/<package-id>/`, then runs the same package validator used during installation. It never executes handler code. A collision or validation error is returned as structured JSON with a recovery action so the Agent can inspect and correct the staging package. Review or edit the staged files before calling `install_tool` with the returned project-relative `source` path.
