"""MCP surface: tools, resources and prompts over the Nexus REST API."""

import argparse
import asyncio
import json
import os
import time
from collections.abc import Awaitable, Callable
from importlib.resources import files
from typing import Annotated, Any, Literal, TypeVar, cast

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations
from pydantic import Field

from . import __version__
from .config import McpMode, Settings, get_settings, reset_settings
from .docs_engine.generator import DocsGenerator
from .errors import ConfigurationError
from .iac.generator import IaCContextGenerator
from .knowledge_graph.builder import build_knowledge_graph
from .knowledge_graph.graph import KnowledgeGraph
from .knowledge_graph.query_engine import QueryEngine
from .logging import get_logger, setup_logging
from .nexus_client import NexusClient
from .openapi import OpenApiHelper
from .operational.expert import OperationalExpert
from .safety import redact_secrets
from .tools import admin, raw_api
from .tools.blobstores import list_blobstores
from .tools.config_objects import list_cleanup_policies
from .tools.documentation import generate_audit_report
from .tools.repositories import list_repositories
from .tools.repository_content import audit_repository_content
from .tools.system import get_system_status
from .tools.tasks import list_tasks

logger = get_logger("server")
T = TypeVar("T")

SERVER_NAME = "Sonatype Nexus MCP Server"

READ_ONLY = ToolAnnotations(
    readOnlyHint=True,
    destructiveHint=False,
    idempotentHint=True,
    openWorldHint=True,
)

_client: NexusClient | None = None
_graph_cache: tuple[float, KnowledgeGraph] | None = None
_graph_lock: asyncio.Lock | None = None


def get_client() -> NexusClient:
    """Client for the configured Nexus, created on first use."""
    global _client
    if _client is None:
        settings = get_settings()
        if settings.nexus_url is None:
            raise ConfigurationError(
                "Nexus is not configured: set NEXUS_URL and credentials "
                "in the MCP server environment."
            )
        _client = NexusClient(
            base_url=str(settings.nexus_url),
            username=settings.nexus_username,
            password=settings.nexus_password,
            verify_tls=settings.nexus_verify_tls,
            timeout=settings.nexus_timeout_seconds,
            allowed_hosts=settings.allowed_hosts_list,
            max_response_bytes=settings.nexus_mcp_max_raw_response_bytes,
            ca_bundle=settings.nexus_ca_bundle,
        )
    return _client


def reset_client() -> None:
    global _client, _graph_cache, _graph_lock
    _client = None
    _graph_cache = None
    _graph_lock = None


async def _graph() -> KnowledgeGraph:
    """Knowledge Graph of the instance, rebuilt after NEXUS_MCP_GRAPH_TTL_SECONDS.

    A build reads every collector plus one detail request per repository, so
    consecutive graph tools share one build. Concurrent calls wait for it.
    """
    global _graph_cache, _graph_lock
    ttl = get_settings().nexus_mcp_graph_ttl_seconds
    if _graph_lock is None:
        _graph_lock = asyncio.Lock()
    async with _graph_lock:
        now = time.monotonic()
        if _graph_cache is not None and now - _graph_cache[0] < ttl:
            return _graph_cache[1]
        graph = await build_knowledge_graph(get_client())
        _graph_cache = (now, graph)
        return graph


def _safe_output(value: T) -> T:
    return cast(T, redact_secrets(value, get_settings().all_secrets))


def _safe_json(value: Any) -> str:
    return json.dumps(_safe_output(value), indent=2)


# Resources


async def get_instance_summary_resource() -> str:
    """High-level summary of the Nexus instance identity."""
    return _safe_json(await get_system_status(get_client()))


async def get_repositories_resource() -> str:
    """Live repository inventory."""
    repos = await list_repositories(get_client())
    return _safe_json([r.model_dump() for r in repos])


async def get_blobstores_resource() -> str:
    """Live blob store inventory."""
    blobstores = await list_blobstores(get_client())
    return _safe_json([b.model_dump() for b in blobstores])


async def get_tasks_resource() -> str:
    """Live scheduled task inventory."""
    tasks = await list_tasks(get_client())
    return _safe_json([t.model_dump() for t in tasks])


async def get_cleanup_policies_resource() -> str:
    """Live cleanup policies."""
    policies = await list_cleanup_policies(get_client())
    return _safe_json([p.model_dump() for p in policies])


async def get_security_summary_resource() -> str:
    """High-level security configuration summary."""
    return _safe_json(QueryEngine(await _graph()).explain_security_model())


async def get_architecture_resource() -> str:
    """Generated architecture Markdown documentation."""
    return _safe_output(DocsGenerator(await _graph()).generate_architecture_md())


async def get_knowledge_graph_resource() -> str:
    """Full Knowledge Graph representation."""
    return _safe_json((await _graph()).to_dict())


# Read tools
#
# Descriptions are written for agents choosing between tools: what the tool
# returns, when to use it instead of a sibling, and how it fails. Graph tools
# share one cached Knowledge Graph build (NEXUS_MCP_GRAPH_TTL_SECONDS).

GRAPH_NOTE = (
    " Covers what the configured account can see; endpoints missing for "
    "version, edition or permission reasons appear under limitations."
)
FAILURE_NOTE = (
    " Errors if Nexus is not configured, rejects the credentials or is unreachable."
)

RepositoryName = Annotated[
    str,
    Field(
        description="Exact repository name as shown by nexus_understand_architecture "
        "or the nexus://repositories resource, for example 'maven-central'."
    ),
]


async def nexus_understand_architecture() -> dict[str, Any]:
    return _safe_output(QueryEngine(await _graph()).summarize_architecture())


nexus_understand_architecture.__doc__ = (
    "Start here: overview of the whole Nexus instance. Returns object counts, "
    "repositories grouped by format and type (hosted, proxy, group), how many "
    "repositories each blob store serves, members of every group repository and "
    "offline repositories, each with evidence. Use nexus_explain_repository for "
    "one repository and nexus_explain_storage_strategy for blob store detail."
    + GRAPH_NOTE
    + FAILURE_NOTE
)


async def nexus_explain_repository(name: RepositoryName) -> dict[str, Any]:
    return _safe_output(QueryEngine(await _graph()).explain_repository(name))


nexus_explain_repository.__doc__ = (
    "Explain one repository: format, type, the blob store it writes to, the "
    "cleanup policies applied to it with their criteria, and the group "
    "repositories it belongs to. "
    "Returns an object with an 'error' field if no repository has that name; "
    "list names with nexus_understand_architecture first. For the components "
    "stored in the repository use nexus_audit_repository_content."
    + GRAPH_NOTE
    + FAILURE_NOTE
)


async def nexus_explain_storage_strategy() -> dict[str, Any]:
    return _safe_output(QueryEngine(await _graph()).explain_storage_strategy())


nexus_explain_storage_strategy.__doc__ = (
    "List every blob store with its type and the repositories that write to it, "
    "with relationship evidence. Use it to answer which repositories share "
    "storage or which blob store is unused; it does not report disk usage, "
    "which the REST API does not expose." + GRAPH_NOTE + FAILURE_NOTE
)


async def nexus_audit_repository_content(
    repository: RepositoryName,
    max_pages: Annotated[
        int,
        Field(
            ge=1,
            le=100,
            description="Most component pages to read from Nexus (1-100).",
        ),
    ] = 100,
    max_components: Annotated[
        int,
        Field(
            ge=1,
            le=5000,
            description="Most components to return (1-5000).",
        ),
    ] = 5000,
) -> dict[str, Any]:
    return _safe_output(
        await audit_repository_content(
            get_client(), repository, max_pages, max_components
        )
    )


nexus_audit_repository_content.__doc__ = (
    "List the components and assets stored in one repository, with size, last "
    "modified and last downloaded dates, by paging through the Nexus component "
    "API on the server. The result states whether the inventory is complete; "
    "when a page or component limit is reached it is marked incomplete and must "
    "not be used to decide that content is unused. Use it for cleanup or "
    "retirement questions about one repository; use nexus_explain_repository "
    "for its configuration. Slow on large repositories: one request per page."
    + FAILURE_NOTE
)


async def nexus_generate_inventory_json() -> str:
    return _safe_output(IaCContextGenerator(await _graph()).generate_inventory_json())


nexus_generate_inventory_json.__doc__ = (
    "Export repositories, blob stores, cleanup policies and routing rules as one "
    "JSON document, plus collector metadata and limitations. Use it to save a "
    "baseline, feed another tool, or build a declared state for "
    "nexus_compare_live_state_with_declared_state; for a readable summary use "
    "nexus_understand_architecture." + GRAPH_NOTE + FAILURE_NOTE
)


async def nexus_generate_architecture_md() -> str:
    return _safe_output(DocsGenerator(await _graph()).generate_architecture_md())


nexus_generate_architecture_md.__doc__ = (
    "Generate a short Markdown architecture document for the instance: Nexus "
    "version, repository and blob store counts, and how many repositories each "
    "blob store serves. Use it when the user wants a document to save or share; for "
    "questions answered in conversation use nexus_understand_architecture."
    + GRAPH_NOTE
    + FAILURE_NOTE
)


async def nexus_generate_repository_catalog_md() -> str:
    return _safe_output(DocsGenerator(await _graph()).generate_repository_catalog_md())


nexus_generate_repository_catalog_md.__doc__ = (
    "Generate a Markdown catalog with one section per repository: type, format, "
    "online status, blob store and the groups it belongs to. Use it for a per-repository "
    "reference document; nexus_generate_architecture_md gives the overview."
    + GRAPH_NOTE
    + FAILURE_NOTE
)


async def nexus_detect_architecture_smells() -> list[dict[str, Any]]:
    return _safe_output(OperationalExpert(await _graph()).detect_risks())


nexus_detect_architecture_smells.__doc__ = (
    "Run rule-based checks and return findings with severity, confidence, "
    "affected objects, evidence and a suggested action. Four rules: blob stores "
    "no repository uses, group repositories without members, offline "
    "repositories and cleanup policies applied to no repository. "
    "Returns an empty list when nothing is found. It is not a security audit; "
    "for a full Markdown report use nexus_generate_audit_report."
    + GRAPH_NOTE
    + FAILURE_NOTE
)


async def nexus_generate_audit_report() -> dict[str, Any]:
    return _safe_output(await generate_audit_report(get_client()))


nexus_generate_audit_report.__doc__ = (
    "Generate a configuration audit report: a Markdown document plus structured "
    "summary counts, the findings of nexus_detect_architecture_smells, blob "
    "store usage and limitations. Use it when the user asks for an audit or a "
    "report to keep; use nexus_detect_architecture_smells for findings only. It "
    "covers REST-visible configuration, not vulnerabilities or a full security "
    "assessment." + FAILURE_NOTE
)


async def nexus_compare_live_state_with_declared_state(
    declared_state: Annotated[
        dict[str, Any],
        Field(
            description="Declared configuration as "
            '{"repositories": {"<name>": {"format": "maven2", "type": "proxy"}}}. '
            "Other keys are ignored."
        ),
    ],
) -> dict[str, Any]:
    return _safe_output(
        IaCContextGenerator(await _graph()).detect_drift(declared_state)
    )


nexus_compare_live_state_with_declared_state.__doc__ = (
    "Compare live repositories with a declared state, for example one exported "
    "from Terraform or Puppet data by the user. Returns repositories missing in "
    "Nexus, repositories present only in Nexus, and repositories whose format or "
    "type differ. Only name, format and type are compared. Ask the user for the "
    "declared state before calling; to produce one from the live instance use "
    "nexus_generate_inventory_json." + GRAPH_NOTE + FAILURE_NOTE
)


async def nexus_openapi_list_operations() -> list[dict[str, Any]]:
    return _safe_output(await OpenApiHelper(get_client()).list_operations())


nexus_openapi_list_operations.__doc__ = (
    "List every REST operation the instance publishes in its OpenAPI document, "
    "with path, method, operation ID, summary and tags. Use it to check whether "
    "this Nexus version or edition offers an endpoint; "
    "nexus_generate_capability_map groups the same operations by domain." + FAILURE_NOTE
)


async def nexus_generate_capability_map() -> dict[str, list[dict[str, str]]]:
    return _safe_output(await OpenApiHelper(get_client()).generate_capability_map())


nexus_generate_capability_map.__doc__ = (
    "Group the instance's REST operations by domain: repositories, blob stores, "
    "components and assets, tasks, security, system, lifecycle and other. Use "
    "it for an overview of what the API of this Nexus can do; use "
    "nexus_openapi_list_operations for the flat list with operation IDs." + FAILURE_NOTE
)


READ_TOOLS: tuple[Callable[..., Awaitable[Any]], ...] = (
    nexus_understand_architecture,
    nexus_explain_repository,
    nexus_explain_storage_strategy,
    nexus_audit_repository_content,
    nexus_generate_inventory_json,
    nexus_generate_architecture_md,
    nexus_generate_repository_catalog_md,
    nexus_detect_architecture_smells,
    nexus_generate_audit_report,
    nexus_compare_live_state_with_declared_state,
    nexus_openapi_list_operations,
    nexus_generate_capability_map,
)


# Gated tools


async def nexus_delete_repository(name: RepositoryName) -> dict[str, Any]:
    return _safe_output(
        await admin.delete_repository(get_client(), get_settings(), name)
    )


nexus_delete_repository.__doc__ = (
    "Permanently delete a repository and its configuration; stored content of "
    "a hosted repository is removed with it and cannot be restored through "
    "Nexus. Confirm the exact name with the user and check group membership "
    "with nexus_explain_repository first. Listed only in admin mode with write "
    "tools enabled; fails if the account lacks the delete privilege or the "
    "repository does not exist."
)


async def nexus_run_task(
    task_id: Annotated[
        str,
        Field(
            description="Scheduled task ID from the nexus://tasks resource, not "
            "the task name."
        ),
    ],
) -> dict[str, Any]:
    return _safe_output(await admin.run_task(get_client(), get_settings(), task_id))


nexus_run_task.__doc__ = (
    "Start a scheduled task now, for example a cleanup, compaction or "
    "rebuild-index task. Cleanup and compaction tasks delete content, so "
    "confirm with the user. Returns when Nexus accepted the start, not when the "
    "task finished. Listed only in admin mode with write tools enabled; fails if "
    "the task does not exist or Nexus refuses to start it."
)


async def nexus_api_call(
    method: Annotated[
        Literal["GET", "HEAD", "POST", "PUT", "DELETE"],
        Field(
            description="HTTP method. POST, PUT and DELETE need admin mode "
            "with write tools enabled."
        ),
    ],
    path: Annotated[
        str,
        Field(
            description="Path under /service/rest/, for example "
            "'/service/rest/v1/security/realms/active'. Absolute URLs and "
            "traversal are rejected."
        ),
    ],
    query: Annotated[
        dict[str, Any] | None,
        Field(
            description="Query string parameters, for example "
            '{"repository": "maven-releases"}.'
        ),
    ] = None,
    json_body: Annotated[
        dict[str, Any] | None,
        Field(description="JSON request body for POST or PUT."),
    ] = None,
) -> dict[str, Any]:
    return _safe_output(
        await raw_api.call_raw_api(
            get_client(), get_settings(), method, path, query, json_body
        )
    )


nexus_api_call.__doc__ = (
    "Call any Nexus REST endpoint when no dedicated tool covers it; find "
    "endpoints with nexus_openapi_list_operations. Returns the decoded response "
    "with secrets redacted. Responses larger than "
    "NEXUS_MCP_MAX_RAW_RESPONSE_BYTES are rejected. Listed only when "
    "NEXUS_MCP_ENABLE_RAW_API is true; write methods are refused unless admin "
    "mode and write tools are enabled." + FAILURE_NOTE
)


def writes_enabled(settings: Settings) -> bool:
    return (
        settings.nexus_mcp_mode == McpMode.ADMIN
        and settings.nexus_mcp_enable_write_tools
    )


def register_tools(server: FastMCP, settings: Settings) -> None:
    """Register read tools always; write and raw API tools only when enabled.

    A tool that is listed but refuses at runtime still invites calls, so
    gated tools are not listed at all. The safety checks in the tool
    implementations stay as a second barrier.
    """
    for tool in READ_TOOLS:
        server.add_tool(tool, annotations=READ_ONLY)

    if settings.nexus_mcp_enable_raw_api:
        raw_writes = (
            writes_enabled(settings) and not settings.nexus_mcp_raw_api_get_only
        )
        server.add_tool(
            nexus_api_call,
            annotations=ToolAnnotations(
                readOnlyHint=not raw_writes,
                destructiveHint=raw_writes,
                idempotentHint=not raw_writes,
                openWorldHint=True,
            ),
        )

    if writes_enabled(settings):
        server.add_tool(
            nexus_delete_repository,
            annotations=ToolAnnotations(
                readOnlyHint=False,
                destructiveHint=True,
                idempotentHint=True,
                openWorldHint=True,
            ),
        )
        server.add_tool(
            nexus_run_task,
            annotations=ToolAnnotations(
                readOnlyHint=False,
                destructiveHint=True,
                idempotentHint=False,
                openWorldHint=True,
            ),
        )


# Prompts


def nexus_audit_prompt() -> str:
    """Standard prompt for starting a Nexus audit workflow."""
    return (
        "Perform a limited Nexus configuration audit using the currently "
        "implemented tools. "
        "1. Start by discovering the architecture with "
        "'nexus_understand_architecture'. "
        "2. Check for risks using 'nexus_detect_architecture_smells'. "
        "3. Generate an evidence-based report with 'nexus_generate_audit_report'. "
        "Summarize findings, evidence, confidence, and limitations. "
        "Do not describe the result as a complete security audit."
    )


def nexus_iac_drift_prompt() -> str:
    """Standard prompt for investigating configuration drift."""
    return (
        "I need to check for configuration drift in our Nexus instance. "
        "Please ask the user for their declared state (JSON or YAML), "
        "then use 'nexus_compare_live_state_with_declared_state' to identify "
        "differences."
    )


RESOURCES: tuple[tuple[str, Callable[[], Awaitable[str]]], ...] = (
    ("nexus://instance/summary", get_instance_summary_resource),
    ("nexus://repositories", get_repositories_resource),
    ("nexus://blobstores", get_blobstores_resource),
    ("nexus://tasks", get_tasks_resource),
    ("nexus://cleanup-policies", get_cleanup_policies_resource),
    ("nexus://security/summary", get_security_summary_resource),
    ("nexus://architecture", get_architecture_resource),
    ("nexus://knowledge_graph", get_knowledge_graph_resource),
)

PROMPTS: tuple[Callable[[], str], ...] = (
    nexus_audit_prompt,
    nexus_iac_drift_prompt,
)


def register_optional_capabilities(server: FastMCP, settings: Settings) -> None:
    """Register resources and prompts unless disabled by settings.

    They are optional because gateways that prefix tool names per server do
    not prefix resource URIs or prompt names, so several instances in one
    gateway collide on them.
    """
    if settings.nexus_mcp_enable_resources:
        for uri, resource in RESOURCES:
            server.resource(uri)(resource)
    if settings.nexus_mcp_enable_prompts:
        for prompt in PROMPTS:
            server.prompt()(prompt)


def load_instructions() -> str:
    return files(__package__).joinpath("instructions.md").read_text("utf-8")


def create_server(
    settings: Settings, host: str = "127.0.0.1", port: int = 8000
) -> FastMCP:
    server = FastMCP(
        SERVER_NAME, instructions=load_instructions(), host=host, port=port
    )
    # FastMCP reports the mcp SDK version unless told otherwise.
    server._mcp_server.version = __version__
    register_tools(server, settings)
    register_optional_capabilities(server, settings)
    return server


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Run the Nexus MCP server")
    parser.add_argument(
        "--transport",
        choices=("stdio", "sse", "streamable-http"),
        default="stdio",
        help="MCP transport protocol (default: stdio)",
    )
    parser.add_argument(
        "--nexus-url",
        help="Nexus URL; overrides NEXUS_URL",
    )
    parser.add_argument(
        "--nexus-username",
        help="Nexus API username; overrides NEXUS_USERNAME",
    )
    parser.add_argument(
        "--verify-ssl",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="Verify Nexus TLS certificates; overrides NEXUS_VERIFY_TLS",
    )
    parser.add_argument(
        "--ca-bundle",
        help="PEM bundle of CA certificates to trust for Nexus TLS; "
        "overrides NEXUS_CA_BUNDLE",
    )
    parser.add_argument(
        "--host",
        default="127.0.0.1",
        help="HTTP bind host for sse or streamable-http transport",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=8000,
        help="HTTP bind port for sse or streamable-http transport",
    )
    return parser


def apply_cli_overrides(args: argparse.Namespace) -> None:
    if args.nexus_url:
        os.environ["NEXUS_URL"] = args.nexus_url
    if args.nexus_username:
        os.environ["NEXUS_USERNAME"] = args.nexus_username
    if args.verify_ssl is not None:
        os.environ["NEXUS_VERIFY_TLS"] = str(args.verify_ssl).lower()
    if args.ca_bundle:
        os.environ["NEXUS_CA_BUNDLE"] = args.ca_bundle
    reset_settings()
    reset_client()


def main() -> None:
    args = build_parser().parse_args()
    apply_cli_overrides(args)
    settings = get_settings()
    setup_logging(settings.nexus_log_level, settings.all_secrets)
    if settings.nexus_url is None:
        logger.warning(
            "NEXUS_URL is not set; tools will report that Nexus is not configured"
        )
    server = create_server(settings, host=args.host, port=args.port)
    logger.info(
        "Starting Nexus MCP Server in %s mode using %s transport",
        settings.nexus_mcp_mode.value,
        args.transport,
    )
    server.run(transport=args.transport)


if __name__ == "__main__":
    main()
