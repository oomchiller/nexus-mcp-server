import asyncio
import json
from typing import Any

from nexus_mcp_server.docs_engine.generator import DocsGenerator
from nexus_mcp_server.errors import NexusApiError, NexusNotFoundError
from nexus_mcp_server.iac.generator import IaCContextGenerator
from nexus_mcp_server.knowledge_graph.builder import build_knowledge_graph
from nexus_mcp_server.knowledge_graph.entities import RelationshipType
from nexus_mcp_server.knowledge_graph.query_engine import QueryEngine


class Nexus370SparseClient:
    base_url = "http://nexus.example"

    async def request(self, method: str, path: str) -> Any:
        if path == "/service/rest/swagger.json":
            return {
                "info": {"version": "3.70.1-02"},
                "paths": {
                    "/v1/status": {"get": {}},
                    "/v1/repositories": {"get": {}},
                    "/v1/repositories/maven2/proxy/{repositoryName}": {"get": {}},
                    "/v1/blobstores": {"get": {}},
                    "/v1/tasks": {"get": {}},
                },
            }
        if path == "/service/rest/v1/status":
            return {"version": "3.70.1-02", "state": "STARTED"}
        if path == "/service/rest/v1/repositories":
            return [
                {
                    "name": "central",
                    "format": "maven2",
                    "type": "proxy",
                    "url": "http://nexus.example/repository/central",
                    "attributes": {
                        "proxy": {"remoteUrl": "https://repo1.maven.org/maven2/"}
                    },
                }
            ]
        if path == "/service/rest/v1/repositories/maven2/proxy/central":
            return {
                "name": "central",
                "format": "maven2",
                "type": "proxy",
                "online": True,
                "storage": {"blobStoreName": "default"},
            }
        if path == "/service/rest/v1/blobstores":
            return [{"name": "default", "type": "File"}]
        if path == "/service/rest/v1/tasks":
            return {
                "items": [
                    {
                        "id": "task-1",
                        "name": "Compact blob store",
                        "type": "blobstore.compact",
                        "currentState": "WAITING",
                    }
                ]
            }
        raise NexusNotFoundError("Resource not found", 404, {"path": path})


class OptionalEndpointFailureClient(Nexus370SparseClient):
    async def request(self, method: str, path: str) -> Any:
        if path == "/service/rest/swagger.json":
            data = await super().request(method, path)
            data["paths"].update(
                {
                    "/v1/routing-rules": {"get": {}},
                    "/v1/security/content-selectors": {"get": {}},
                    "/v1/security/users": {"get": {}},
                    "/v1/security/roles": {"get": {}},
                    "/v1/security/privileges": {"get": {}},
                }
            )
            return data
        if path in {
            "/service/rest/v1/routing-rules",
            "/service/rest/v1/security/content-selectors",
            "/service/rest/v1/security/users",
            "/service/rest/v1/security/roles",
            "/service/rest/v1/security/privileges",
        }:
            raise NexusNotFoundError("Resource not found", 404, {"path": path})
        return await super().request(method, path)


class PermissionFilteredRepositoryClient(Nexus370SparseClient):
    async def request(self, method: str, path: str) -> Any:
        if path == "/service/rest/swagger.json":
            data = await super().request(method, path)
            data["paths"].update(
                {
                    "/v1/security/users": {"get": {}},
                    "/v1/security/roles": {"get": {}},
                }
            )
            return data
        if path == "/service/rest/v1/repositories":
            return []
        if path == "/service/rest/v1/security/users":
            return [
                {
                    "userId": "readapi",
                    "firstName": "readapi",
                    "lastName": "readapi",
                    "emailAddress": "infra@example.test",
                    "source": "default",
                    "status": "active",
                    "roles": ["nx-readapi"],
                }
            ]
        if path == "/service/rest/v1/security/roles":
            return [
                {
                    "id": "nx-readapi",
                    "source": "default",
                    "name": "nx-readapi",
                    "privileges": ["nx-repository-view-*-*-read"],
                    "roles": [],
                }
            ]
        return await super().request(method, path)


def test_graph_tolerates_nexus_370_sparse_repository_list() -> None:
    graph = asyncio.run(build_knowledge_graph(Nexus370SparseClient()))  # type: ignore[arg-type]

    repo = graph.get_entity("repo:central")
    assert repo is not None
    assert repo.properties["online"] is True
    assert graph.get_entity("task:task-1") is not None
    assert graph.metadata["capabilities"]["version"] == "3.70.1-02"


def test_graph_reports_missing_optional_endpoints_as_limitations() -> None:
    graph = asyncio.run(build_knowledge_graph(Nexus370SparseClient()))  # type: ignore[arg-type]

    limitations = "\n".join(graph.metadata["limitations"])
    assert "cleanup_policies skipped" in limitations
    assert "routing_rules skipped" in limitations
    assert "content_selectors skipped" in limitations
    assert "security_users skipped" in limitations


def test_optional_endpoint_404_does_not_fail_graph_tools() -> None:
    graph = asyncio.run(build_knowledge_graph(OptionalEndpointFailureClient()))  # type: ignore[arg-type]

    architecture = QueryEngine(graph).explain_storage_strategy()
    catalog = DocsGenerator(graph).generate_repository_catalog_md()
    inventory = IaCContextGenerator(graph).generate_inventory_json()

    assert architecture["findings"][0]["details"][0]["managed_repositories"] == [
        "central"
    ]
    assert "## Limitations" in catalog
    assert '"metadata"' in inventory
    assert "security_privileges unavailable" in "\n".join(graph.metadata["limitations"])


def test_empty_repository_inventory_with_other_data_warns_permission_filtered() -> None:
    graph = asyncio.run(build_knowledge_graph(PermissionFilteredRepositoryClient()))  # type: ignore[arg-type]

    warning_text = "\n".join(graph.metadata["warnings"])
    limitation_text = "\n".join(graph.metadata["limitations"])

    assert "permission-filtered repository visibility" in warning_text
    assert "permission-filtered repository visibility" in limitation_text
    assert graph.get_entity("user:readapi") is not None
    assert graph.get_entity("repo:central") is None


def test_repository_detail_creates_blobstore_relationship() -> None:
    graph = asyncio.run(build_knowledge_graph(Nexus370SparseClient()))  # type: ignore[arg-type]

    relationships = graph.get_outgoing_relationships(
        "repo:central", RelationshipType.USES_BLOBSTORE
    )
    assert len(relationships) == 1
    assert relationships[0].target_id == "blobstore:default"


def test_architecture_summary_counts_repositories_and_storage() -> None:
    graph = asyncio.run(build_knowledge_graph(Nexus370SparseClient()))  # type: ignore[arg-type]

    summary = QueryEngine(graph).summarize_architecture()
    details = summary["findings"][0]["details"]

    assert summary["summary"].startswith("1 repositories in 1 formats")
    assert details["repositories_by_format_and_type"] == {"maven2/proxy": 1}
    assert sum(details["blobstore_repository_counts"].values()) == 1
    assert details["group_members"] == {}
    assert details["offline_repositories"] == []
    assert details["entity_counts"]["Repository"] == 1


# Shape of GET /v1/cleanup-policies on Nexus Pro 3.98.3-01.
YUM_POLICY = {
    "notes": None,
    "criteriaLastBlobUpdated": 90,
    "criteriaLastDownloaded": 90,
    "criteriaReleaseType": None,
    "criteriaAssetRegex": None,
    "retain": 5,
    "repositories": ["central"],
    "name": "keep5-stale90d",
    "format": "maven2",
}


class CleanupPolicyClient(Nexus370SparseClient):
    def __init__(self, policies_readable: bool = True) -> None:
        self.policies_readable = policies_readable

    async def request(self, method: str, path: str) -> Any:
        if path == "/service/rest/swagger.json":
            data = await super().request(method, path)
            data["paths"]["/v1/cleanup-policies"] = {"get": {}}
            return data
        if path == "/service/rest/v1/repositories/maven2/proxy/central":
            data = await super().request(method, path)
            data["cleanup"] = {"policyNames": ["keep5-stale90d"]}
            return data
        if path == "/service/rest/v1/cleanup-policies":
            if not self.policies_readable:
                raise NexusApiError("Permission denied", 403, {"path": path})
            return [YUM_POLICY]
        return await super().request(method, path)


def test_explain_repository_returns_cleanup_policy_criteria() -> None:
    graph = asyncio.run(build_knowledge_graph(CleanupPolicyClient()))  # type: ignore[arg-type]

    details = QueryEngine(graph).explain_repository("central")["findings"][0]["details"]

    assert details["cleanup_policies"] == ["keep5-stale90d"]
    assert details["cleanup_policy_criteria"] == [
        {
            "name": "keep5-stale90d",
            "format": "maven2",
            "notes": None,
            "criteria": {"lastBlobUpdated": 90, "lastDownloaded": 90, "retain": 5},
        }
    ]


def test_inventory_json_lists_cleanup_policy_criteria() -> None:
    graph = asyncio.run(build_knowledge_graph(CleanupPolicyClient()))  # type: ignore[arg-type]

    inventory = json.loads(IaCContextGenerator(graph).generate_inventory_json())

    assert inventory["cleanup_policies"] == [
        {
            "name": "keep5-stale90d",
            "format": "maven2",
            "notes": None,
            "criteria": {"lastBlobUpdated": 90, "lastDownloaded": 90, "retain": 5},
        }
    ]


def test_explain_repository_without_policy_access_keeps_name_only() -> None:
    graph = asyncio.run(
        build_knowledge_graph(CleanupPolicyClient(policies_readable=False))  # type: ignore[arg-type]
    )

    result = QueryEngine(graph).explain_repository("central")
    details = result["findings"][0]["details"]

    assert details["cleanup_policies"] == ["keep5-stale90d"]
    assert details["cleanup_policy_criteria"] == [
        {"name": "keep5-stale90d", "criteria": None}
    ]
    assert any("cleanup_policies" in item for item in result["limitations"])
