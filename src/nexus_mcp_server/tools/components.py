from typing import Any
from urllib.parse import quote

from ..errors import NexusNotFoundError
from ..models import Component
from ..nexus_client import NexusClient


async def search_components(
    client: NexusClient,
    repository: str | None = None,
    group: str | None = None,
    name: str | None = None,
    version: str | None = None,
    limit: int = 50,
) -> list[Component]:
    """Search for components."""
    params: dict[str, Any] = {"limit": limit}
    if repository:
        params["repository"] = repository
    if group:
        params["group"] = group
    if name:
        params["name"] = name
    if version:
        params["version"] = version

    components = []
    async for item in client.list_paginated(
        "/service/rest/v1/components", params=params, max_pages=1
    ):
        components.append(
            Component(
                id=item["id"],
                repository=item["repository"],
                format=item["format"],
                group=item.get("group"),
                name=item["name"],
                version=item.get("version"),
            )
        )
    return components


async def get_component(client: NexusClient, component_id: str) -> Component | None:
    """Get details for a specific component."""
    try:
        item = await client.request(
            "GET", f"/service/rest/v1/components/{quote(component_id, safe='')}"
        )
        return Component(
            id=item["id"],
            repository=item["repository"],
            format=item["format"],
            group=item.get("group"),
            name=item["name"],
            version=item.get("version"),
        )
    except NexusNotFoundError:
        return None
