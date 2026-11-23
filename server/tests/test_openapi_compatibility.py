from fastapi.routing import APIRoute

from api.routes.documents.metadata import MetadataIngestEvent
from api.routes.documents.metadata import router as metadata_router
from api.routes.employees.sync import EmployeesSyncProgressEvent
from main import app


def test_openapi_names_remain_stable_after_internal_renames() -> None:
    openapi = app.openapi()

    assert openapi["paths"]["/api/v1/employees/sync"]["post"]["operationId"] == (
        "sync_employees_endpoint_api_v1_employees_sync_post"
    )
    assert (
        openapi["paths"]["/api/v1/documents/groups/drives"]["get"]["operationId"]
        == "get_group_drives_endpoint_api_v1_documents_groups_drives_get"
    )
    assert (
        openapi["paths"]["/api/v1/documents/groups/{group_id}/metadata"]["post"][
            "operationId"
        ]
        == "ingest_group_metadata_endpoint_api_v1_documents_groups__group_id__metadata_post"
    )

    schemas = openapi["components"]["schemas"]
    assert "EmployeesSyncRequestBody" in schemas
    assert "DriveMetadataSelectorBody" in schemas
    assert "MetadataIngestRequestBody" in schemas
    assert (
        openapi["paths"]["/api/v1/employees/sync"]["post"]["requestBody"]["content"][
            "application/json"
        ]["schema"]["$ref"]
        == "#/components/schemas/EmployeesSyncRequestBody"
    )
    assert (
        openapi["paths"]["/api/v1/documents/groups/{group_id}/metadata"]["post"][
            "requestBody"
        ]["content"]["application/json"]["schema"]["$ref"]
        == "#/components/schemas/MetadataIngestRequestBody"
    )
    assert (
        schemas["MetadataIngestRequestBody"]["properties"]["include"]["items"]["$ref"]
        == "#/components/schemas/DriveMetadataSelectorBody"
    )
    employee_request = schemas["EmployeesSyncRequestBody"]["properties"]
    assert "limit_count" in employee_request
    assert "limit" not in employee_request


def test_employee_sync_progress_event_schema_documents_provisional_counts() -> None:
    schema = EmployeesSyncProgressEvent.model_json_schema()

    assert schema["description"] == (
        "Counts are provisional in progress events and committed in complete events."
    )
    properties = schema["properties"]
    assert {
        "processed_count",
        "total_count",
        "available_count",
        "created_count",
        "updated_count",
        "unchanged_count",
    } <= set(properties)
    assert not {
        "processed",
        "total",
        "available",
        "created",
        "updated",
        "unchanged",
    } & set(properties)

    metadata_properties = MetadataIngestEvent.model_json_schema()["properties"]
    assert {
        "processed_count",
        "total_count",
        "available_count",
    } <= set(metadata_properties)
    assert not {"processed", "total", "available"} & set(metadata_properties)


def test_openapi_documents_conflict_and_not_found_responses() -> None:
    paths = app.openapi()["paths"]

    for path in (
        "/api/v1/employees/sync",
        "/api/v1/ubwfris/snapshots/ib",
        "/api/v1/ubwfris/snapshots/rha",
    ):
        assert "409" in paths[path]["delete"]["responses"]

    assert "404" in paths["/api/v1/operations/{operation_id}"]["get"]["responses"]

    metadata_delete = next(
        route
        for route in metadata_router.routes
        if isinstance(route, APIRoute)
        and route.path == "/metadata"
        and route.methods is not None
        and "DELETE" in route.methods
    )
    assert 409 in metadata_delete.responses
