from urllib.parse import quote

from ..errors import NexusNotFoundError
from ..models import CleanupPolicy, ContentSelector, RoutingRule
from ..nexus_client import NexusClient


async def list_cleanup_policies(client: NexusClient) -> list[CleanupPolicy]:
    """List all cleanup policies."""
    try:
        data = await client.request("GET", "/service/rest/v1/cleanup-policies")
    except NexusNotFoundError:
        return []
    return [CleanupPolicy(**item) for item in data]


async def list_routing_rules(client: NexusClient) -> list[RoutingRule]:
    """List all routing rules."""
    data = await client.request("GET", "/service/rest/v1/routing-rules")
    return [RoutingRule(**item) for item in data]


async def get_routing_rule(client: NexusClient, name: str) -> RoutingRule | None:
    """Get a specific routing rule by name."""
    try:
        data = await client.request(
            "GET", f"/service/rest/v1/routing-rules/{quote(name, safe='')}"
        )
        return RoutingRule(**data)
    except NexusNotFoundError:
        return None


async def list_content_selectors(client: NexusClient) -> list[ContentSelector]:
    """List all content selectors."""
    # Note: path might vary or requires specific permissions
    data = await client.request("GET", "/service/rest/v1/security/content-selectors")
    return [ContentSelector(**item) for item in data]
