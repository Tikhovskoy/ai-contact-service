import asyncio
import json
from pathlib import Path

import pytest

from contact_service.config import AppEnvironment, Settings
from contact_service.worker import run, run_loop


class IdleProcessor:
    def __init__(self) -> None:
        self.called = asyncio.Event()

    async def process_due(self, *, limit: int, contact_id: str | None = None) -> int:
        self.called.set()
        return 0


class RecordingCleaner:
    def __init__(self, stop_event: asyncio.Event) -> None:
        self.stop_event = stop_event
        self.calls = 0

    async def execute(self, *, limit: int) -> int:
        self.calls += 1
        self.stop_event.set()
        return 1


@pytest.mark.asyncio
async def test_worker_loop_stops_without_waiting_for_poll_timeout() -> None:
    processor = IdleProcessor()
    stop_event = asyncio.Event()
    task = asyncio.create_task(run_loop(processor, stop_event, batch_size=20, poll_seconds=60))
    await processor.called.wait()

    stop_event.set()
    await asyncio.wait_for(task, timeout=1)


@pytest.mark.asyncio
async def test_worker_periodically_runs_demo_retention_cleanup() -> None:
    processor = IdleProcessor()
    stop_event = asyncio.Event()
    cleaner = RecordingCleaner(stop_event)

    await run_loop(
        processor,
        stop_event,
        batch_size=20,
        poll_seconds=60,
        retention_cleaner=cleaner,
        cleanup_interval_seconds=60,
    )

    assert cleaner.calls == 1


@pytest.mark.asyncio
async def test_worker_composition_starts_and_releases_resources(tmp_path: Path) -> None:
    log_file = tmp_path / "worker.jsonl"
    settings = Settings(
        _env_file=None,
        app_environment=AppEnvironment.TEST,
        database_url="sqlite+aiosqlite://",
        log_file=log_file,
        ai_enabled=False,
        email_enabled=False,
    )
    stop_event = asyncio.Event()
    stop_event.set()

    await run(settings=settings, stop_event=stop_event)

    events = [json.loads(line)["event"] for line in log_file.read_text("utf-8").splitlines()]
    assert events == ["delivery_worker_started", "delivery_worker_stopped"]
