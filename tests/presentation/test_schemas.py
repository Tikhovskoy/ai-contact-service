import pytest
from pydantic import ValidationError

from contact_service.presentation.schemas import ContactRequest


def valid_payload() -> dict[str, object]:
    return {
        "name": "  Анна   Иванова  ",
        "phone": "+7 (999) 123-45-67",
        "email": "Anna@EXAMPLE.COM",
        "comment": "  Нужна оценка разработки API.  ",
    }


def test_contact_request_normalizes_public_fields() -> None:
    request = ContactRequest.model_validate(valid_payload())

    assert request.name == "Анна Иванова"
    assert request.phone == "+79991234567"
    assert str(request.email) == "Anna@example.com"
    assert request.comment == "Нужна оценка разработки API."


@pytest.mark.parametrize(
    ("field", "value", "code"),
    [
        ("name", "A", "string_too_short"),
        ("name", "Test <script>", "invalid_name"),
        ("phone", "123", "invalid_phone"),
        ("email", "not-an-email", "value_error"),
        ("email", "a@example.com\r\nBcc:x@example.com", "invalid_email"),
        ("comment", "short", "string_too_short"),
        ("comment", "valid text\u0000more", "invalid_comment"),
    ],
)
def test_contact_request_rejects_invalid_fields(field: str, value: str, code: str) -> None:
    payload = valid_payload()
    payload[field] = value

    with pytest.raises(ValidationError) as caught:
        ContactRequest.model_validate(payload)

    assert caught.value.errors()[0]["type"] == code


def test_invalid_phone_error_explains_expected_input() -> None:
    payload = valid_payload()
    payload["phone"] = "8999"

    with pytest.raises(ValidationError) as caught:
        ContactRequest.model_validate(payload)

    message = caught.value.errors()[0]["msg"]
    assert "E.164" not in message
    assert "+7 999 123-45-67" in message


def test_contact_request_rejects_extra_fields() -> None:
    payload = valid_payload()
    payload["unexpected"] = True

    with pytest.raises(ValidationError) as caught:
        ContactRequest.model_validate(payload)

    assert caught.value.errors()[0]["type"] == "extra_forbidden"


@pytest.mark.parametrize("field", ["name", "phone", "email", "comment"])
def test_contact_request_requires_every_pdf_field(field: str) -> None:
    payload = valid_payload()
    del payload[field]

    with pytest.raises(ValidationError) as caught:
        ContactRequest.model_validate(payload)

    assert caught.value.errors()[0]["type"] == "missing"
