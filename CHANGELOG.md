# Changelog

## Unreleased

- `nexus_explain_repository` returns `cleanup_policy_criteria`: the format, notes and criteria (`lastBlobUpdated`, `lastDownloaded`, `releaseType`, `assetRegex`, `retain`) of each cleanup policy applied to the repository. A policy the account can't read keeps its name, with `criteria: null`.
- `nexus_generate_inventory_json` lists cleanup policies as objects with format, notes and criteria instead of names only.
- `nexus://cleanup-policies` returns the criteria Nexus sends as flat `criteria*` and `retain` fields; before, `criteria` was always empty.
- `nexus_explain_repository` lists a repository's cleanup policy names even when `/v1/cleanup-policies` is denied; before, the list was empty.

## 0.2.1 - 2026-11-04

- Tool descriptions say what each tool returns, when to use it instead of a sibling tool, and how it fails; every parameter has a schema description, and `nexus_audit_repository_content` limits are in its schema.

## 0.2.0 - 2026-11-04

- Write tools (`nexus_delete_repository`, `nexus_run_task`) are listed only with `NEXUS_MCP_MODE=admin` and `NEXUS_MCP_ENABLE_WRITE_TOOLS=true`; `nexus_api_call` only with `NEXUS_MCP_ENABLE_RAW_API=true`. Read-only deployments list 12 tools.
- Every tool declares `readOnlyHint`, `destructiveHint`, `idempotentHint` and `openWorldHint`.
- The server starts without `NEXUS_URL`; tool calls report that Nexus is not configured.
- Server instructions are sent to clients on initialization.
- `nexus_understand_architecture` returns an inventory overview (object counts, repositories by format and type, blob store usage, group members, offline repositories) instead of repeating `nexus_explain_storage_strategy`.
- Removed `nexus_generate_terraform_context` and `nexus_generate_puppet_context`: they returned three fields per repository in shapes no Terraform provider or Puppet module reads (the Puppet one also failed in the 0.1.x image, which lacked PyYAML). Use `nexus_generate_inventory_json`.
- Removed unregistered migration, comparison and asset helpers and the settings only they used: `NEXUS_TARGET_*` and `NEXUS_MCP_MAX_PAGE_SIZE`.
- `NEXUS_ALLOWED_HOSTS` defaults to the host of `NEXUS_URL` instead of `localhost,127.0.0.1`.
- Graph tools reuse one Knowledge Graph build for `NEXUS_MCP_GRAPH_TTL_SECONDS` (default 60; `0` rebuilds on every call) instead of crawling Nexus on every call.
- Published in the MCP Registry as `io.github.oomchiller/nexus-mcp-server`; the image carries the `io.modelcontextprotocol.server.name` label. GitHub releases carry the image digest.
- Dependencies have upper bounds; resolution excludes releases newer than two weeks.

## 0.1.1 - 2026-10-30

- `NEXUS_CA_BUNDLE` and `NEXUS_TARGET_CA_BUNDLE` (CLI `--ca-bundle`) trust a private CA from a PEM file, so TLS verification can stay on; the server still ignores `SSL_CERT_FILE`.
- A missing or invalid bundle, or a bundle with verification disabled, stops the server at startup; the error names the variable and path, never other settings.

## 0.1.0 - 2026-10-30

First public beta.

- 17 MCP tools for Nexus observation, inventory, audit, documentation, IaC context, OpenAPI discovery and gated admin actions.
- `readonly` mode by default; writes need `NEXUS_MCP_MODE=admin` and `NEXUS_MCP_ENABLE_WRITE_TOOLS=true`.
- `NEXUS_MCP_ENABLE_PROMPTS` and `NEXUS_MCP_ENABLE_RESOURCES` switch off prompts and resources for multi-instance gateways.
- All instance settings can be supplied through the environment.
- Container image `ghcr.io/oomchiller/nexus-mcp-server` for `linux/amd64` and `linux/arm64`, built from `uv.lock`, running as an unprivileged user over stdio.
- Single-object helpers return `None` only for `404`; other Nexus failures propagate.
- Removed unpopulated graph types `Capability`, `AFFECTS_REPOSITORY` and `AFFECTS_BLOBSTORE`.
