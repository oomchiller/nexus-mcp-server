from urllib.parse import quote

from ..errors import NexusNotFoundError
from ..models import NexusTask
from ..nexus_client import NexusClient


async def list_tasks(client: NexusClient) -> list[NexusTask]:
    """List all tasks."""
    data = await client.request("GET", "/service/rest/v1/tasks")
    items = data.get("items", [])
    return [
        NexusTask(
            id=item["id"],
            name=item["name"],
            type=item["type"],
            status=item.get("status") or item.get("currentState", "unknown"),
            lastRunResult=item.get("lastRunResult"),
            nextRun=item.get("nextRun"),
        )
        for item in items
    ]


async def get_task(client: NexusClient, task_id: str) -> NexusTask | None:
    """Get details for a specific task."""
    try:
        item = await client.request(
            "GET", f"/service/rest/v1/tasks/{quote(task_id, safe='')}"
        )
        return NexusTask(
            id=item["id"],
            name=item["name"],
            type=item["type"],
            status=item.get("status") or item.get("currentState", "unknown"),
            lastRunResult=item.get("lastRunResult"),
            nextRun=item.get("nextRun"),
        )
    except NexusNotFoundError:
        return None
