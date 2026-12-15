from nexus_mcp_server.models import CleanupPolicy, Privilege


def test_privilege_properties_defaults_to_empty_dict() -> None:
    privilege = Privilege(
        name="nx-all",
        description="All permissions",
        type="wildcard",
        readOnly=True,
    )

    assert privilege.properties == {}


def test_privilege_accepts_sparse_response() -> None:
    privilege = Privilege(name="nx-repository-view")

    assert privilege.type == "unknown"
    assert privilege.readOnly is False
    assert privilege.properties == {}


def test_cleanup_policy_folds_flat_criteria_fields() -> None:
    policy = CleanupPolicy.model_validate(
        {
            "name": "stale90d",
            "format": "raw",
            "criteriaLastBlobUpdated": 90,
            "criteriaLastDownloaded": None,
            "criteriaReleaseType": "RELEASES",
            "criteriaAssetRegex": ".*\\.tmp",
            "retain": None,
        }
    )

    assert policy.criteria == {
        "lastBlobUpdated": 90,
        "releaseType": "RELEASES",
        "assetRegex": ".*\\.tmp",
    }


def test_cleanup_policy_keeps_nested_criteria() -> None:
    policy = CleanupPolicy(name="legacy", criteria={"lastDownloaded": 30})

    assert policy.criteria == {"lastDownloaded": 30}
