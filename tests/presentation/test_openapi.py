from contact_service.config import AppEnvironment, Settings
from contact_service.main import create_app


def test_openapi_documents_required_paths_statuses_and_constraints() -> None:
    schema = create_app(Settings(app_environment=AppEnvironment.TEST, _env_file=None)).openapi()
    operation = schema["paths"]["/api/contact"]["post"]

    assert operation["operationId"] == "submit_contact"
    assert set(operation["responses"]) >= {
        "201",
        "202",
        "400",
        "409",
        "413",
        "415",
        "422",
        "429",
        "500",
        "503",
    }
    request_schema = schema["components"]["schemas"]["ContactRequest"]
    assert request_schema["required"] == ["name", "phone", "email", "comment"]
    assert request_schema["properties"]["name"]["maxLength"] == 100
    assert request_schema["properties"]["comment"]["maxLength"] == 4000
    assert "/api/health/live" in schema["paths"]
    assert "/api/health/ready" in schema["paths"]
    assert "/api/contact/{contact_id}/status" in schema["paths"]
