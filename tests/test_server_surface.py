from typing import Any

import pytest
from mcp.server.fastmcp import FastMCP

from nexus_mcp_server import __version__, server
from nexus_mcp_server.config import Settings, get_settings
from nexus_mcp_server.errors import ConfigurationError
from nexus_mcp_server.knowledge_graph.graph import KnowledgeGraph
from nexus_mcp_server.server import (
    create_server,
    get_client,
    register_optional_capabilities,
)

READ_TOOLS = {
    "nexus_understand_architecture",
    "nexus_explain_repository",
    "nexus_explain_storage_strategy",
    "nexus_audit_repository_content",
    "nexus_generate_inventory_json",
    "nexus_generate_architecture_md",
    "nexus_generate_repository_catalog_md",
    "nexus_detect_architecture_smells",
    "nexus_generate_audit_report",
    "nexus_compare_live_state_with_declared_state",
    "nexus_openapi_list_operations",
    "nexus_generate_capability_map",
}
WRITE_TOOLS = {"nexus_delete_repository", "nexus_run_task"}


def settings(**overrides: Any) -> Settings:
    return Settings.model_validate({"NEXUS_URL": "http://loc", **overrides})


def test_surface_flags_default_to_enabled() -> None:
    current = settings()

    assert current.nexus_mcp_enable_prompts is True
    assert current.nexus_mcp_enable_resources is True


def test_surface_flags_read_from_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("NEXUS_URL", "http://loc")
    monkeypatch.setenv("NEXUS_MCP_ENABLE_PROMPTS", "false")
    monkeypatch.setenv("NEXUS_MCP_ENABLE_RESOURCES", "false")

    current = Settings()

    assert current.nexus_mcp_enable_prompts is False
    assert current.nexus_mcp_enable_resources is False


async def tool_annotations(current: Settings) -> dict[str, Any]:
    tools = await create_server(current).list_tools()
    return {tool.name: tool.annotations for tool in tools}


@pytest.mark.asyncio
async def test_default_surface_lists_only_read_tools() -> None:
    tools = await tool_annotations(settings())

    assert set(tools) == READ_TOOLS
    for name, annotations in tools.items():
        assert annotations.readOnlyHint is True, name
        assert annotations.destructiveHint is False, name
        assert annotations.idempotentHint is True, name
        assert annotations.openWorldHint is True, name


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "overrides",
    [
        {"NEXUS_MCP_MODE": "admin"},
        {"NEXUS_MCP_ENABLE_WRITE_TOOLS": True},
        {"NEXUS_MCP_MODE": "audit", "NEXUS_MCP_ENABLE_WRITE_TOOLS": True},
    ],
)
async def test_write_tools_need_admin_mode_and_enablement(
    overrides: dict[str, Any],
) -> None:
    assert set(await tool_annotations(settings(**overrides))) == READ_TOOLS


@pytest.mark.asyncio
async def test_admin_with_writes_lists_destructive_write_tools() -> None:
    tools = await tool_annotations(
        settings(NEXUS_MCP_MODE="admin", NEXUS_MCP_ENABLE_WRITE_TOOLS=True)
    )

    assert set(tools) == READ_TOOLS | WRITE_TOOLS
    for name in WRITE_TOOLS:
        assert tools[name].readOnlyHint is False
        assert tools[name].destructiveHint is True


@pytest.mark.asyncio
async def test_raw_api_is_listed_only_when_enabled() -> None:
    tools = await tool_annotations(settings(NEXUS_MCP_ENABLE_RAW_API=True))

    assert set(tools) == READ_TOOLS | {"nexus_api_call"}
    assert tools["nexus_api_call"].readOnlyHint is True


@pytest.mark.asyncio
async def test_raw_api_with_writes_is_annotated_destructive() -> None:
    tools = await tool_annotations(
        settings(
            NEXUS_MCP_ENABLE_RAW_API=True,
            NEXUS_MCP_MODE="admin",
            NEXUS_MCP_ENABLE_WRITE_TOOLS=True,
        )
    )

    assert tools["nexus_api_call"].readOnlyHint is False
    assert tools["nexus_api_call"].destructiveHint is True


def test_server_reports_its_own_version() -> None:
    assert create_server(settings())._mcp_server.version == __version__


@pytest.mark.asyncio
async def test_server_carries_instructions() -> None:
    instructions = create_server(settings()).instructions

    assert instructions is not None
    assert "nexus_understand_architecture" in instructions


@pytest.mark.asyncio
async def test_server_starts_without_configuration() -> None:
    current = get_settings()
    server.reset_client()

    assert current.nexus_url is None
    assert set(await tool_annotations(current)) == READ_TOOLS
    with pytest.raises(ConfigurationError, match="NEXUS_URL"):
        get_client()


@pytest.mark.asyncio
async def test_default_settings_register_resources_and_prompts() -> None:
    instance = FastMCP("test")

    register_optional_capabilities(instance, settings())

    prompts = {prompt.name for prompt in await instance.list_prompts()}
    resources = {str(resource.uri) for resource in await instance.list_resources()}
    assert prompts == {"nexus_audit_prompt", "nexus_iac_drift_prompt"}
    assert resources == {uri for uri, _ in server.RESOURCES}
    assert len(resources) == 8


@pytest.mark.asyncio
async def test_tools_only_settings_register_nothing_optional() -> None:
    instance = FastMCP("test")

    register_optional_capabilities(
        instance,
        settings(NEXUS_MCP_ENABLE_PROMPTS=False, NEXUS_MCP_ENABLE_RESOURCES=False),
    )

    assert await instance.list_prompts() == []
    assert await instance.list_resources() == []


@pytest.mark.asyncio
async def test_prompts_and_resources_switch_independently() -> None:
    instance = FastMCP("test")

    register_optional_capabilities(instance, settings(NEXUS_MCP_ENABLE_PROMPTS=False))

    assert await instance.list_prompts() == []
    assert len(await instance.list_resources()) == 8


def test_instance_configuration_from_environment_only(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("NEXUS_URL", "https://repo.example")
    monkeypatch.setenv("NEXUS_USERNAME", "reader")
    monkeypatch.setenv("NEXUS_VERIFY_TLS", "false")
    monkeypatch.setenv("NEXUS_ALLOWED_HOSTS", "repo.example")

    current = Settings()

    assert str(current.nexus_url) == "https://repo.example/"
    assert current.nexus_username == "reader"
    assert current.nexus_verify_tls is False
    assert current.allowed_hosts_list == ["repo.example"]


async def count_graph_builds(
    monkeypatch: pytest.MonkeyPatch, ttl: str, calls: int
) -> int:
    builds = 0

    async def fake_build(client: Any) -> KnowledgeGraph:
        nonlocal builds
        builds += 1
        return KnowledgeGraph()

    monkeypatch.setenv("NEXUS_URL", "http://nexus.example")
    monkeypatch.setenv("NEXUS_ALLOWED_HOSTS", "nexus.example")
    monkeypatch.setenv("NEXUS_MCP_GRAPH_TTL_SECONDS", ttl)
    monkeypatch.setattr(server, "build_knowledge_graph", fake_build)
    for _ in range(calls):
        await server.nexus_explain_storage_strategy()
    return builds


@pytest.mark.asyncio
async def test_graph_is_reused_within_ttl(monkeypatch: pytest.MonkeyPatch) -> None:
    assert await count_graph_builds(monkeypatch, "60", 3) == 1


@pytest.mark.asyncio
async def test_graph_ttl_zero_rebuilds_every_call(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert await count_graph_builds(monkeypatch, "0", 3) == 3


def test_allowed_hosts_default_to_the_nexus_url_host(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("NEXUS_URL", "https://repo.example:8443/nexus")

    assert Settings().allowed_hosts_list == ["repo.example"]


def test_explicit_allowed_hosts_replace_the_default(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("NEXUS_URL", "https://repo.example")
    monkeypatch.setenv("NEXUS_ALLOWED_HOSTS", "other.example")

    assert Settings().allowed_hosts_list == ["other.example"]


@pytest.mark.asyncio
async def test_every_tool_and_parameter_is_described() -> None:
    every_tool = settings(
        NEXUS_MCP_ENABLE_RAW_API=True,
        NEXUS_MCP_MODE="admin",
        NEXUS_MCP_ENABLE_WRITE_TOOLS=True,
    )

    for tool in await create_server(every_tool).list_tools():
        assert tool.description and len(tool.description) > 200, tool.name
        for name, schema in tool.inputSchema.get("properties", {}).items():
            assert schema.get("description"), f"{tool.name}.{name}"
