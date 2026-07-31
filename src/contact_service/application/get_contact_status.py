"""Безопасное чтение публичного состояния одного обращения."""

from contact_service.domain.models import Contact
from contact_service.domain.ports import ContactRepository


class GetContactStatus:
    def __init__(self, repository: ContactRepository) -> None:
        self._repository = repository

    async def execute(self, contact_id: str) -> Contact | None:
        return await self._repository.find_by_id(contact_id)
