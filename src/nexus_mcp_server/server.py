"""MCP surface: tools, resources and prompts over the Nexus REST API."""

import argparse
import asyncio
import json
import os
import time
from collections.abc import Awaitable, Callable
from importlib.resources import files
from typing import Any, Literal, TypeVar, cast

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations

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


async def nexus_understand_architecture() -> dict[str, Any]:
    """Summarize the instance: object counts, repositories by format and type,
    blob store usage, group membership and offline repositories, with evidence."""
    return _safe_output(QueryEngine(await _graph()).summarize_architecture())


async def nexus_explain_repository(name: str) -> dict[str, Any]:
    """Explain one repository: its storage, groups and cleanup policies."""
    return _safe_output(QueryEngine(await _graph()).explain_repository(name))


async def nexus_explain_storage_strategy() -> dict[str, Any]:
    """Explain how blob stores are used by repositories, with evidence."""
    return _safe_output(QueryEngine(await _graph()).explain_storage_strategy())


async def nexus_audit_repository_content(
    repository: str,
    max_pages: int = 100,
    max_components: int = 5000,
) -> dict[str, Any]:
    """Collect a bounded complete repository component inventory server-side.

    Continuation tokens never leave the server. The result includes every
    component and asset reached, plus explicit completion and latest-download
    evidence; incomplete results must not be used for retirement decisions.
    """
    return _safe_output(
        await audit_repository_content(
            get_client(), repository, max_pages, max_components
        )
    )


async def nexus_generate_inventory_json() -> str:
    """Generate a structured JSON inventory of all core Nexus objects."""
    return _safe_output(IaCContextGenerator(await _graph()).generate_inventory_json())


async def nexus_generate_architecture_md() -> str:
    """Generate a high-level architecture overview document (Markdown)."""
    return _safe_output(DocsGenerator(await _graph()).generate_architecture_md())


async def nexus_generate_repository_catalog_md() -> str:
    """Generate a detailed repository catalog document (Markdown)."""
    return _safe_output(DocsGenerator(await _graph()).generate_repository_catalog_md())


async def nexus_detect_architecture_smells() -> list[dict[str, Any]]:
    """Detect unused resources, offline repositories and configuration
    inconsistencies with rule-based checks."""
    return _safe_output(OperationalExpert(await _graph()).detect_risks())


async def nexus_generate_audit_report() -> dict[str, Any]:
    """Generate the current audit report from available Nexus APIs."""
    return _safe_output(await generate_audit_report(get_client()))


async def nexus_compare_live_state_with_declared_state(
    declared_state: dict[str, Any],
) -> dict[str, Any]:
    """Detect drift between live Nexus state and a provided declared state."""
    return _safe_output(
        IaCContextGenerator(await _graph()).detect_drift(declared_state)
    )


async def nexus_openapi_list_operations() -> list[dict[str, Any]]:
    """List REST operations from the instance's live OpenAPI document."""
    return _safe_output(await OpenApiHelper(get_client()).list_operations())


async def nexus_generate_capability_map() -> dict[str, list[dict[str, str]]]:
    """Group the instance's REST operations by functional domain."""
    return _safe_output(await OpenApiHelper(get_client()).generate_capability_map())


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


async def nexus_delete_repository(name: str) -> dict[str, Any]:
    """Delete a repository by name."""
    return _safe_output(
        await admin.delete_repository(get_client(), get_settings(), name)
    )


async def nexus_run_task(task_id: str) -> dict[str, Any]:
    """Run a scheduled task immediately."""
    return _safe_output(await admin.run_task(get_client(), get_settings(), task_id))


async def nexus_api_call(
    method: Literal["GET", "HEAD", "POST", "PUT", "DELETE"],
    path: str,
    query: dict[str, Any] | None = None,
    json_body: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Call a Nexus REST endpoint under /service/rest/. Write methods require
    admin mode with write tools enabled."""
    return _safe_output(
        await raw_api.call_raw_api(
            get_client(), get_settings(), method, path, query, json_body
        )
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
