from collections import Counter
from typing import Any

from .entities import EntityType, RelationshipType
from .graph import KnowledgeGraph


class QueryEngine:
    """Interrogates the Knowledge Graph to answer high-level architectural questions with evidence."""

    def __init__(self, graph: KnowledgeGraph):
        self.graph = graph

    def _get_name(self, entity_id: str) -> str:
        ent = self.graph.get_entity(entity_id)
        return ent.name if ent else "Unknown"

    def _cleanup_policy(self, entity_id: str) -> dict[str, Any]:
        ent = self.graph.get_entity(entity_id)
        if not ent:
            # The repository names the policy but the cleanup_policies
            # collector did not return it (permission or missing endpoint).
            return {"name": entity_id.removeprefix("policy:"), "criteria": None}
        return {
            "name": ent.name,
            "format": ent.properties.get("format"),
            "notes": ent.properties.get("notes"),
            "criteria": ent.properties.get("criteria"),
        }

    def summarize_architecture(self) -> dict[str, Any]:
        """Summarizes the inventory: object counts, repository layout and storage."""
        repos = self.graph.get_entities_by_type(EntityType.REPOSITORY)
        blobstores = self.graph.get_entities_by_type(EntityType.BLOBSTORE)

        entity_counts = Counter(e.type.value for e in self.graph.entities.values())
        by_format_and_type = Counter(
            f"{r.properties.get('format', 'unknown')}/{r.properties.get('type', 'unknown')}"
            for r in repos
        )
        blobstore_usage = {
            bs.name: len(
                self.graph.get_incoming_relationships(
                    bs.id, RelationshipType.USES_BLOBSTORE
                )
            )
            for bs in blobstores
        }
        groups = {
            r.name: sorted(
                self._get_name(rel.target_id)
                for rel in self.graph.get_outgoing_relationships(
                    r.id, RelationshipType.MEMBER_OF_GROUP
                )
            )
            for r in repos
            if r.properties.get("type") == "group"
        }
        offline = sorted(r.name for r in repos if r.properties.get("online") is False)
        formats = {r.properties.get("format") for r in repos}

        return {
            "summary": (
                f"{len(repos)} repositories in {len(formats)} formats "
                f"on {len(blobstores)} blob stores; {len(offline)} offline."
            ),
            "findings": [
                {
                    "id": "inventory_overview",
                    "title": "Inventory Overview",
                    "severity": "info",
                    "confidence": "high",
                    "details": {
                        "entity_counts": dict(sorted(entity_counts.items())),
                        "repositories_by_format_and_type": dict(
                            sorted(by_format_and_type.items())
                        ),
                        "blobstore_repository_counts": blobstore_usage,
                        "group_members": groups,
                        "offline_repositories": offline,
                    },
                    "evidence": [
                        f"Graph contains {count} {kind} entities"
                        for kind, count in sorted(entity_counts.items())
                    ],
                }
            ],
            "limitations": self.graph.metadata.get("limitations", []),
        }

    def explain_storage_strategy(self) -> dict[str, Any]:
        """Explains how storage is utilized across the instance with evidence."""
        blobstores = self.graph.get_entities_by_type(EntityType.BLOBSTORE)

        details = []
        for bs in blobstores:
            incoming = self.graph.get_incoming_relationships(
                bs.id, RelationshipType.USES_BLOBSTORE
            )
            repo_names = [self._get_name(r.source_id) for r in incoming]

            details.append(
                {
                    "blobstore": bs.name,
                    "type": bs.properties.get("type", "unknown"),
                    "managed_repositories": repo_names,
                    "evidence": [
                        f"Relationship: Repository {name} -> USES_BLOBSTORE -> {bs.name}"
                        for name in repo_names
                    ],
                }
            )

        return {
            "summary": f"Data is distributed across {len(blobstores)} blob stores.",
            "findings": [
                {
                    "id": "storage_topology",
                    "title": "Storage Topology",
                    "severity": "info",
                    "confidence": "high",
                    "details": details,
                    "evidence": [f"Entity: {bs.name} exists" for bs in blobstores],
                }
            ],
            "limitations": [
                "Real-time disk usage requires direct OS/Cloud access, not available via REST API.",
                *self.graph.metadata.get("limitations", []),
            ],
        }

    def explain_repository(self, repo_name: str) -> dict[str, Any]:
        """Provides a complete semantic picture of a single repository with evidence."""
        repo_id = f"repo:{repo_name}"
        repo = self.graph.get_entity(repo_id)
        if not repo:
            return {"error": f"Repository '{repo_name}' not found."}

        storage_rels = self.graph.get_outgoing_relationships(
            repo_id, RelationshipType.USES_BLOBSTORE
        )
        storage_name = (
            self._get_name(storage_rels[0].target_id) if storage_rels else "Unknown"
        )

        # Read names from the repository: the graph drops the relationship
        # when the cleanup_policies collector could not load the policy.
        policies = list(repo.properties.get("cleanup_policies") or [])
        policy_details = [self._cleanup_policy(f"policy:{p}") for p in policies]

        group_rels = self.graph.get_incoming_relationships(
            repo_id, RelationshipType.MEMBER_OF_GROUP
        )
        parent_groups = [self._get_name(r.source_id) for r in group_rels]

        return {
            "summary": f"Repository '{repo_name}' is a {repo.properties.get('format')} {repo.properties.get('type')} repository.",
            "findings": [
                {
                    "id": "repo_config",
                    "severity": "info",
                    "confidence": "high",
                    "evidence": [
                        f"repo.type={repo.properties.get('type')}",
                        f"repo.storage={storage_name}",
                        f"repo.cleanup_policies={policies}",
                    ],
                    "details": {
                        "storage_backend": storage_name,
                        "cleanup_policies": policies,
                        "cleanup_policy_criteria": policy_details,
                        "member_of": parent_groups,
                    },
                }
            ],
            "limitations": self.graph.metadata.get("limitations", []),
        }

    def explain_security_model(self) -> dict[str, Any]:
        """Explains the security posture (Users, Roles, Privileges) with evidence."""
        users = self.graph.get_entities_by_type(EntityType.USER)
        roles = self.graph.get_entities_by_type(EntityType.ROLE)
        privs = self.graph.get_entities_by_type(EntityType.PRIVILEGE)

        active_users = [u for u in users if u.properties.get("status") == "active"]

        return {
            "summary": f"The instance has {len(users)} users, {len(roles)} roles, and {len(privs)} privileges defined.",
            "findings": [
                {
                    "id": "user_count",
                    "title": "User Inventory",
                    "severity": "info",
                    "confidence": "high",
                    "evidence": [f"security/users returns {len(users)} items"],
                    "details": {
                        "active_users": len(active_users),
                        "total_users": len(users),
                    },
                }
            ],
            "limitations": [
                "External LDAP/SAML user details may be incomplete depending on realm configuration.",
                *self.graph.metadata.get("limitations", []),
            ],
        }
