from typing import Any, Literal

from ..config import Settings
from ..nexus_client import NexusClient
from ..safety import redact_secrets, validate_operation, validate_path


async def call_raw_api(
    client: NexusClient,
    settings: Settings,
    method: Literal["GET", "HEAD", "POST", "PUT", "DELETE"],
    path: str,
    query: dict[str, Any] | None = None,
    json_body: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Call a raw Nexus API endpoint with safety checks."""
    validate_operation(settings, method, is_raw_api=True)
    safe_path = validate_path(path)

    response = await client.request(
        method=method, path=safe_path, params=query, json=json_body
    )

    return {"status": "success", "data": redact_secrets(response, settings.all_secrets)}
