# Architecture

This repository implements a Nexus-specific MCP server. The code should stay focused on Sonatype Nexus Repository Manager and should not grow into a generic infrastructure platform.

## Runtime Entry Point

`src/nexus_mcp_server/server.py` loads settings, then `create_server()` builds a FastMCP server with the packaged `instructions.md` as server instructions, registers tools by settings (`register_tools()`), registers resources and prompts unless `NEXUS_MCP_ENABLE_RESOURCES` or `NEXUS_MCP_ENABLE_PROMPTS` is `false`, and runs the selected transport.

The Nexus client is created on first use. Without `NEXUS_URL` the server still starts and lists its tools; each call then fails with a `ConfigurationError` that names the missing variable. Registries and clients can therefore inspect the server without credentials.

Transports: stdio (default), Streamable HTTP and SSE via `--transport`, bound to `--host`/`--port` (loopback by default, no authentication).

Not implemented:

- Hosted HTTP service with authentication.
- Background worker process.

## Module Responsibilities

### `config`

Owns runtime settings loaded from environment variables and optional `.env`.

Implemented settings include:

- source Nexus URL, Basic Auth credentials, TLS verification and CA bundle, timeout, and allowed hosts;
- optional target Nexus URL, Basic Auth credentials and CA bundle;
- MCP mode and enablement flags for raw API and write tools;
- response-size and page-size limits.

Current limitation:

- Token fields are not implemented.

### `nexus_client`

Owns HTTP communication with Nexus.

Responsibilities:

- normalize base URL;
- validate configured source/target hostnames against `NEXUS_ALLOWED_HOSTS`;
- configure `httpx.AsyncClient`;
- apply Basic Auth when username and password are present;
- retry transient `429`, `502`, `503`, and `504` responses;
- map HTTP status codes to Nexus-specific exceptions;
- enforce maximum response size;
- expose pagination helpers for `continuationToken` endpoints.

Important boundary:

- `request()` rejects absolute URLs. Callers must pass paths relative to the configured Nexus base URL.

### `tools`

Contains low-level Nexus API helpers and admin/raw API wrappers.

Implemented helper areas:

- repositories;
- blob stores;
- components;
- tasks;
- system;
- security;
- cleanup policies, routing rules, content selectors;
- documentation/audit reports;
- raw API;
- admin operations.

Important distinction:

- A function under `src/nexus_mcp_server/tools` is not automatically an MCP tool. Only functions registered in `server.py` are exposed to MCP clients.

### `knowledge_graph`

Builds an in-memory graph of Nexus objects and relationships.

Current entities:

- `NexusInstance`
- `Repository`
- `BlobStore`
- `Task`
- `CleanupPolicy`
- `RoutingRule`
- `Role`
- `Privilege`
- `User`
- `ContentSelector`

Current relationships:

- `USES_BLOBSTORE`
- `APPLIES_CLEANUP_POLICY`
- `USES_ROUTING_RULE`
- `MEMBER_OF_GROUP`
- `HAS_PRIVILEGE`
- `ASSIGNED_ROLE`
- `RUNS_TASK`
- `MANAGED_BY`

The graph exists to answer Nexus questions that cross REST endpoints. It should not become a generic infrastructure graph.

Current limitations:

- rebuilt on demand;
- no persistent cache;
- optional collector failures are recorded in graph metadata as limitations;
- core collector failures can still fail graph construction;
- collectors turn Nexus, transport and response-shape errors into limitations; programming errors propagate.

### `operational`

Contains rule-based risk detection over the graph.

Current findings:

- unused blob stores;
- empty group repositories;
- offline repositories;
- orphaned cleanup policies.

Current limitation:

- findings are useful but shallow; this is not a complete Nexus audit.

### `docs_engine`

Generates Markdown from the graph.

Current outputs:

- architecture overview;
- repository catalog.

Current limitation:

- output is concise and only as complete as the graph.

### `iac`

Exports the inventory and compares it with a declared state.

Current outputs:

- inventory JSON;
- repository drift comparison.

Current limitation:

- drift comparison only checks repository name, format, and type.

## MCP Design

### Resources

Resources expose common read-only context that does not need user input:

- `nexus://instance/summary`
- `nexus://repositories`
- `nexus://blobstores`
- `nexus://tasks`
- `nexus://cleanup-policies`
- `nexus://security/summary`
- `nexus://architecture`
- `nexus://knowledge_graph`

Review result:

- Resource names are clear and Nexus-specific.
- `nexus://knowledge_graph` can be large on real instances and may need pagination or summary variants.
- Resources that depend on graph construction include limitations when optional endpoints are unavailable.

### Tools

Tools expose parameterized reads, generated artifacts, OpenAPI discovery, raw API calls, and guarded actions.

Read tools, always listed, annotated `readOnlyHint=true`, `destructiveHint=false`, `idempotentHint=true`, `openWorldHint=true`:

- `nexus_understand_architecture`
- `nexus_explain_repository`
- `nexus_explain_storage_strategy`
- `nexus_generate_inventory_json`
- `nexus_generate_architecture_md`
- `nexus_generate_repository_catalog_md`
- `nexus_detect_architecture_smells`
- `nexus_generate_audit_report`
- `nexus_compare_live_state_with_declared_state`
- `nexus_openapi_list_operations`
- `nexus_generate_capability_map`
- `nexus_audit_repository_content`

Gated tools, listed only when enabled:

- `nexus_api_call` with `NEXUS_MCP_ENABLE_RAW_API=true`; annotated read-only unless writes are possible (admin mode, write tools enabled, `NEXUS_MCP_RAW_API_GET_ONLY=false`).
- `nexus_delete_repository` and `nexus_run_task` with `NEXUS_MCP_MODE=admin` and `NEXUS_MCP_ENABLE_WRITE_TOOLS=true`; annotated destructive.

Review result:

- Tool names are consistently prefixed with `nexus_`.
- Harmful tools are not listed unless enabled; `safety.py` still checks every call.
- Graph tools share one Knowledge Graph build for `NEXUS_MCP_GRAPH_TTL_SECONDS` (60 s by default); a build reads every collector plus one detail request per repository.

### Prompts

Current prompts:

- `nexus_audit_prompt`
- `nexus_iac_drift_prompt`

Review result:

- Prompts are useful as workflows.
- Prompt text should stay factual and should not claim a complete audit when the implementation only covers limited checks.

## Safety Boundaries

`src/nexus_mcp_server/safety.py` enforces operation-level gates:

- raw API disabled unless `NEXUS_MCP_ENABLE_RAW_API=true`;
- `POST`, `PUT`, and `DELETE` rejected in `readonly`;
- `POST`, `PUT`, and `DELETE` rejected in `audit`;
- writes in `admin` require `NEXUS_MCP_ENABLE_WRITE_TOOLS=true`;
- raw API paths are decoded, canonicalized, and restricted to `/service/rest/`;
- admin path parameters are URL encoded;
- tool/resource outputs are passed through recursive secret redaction.

Production review:

- safe enough for read-only observation with a read-only Nexus account;
- not yet strong enough to recommend broad production admin usage;
- needs generic output redaction and stricter internal URL handling before public release.

## Error Handling

The HTTP client maps common HTTP status codes to custom exceptions.

Known problems:

- Single-object helpers return `None` only for `404`; permission, server and connectivity failures raise.
- Tool outputs do not share a common error/finding schema.

## Knowledge Graph Review

Keep:

- `NexusInstance`
- `Repository`
- `BlobStore`
- `Task`
- `CleanupPolicy`
- `RoutingRule`
- `Role`
- `Privilege`
- `User`
- `ContentSelector`
- `USES_BLOBSTORE`
- `APPLIES_CLEANUP_POLICY`
- `USES_ROUTING_RULE`
- `MEMBER_OF_GROUP`
- `HAS_PRIVILEGE`
- `ASSIGNED_ROLE`
- `RUNS_TASK`

Simplify or remove:

- `MANAGED_BY`: currently used from instance to objects, but the name is directionally confusing. Consider replacing with `CONTAINS` or `HAS_OBJECT`.

Do not add:

- cloud resources;
- hosts;
- GitLab projects;
- OpenStack objects;
- Kubernetes objects;
- generic service/application entities.

## Adoption Risks

GitHub users may be confused by:

- documentation that implies broader support than code provides;
- failing lint/type checks;
- unsafe-looking default credentials in example config;
- lack of explicit supported Nexus version notes.
