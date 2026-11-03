from typing import Any

from ..models import Privilege, Role, User
from ..nexus_client import NexusClient


async def list_users(client: NexusClient) -> list[User]:
    """List all users."""
    data = await client.request("GET", "/service/rest/v1/security/users")
    return [User(**item) for item in data]


async def list_roles(client: NexusClient) -> list[Role]:
    """List all roles."""
    data = await client.request("GET", "/service/rest/v1/security/roles")
    return [Role(**item) for item in data]


async def list_privileges(client: NexusClient) -> list[Privilege]:
    """List all privileges."""
    data = await client.request("GET", "/service/rest/v1/security/privileges")
    return [Privilege(**item) for item in data]


async def get_anonymous_status(client: NexusClient) -> dict[str, Any]:
    """Get anonymous access status."""
    data = await client.request("GET", "/service/rest/v1/security/anonymous")
    return dict(data) if isinstance(data, dict) else {"status": data}


async def list_realms(client: NexusClient) -> list[str]:
    """List active security realms."""
    data = await client.request("GET", "/service/rest/v1/security/realms/active")
    return list(data) if isinstance(data, list) else []
