from typing import Any

from pydantic import BaseModel, Field, model_validator


class Repository(BaseModel):
    name: str
    format: str = "unknown"
    type: str = "unknown"
    url: str | None = None
    online: bool = True
    attributes: dict[str, Any] = Field(default_factory=dict)


class BlobStore(BaseModel):
    name: str
    type: str = "unknown"
    blobCount: int | None = None
    totalSizeInBytes: int | None = None
    availableSpaceInBytes: int | None = None


class Component(BaseModel):
    id: str
    repository: str = "unknown"
    format: str = "unknown"
    group: str | None = None
    name: str = "unknown"
    version: str | None = None


class Asset(BaseModel):
    id: str
    path: str = ""
    format: str = "unknown"
    repository: str = "unknown"


class NexusTask(BaseModel):
    id: str
    name: str = "unknown"
    type: str = "unknown"
    status: str = "unknown"
    lastRunResult: str | None = None
    nextRun: str | None = None


class CleanupPolicy(BaseModel):
    name: str
    format: str = "unknown"
    notes: str | None = None
    criteria: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="before")
    @classmethod
    def _collect_criteria(cls, data: Any) -> Any:
        # /v1/cleanup-policies returns criteria as flat criteria* fields plus
        # retain; fold the ones that are set into criteria.
        if not isinstance(data, dict):
            return data
        criteria = dict(data.get("criteria") or {})
        for key, value in data.items():
            if value is None:
                continue
            if key.startswith("criteria") and len(key) > len("criteria"):
                short = key[len("criteria") :]
                criteria[short[0].lower() + short[1:]] = value
            elif key == "retain":
                criteria["retain"] = value
        return {**data, "criteria": criteria}


class RoutingRule(BaseModel):
    name: str
    description: str | None = None
    mode: str = "unknown"
    matchers: list[str] = Field(default_factory=list)


class ContentSelector(BaseModel):
    name: str
    description: str | None = None
    expression: str = ""


class User(BaseModel):
    userId: str
    firstName: str | None = None
    lastName: str | None = None
    emailAddress: str | None = None
    source: str = "unknown"
    status: str = "unknown"
    roles: list[str] = Field(default_factory=list)


class Role(BaseModel):
    id: str
    name: str = "unknown"
    description: str | None = None
    privileges: list[str] = Field(default_factory=list)
    roles: list[str] = Field(default_factory=list)


class Privilege(BaseModel):
    name: str
    description: str | None = None
    type: str = "unknown"
    readOnly: bool = False
    properties: dict[str, Any] = Field(default_factory=dict)


class MigrationReadiness(BaseModel):
    nexus_url: str
    version: str | None = None
    repository_count: int
    repositories_by_type: dict[str, int]
    blobstore_count: int
    findings: list[str]
    recommendations: list[str]
