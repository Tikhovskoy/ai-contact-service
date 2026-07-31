"""Публичные HTTP-схемы и нормализация входных данных."""

import re
import unicodedata
from datetime import datetime
from enum import StrEnum
from typing import Annotated, Any

import phonenumbers
from pydantic import BaseModel, ConfigDict, EmailStr, Field, StringConstraints, field_validator
from pydantic_core import PydanticCustomError

NAME_PATTERN = re.compile(r"^[^\W\d_]+(?:[ '\-][^\W\d_]+)*$", re.UNICODE)


class ContactRequest(BaseModel):
    """Проверенный запрос публичного endpoint обращений."""

    model_config = ConfigDict(
        extra="forbid",
        json_schema_extra={
            "examples": [
                {
                    "name": "Анна Иванова",
                    "phone": "+79991234567",
                    "email": "anna@example.com",
                    "comment": "Нужна оценка разработки API для сервиса бронирования.",
                }
            ]
        },
    )

    name: Annotated[str, StringConstraints(min_length=2, max_length=100)]
    phone: str
    email: Annotated[EmailStr, Field(max_length=254)]
    comment: Annotated[str, StringConstraints(min_length=10, max_length=4000)]

    @field_validator("name", mode="before")
    @classmethod
    def normalize_name(cls, value: object) -> object:
        if not isinstance(value, str):
            return value
        normalized = " ".join(unicodedata.normalize("NFC", value).split())
        if normalized and not NAME_PATTERN.fullmatch(normalized):
            raise PydanticCustomError(
                "invalid_name",
                "Имя может содержать только буквы, пробелы, дефисы и апострофы",
            )
        return normalized

    @field_validator("phone", mode="before")
    @classmethod
    def normalize_phone(cls, value: object) -> object:
        if not isinstance(value, str):
            return value
        candidate = value.strip()
        if any(character in candidate for character in ("\r", "\n")):
            raise PydanticCustomError("invalid_phone", "Телефон содержит недопустимые символы")
        try:
            parsed = phonenumbers.parse(candidate, None)
        except phonenumbers.NumberParseException as exc:
            raise PydanticCustomError(
                "invalid_phone",
                "Введите номер с кодом страны, например +7 999 123-45-67",
            ) from exc
        if not phonenumbers.is_valid_number(parsed):
            raise PydanticCustomError(
                "invalid_phone",
                "Проверьте номер телефона, например +7 999 123-45-67",
            )
        return phonenumbers.format_number(parsed, phonenumbers.PhoneNumberFormat.E164)

    @field_validator("email", mode="before")
    @classmethod
    def reject_email_control_characters(cls, value: object) -> object:
        if isinstance(value, str) and any(character in value for character in ("\r", "\n")):
            raise PydanticCustomError("invalid_email", "Email содержит недопустимые символы")
        return value

    @field_validator("comment", mode="before")
    @classmethod
    def normalize_comment(cls, value: object) -> object:
        if not isinstance(value, str):
            return value
        normalized = unicodedata.normalize("NFC", value).strip()
        if any(unicodedata.category(character) == "Cc" for character in normalized):
            raise PydanticCustomError(
                "invalid_comment",
                "Комментарий содержит управляющие символы",
            )
        return normalized


class PublicProcessingStatus(StrEnum):
    ACCEPTED = "accepted"
    PROCESSING = "processing"
    PARTIAL = "partial"


class PublicDependencyStatus(BaseModel):
    status: str
    simulated: bool = False


class PublicAIStatus(PublicDependencyStatus):
    category: str | None = None
    urgency: str | None = None
    sentiment: str | None = None
    summary: str | None = None
    tags: tuple[str, ...] = ()


class PublicDeliveryStatus(PublicDependencyStatus):
    owner: str
    user: str
    pending_jobs: int


class ContactResponseData(BaseModel):
    id: str
    status: PublicProcessingStatus
    message: str
    mode: str
    ai: PublicAIStatus
    delivery: PublicDeliveryStatus
    created_at: datetime
    expires_at: datetime | None = None


class ContactResponse(BaseModel):
    data: ContactResponseData
    request_id: str


class Problem(BaseModel):
    type: str
    title: str
    status: int
    code: str
    detail: str
    request_id: str
    errors: list[dict[str, Any]] | None = None
