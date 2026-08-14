# HyperAgent MCP Security Upgrade Backlog

Status: deferred by product decision on 2026-08-14.

## Current policy

- Managed remote MCP configurations may store a literal HTTP header value, such as `Authorization=Bearer <token>`, in the local `servers.json`.
- Settings masks sensitive header values by default. The value is not copied into SQLite, Run capability snapshots, event streams, or ordinary MCP catalog responses.
- `${ENV_VAR}` remains supported for users who already manage credentials outside HyperAgent.

This keeps remote MCP setup compatible with common MCP configuration and makes local debugging direct. It is not encrypted at rest, so `servers.json` must not be committed, exported, or shared with its secrets intact.

## Future upgrade

Replace literal sensitive header persistence with a Windows credential-backed `secretRef` implementation:

1. Keep the Settings form unchanged: users still enter `Authorization=Bearer <token>`.
2. Store the sensitive portion with Windows Credential Manager and/or DPAPI, not in `servers.json`.
3. Persist only a stable reference in `servers.json`.
4. Resolve that reference in the HyperAgent MCP client immediately before composing the remote HTTP request.
5. Support secret rotation, explicit deletion, migration of existing literal headers, and clear diagnostics for a missing reference.

The remote MCP server requires no change. It will still receive the same `Authorization` header; only HyperAgent's local credential persistence changes.
