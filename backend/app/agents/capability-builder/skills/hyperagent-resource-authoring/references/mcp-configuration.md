# MCP Configuration Contract

The capability builder has separate paths for registering an MCP server directly and installing an MCP dependency with an Agent. It does not generate, deploy, or host MCP server source code.

## MCP registration paths

- Installing or updating an Agent with an MCP `install` object calls `McpManager.import_document`.
- Importing an MCP JSON document in MCP Settings calls the same `McpManager.import_document` path. File-based JSON import uses `import_file`, which applies the same MCP JSON normalization.
- Adding or editing one server in MCP Settings uses `McpManager.upsert`.
- Calling the capability builder's `register_mcp_server` tool applies additional input checks, then calls `McpManager.upsert`.

Agent MCP install and MCP Settings JSON document import use the same MCP JSON validation path. Agent installation forces `enabled: true`; `trusted` defaults to `true` and an explicit `trusted: false` is preserved. MCP Settings document import applies the JSON defaults, so explicit `enabled: false` and `trusted: false` are preserved there. Both paths register configuration only. They do not test connectivity or install the server program.

## Direct MCP tool

Use `register_mcp_server` for a standalone MCP task when the user supplies the server ID and connection details. The tool accepts `stdio`, `sse`, and `streamable_http`. It does not accept `env` or `headers`, rejects credentials detected in startup arguments, and rejects URL query parameters or fragments. Direct registration saves the server disabled and untrusted. The user can configure secrets, test the connection, review trust, and enable it in MCP Settings.

These additional checks apply to the direct tool path. Agent MCP JSON installation follows the JSON import rules above and accepts standard MCP JSON fields such as `env` and `headers`. Never put literal credentials in an Agent package, including environment values, headers, startup arguments, or URL query parameters. Use environment references such as `${API_TOKEN}` and have the user configure the actual secret in MCP Settings. MCP JSON validation rejects URL usernames and passwords.

For standalone MCP registration, inspect the target scope first. An existing server ID is rejected unless the user authorized replacement and `replace_existing=true` is used. Agent MCP installation replaces a configuration when the target scope and server ID match. Never claim a server was tested based only on successful registration.

For an Agent package, `capabilities.mcp.requires` and `capabilities.mcp.prefers` entries may contain an `install` object with an `mcpServers` document containing only that entry's server. The scope defaults to the Agent installation scope and can be set to `global` or `project`.

Web users may manage only their active project. Web administrators may use global scope when authorized. Desktop users may manage project or global configuration.

Custom local stdio server code is outside this Agent's current scope. Remote HTTP/SSE/Streamable HTTP server configuration is supported for existing deployments. Creating and deploying a remote server is a separate development task.
