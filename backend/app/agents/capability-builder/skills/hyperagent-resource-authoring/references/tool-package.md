# Structured local CLI Tool package

A directly registered ordinary CLI does not need this package file. HyperAgent stores its executable registration separately and exposes one generic tool accepting `args: string[]`. Registration does not run the CLI. The model may request `--help` through that same tool and use returned text as reference when supported. This page describes structured Tool packages where each operation has a JSON Schema.

A Tool package exposes one or more JSON Schema-described tools backed by fixed CLI commands. HyperAgent validates each call, starts the declared process without a shell, and passes the arguments as one UTF-8 JSON object on stdin. The CLI writes one JSON value to stdout and diagnostics to stderr.

## Package layout

```text
media-tools/
  tool.json
  scripts/cli.py
```

`tool.json` uses schema version 2:

```json
{
  "schema_version": 2,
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
      "cli": {
        "executable": "python",
        "args": ["{package_root}/scripts/cli.py", "search_media"],
        "working_directory": "project"
      }
    }
  ]
}
```

Use lowercase kebab-case package IDs and Python-style tool names. Each package may define up to 32 tools. Inputs must use a valid JSON Schema Draft 2020-12 object schema. Remote `$ref` values are rejected. `cli.executable` may be `python`, a command available on `PATH`, or a package-relative executable file. `cli.args` is a fixed array from the manifest. The model cannot change the command or add arguments. `working_directory` is `package` or `project` and defaults to `package`. Agent-bundled CLIs should use `project` when they operate on the active workspace. Python CLIs can locate their Agent package through `__file__`.

## CLI protocol and runtime limits

The runtime starts the declared command with `shell=False`, sends only the validated argument object on stdin, and requires one JSON value on stdout. Write diagnostics to stderr and return a nonzero exit code on process failure. Do not write credentials or other secrets into the package. Tool calls use their declared timeout, with a default of 120 seconds and a maximum of 1800 seconds, a 1 MiB input limit, a 256 KiB stdout/stderr limit, and a 64-level JSON nesting limit. Cancellation terminates the CLI process tree.

CLI tools run with the current user's permissions and inherit the HyperAgent process environment. JSON Schema validation and process separation are not a sandbox. Install only trusted code. Local CLI tools run only in Desktop Runtime.

## Agent declaration

An Agent references an installed package or bundles it inside its own package:

```yaml
tools:
  external:
    requires: [project/media-tools]
    prefers: []
  bundled:
    - tools/media-tools
```

An Agent may list a structured Tool directory or a direct Python/Node.js script or `.exe`/`.com` entrypoint under `tools.bundled`. A direct entrypoint uses the generic `args: string[]` interface and does not need `tool.json`. External structured packages must be installed, trusted, and enabled in the specified scope. Both forms are exposed only to the Agent that declares them.

On Desktop, a user may also select an enabled, trusted package in the chat composer for the current conversation. The selection stays active until cleared and is carried into each Run's capability snapshot. Agent-declared packages continue to load according to the Agent manifest.

New and updated packages install trusted and enabled by default. The user can revoke trust or disable a package in Tool Settings. Runtime assembly still requires an explicit chat selection or an Agent manifest declaration.

## Creating a package with Capability Builder

Before calling `create_tool`, check `/.hyperagent/authoring/capability-builder/<package-id>/` with `ls`. If the directory exists, read `tool.json` and the declared CLI files, repair them in place, then install the reviewed package. Do not call `create_tool` again for that ID.

For a new package, call `create_tool` with the package ID, semantic version, description, tool definitions, and a `files` mapping from package-relative paths to UTF-8 text. Include each CLI entry point and support file in that mapping. The tool writes `tool.json` and those files under `.hyperagent/authoring/capability-builder/<package-id>/`, then validates the package without executing it. Review or edit the staged files before calling `install_tool` with the returned project-relative `source` path.
