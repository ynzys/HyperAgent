# MCP Configuration Contract

The capability builder registers an existing MCP server. It does not generate, deploy, or host MCP server source code.

Use `register_mcp_server` only with the user's server ID and connection details. The current tool accepts `stdio`, `sse`, and `streamable_http`; stdio uses a command and argument list, while remote transports use a URL. The registration tool does not accept environment variables or headers, and it rejects credentials embedded in startup arguments or URL query parameters. Inspect the requested scope before registration. A server ID that already exists is rejected by default. Set `replace_existing: true` only when the user explicitly authorizes replacing that server configuration.

Registration always saves the server as disabled and untrusted. The user configures secrets, tests the connection, reviews trust, and enables the server in MCP Settings. Never claim a server was tested or activated based only on successful registration.

Scope defaults to the active project. Web users may manage only their active project. Web administrators may use global scope when authorized. Desktop users may manage project or global configuration.

Custom local stdio server code is outside this Agent's current scope. Remote HTTP/SSE/Streamable HTTP server configuration is supported for existing deployments. Creating and deploying a remote server is a separate development task.
