import asyncio

import httpx
from cryptography.fernet import Fernet

from prodog_gmail.config import Settings
from prodog_gmail.dynamic import DynamicService
from prodog_gmail.store import Store


def test_flow_detail_has_longer_timeout_without_changing_other_requests(tmp_path, monkeypatch):
    async def scenario():
        observed = []

        def handler(request):
            observed.append((request.url.path, request.extensions["timeout"]["read"]))
            return httpx.Response(200, json={"ok": True})

        settings = Settings(
            _env_file=None, database_path=tmp_path / "flow.db",
            token_encryption_key=Fernet.generate_key().decode(),
        )
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            service = DynamicService(Store(settings), client, "http://127.0.0.1:8000", None)
            monkeypatch.setattr(service, "get", lambda owner, job_id: {"run_id": "run"})
            assert await service.detail("owner", "job", "flow") == {"ok": True}
            assert await service.detail("owner", "job", "events", after=4) == {"ok": True}
            assert await service.detail("owner", "job", "result") == {"ok": True}

        assert observed == [
            ("/runs/run/flow", 120),
            ("/runs/run/events", 10),
            ("/runs/run/result", 10),
        ]

    asyncio.run(scenario())
