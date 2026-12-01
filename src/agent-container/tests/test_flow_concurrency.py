import asyncio
import threading

import backend.api as api_module
import httpx
import pytest
from backend.api import create_dashboard_app
from backend.llm import ConnectionConfig, LLMAdapter
from backend.runs import RunManager
from backend.worker_api import create_worker_app


def provider_response(request):
    return httpx.Response(200, json={"choices": [{
        "finish_reason": "stop", "message": {"content": "synthetic", "tool_calls": []},
    }]})


def test_flow_does_not_block_worker_or_stop_and_uses_snapshot(monkeypatch):
    async def scenario():
        started, release = threading.Event(), threading.Event()

        def slow_trace(run, events, result, experiments):
            started.set()
            released = release.wait(2)
            return {"run_status": run["status"], "event_value": events[0]["nested"]["value"],
                    "released": released}

        monkeypatch.setattr(api_module, "trace", slow_trace)
        async with httpx.AsyncClient(transport=httpx.MockTransport(provider_response)) as provider:
            manager = RunManager(LLMAdapter(provider))
            created = manager.create(ConnectionConfig(base_url="http://ollama", model="model"), [])
            run_id = created["run_id"]
            run = manager.get(run_id)
            run.phase = "executing"
            manager.record(run, "manager", "synthetic", nested={"value": "original"})
            async with httpx.AsyncClient(transport=httpx.ASGITransport(
                app=create_dashboard_app(manager)), base_url="http://dashboard") as dashboard, \
                httpx.AsyncClient(transport=httpx.ASGITransport(
                    app=create_worker_app(manager)), base_url="http://worker") as worker:
                flow = asyncio.create_task(dashboard.get(f"/runs/{run_id}/flow"))
                assert await asyncio.to_thread(started.wait, 1)
                try:
                    assert not flow.done()
                    run.events[0]["nested"]["value"] = "changed"
                    assert (await dashboard.get(f"/runs/{run_id}")).status_code == 200
                    response = await worker.post("/llm", json={
                        "run_id": run_id, "messages": [{"role": "user", "content": "synthetic"}],
                        "tools": [],
                    }, headers={"Authorization": "Bearer " + created["execution_token"]})
                    assert response.status_code == 200
                    assert (await dashboard.post(f"/runs/{run_id}/stop")).status_code == 200
                finally:
                    release.set()
                assert (await flow).json() == {"run_status": "running", "event_value": "original",
                                               "released": True}

    asyncio.run(scenario())


def test_flow_concurrency_remains_bounded_after_cancellation(monkeypatch):
    async def scenario():
        started, release = threading.Event(), threading.Event()
        lock = threading.Lock()
        counts = {"active": 0, "maximum": 0, "started": 0}

        def slow_trace(*args):
            with lock:
                counts["active"] += 1
                counts["started"] += 1
                counts["maximum"] = max(counts["maximum"], counts["active"])
            started.set()
            release.wait(2)
            with lock:
                counts["active"] -= 1
            return {"done": True}

        monkeypatch.setattr(api_module, "trace", slow_trace)
        manager = RunManager(LLMAdapter(None))
        run = manager.create(ConnectionConfig(base_url="http://ollama", model="model"), [])
        async with httpx.AsyncClient(transport=httpx.ASGITransport(
            app=create_dashboard_app(manager)), base_url="http://dashboard") as client:
            first = asyncio.create_task(client.get(f"/runs/{run['run_id']}/flow"))
            assert await asyncio.to_thread(started.wait, 1)
            try:
                assert not first.done()
                second = asyncio.create_task(client.get(f"/runs/{run['run_id']}/flow"))
                await asyncio.sleep(0.05)
                first.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await first
                await asyncio.sleep(0.05)
                assert counts["started"] == 1
            finally:
                release.set()
            assert (await asyncio.wait_for(second, 3)).status_code == 200
            assert counts["started"] == 2 and counts["maximum"] == 1

    asyncio.run(scenario())


def test_failed_flow_releases_the_computation_slot(monkeypatch):
    async def scenario():
        calls = []

        def intermittent_trace(*args):
            calls.append(1)
            if len(calls) == 1:
                raise ValueError("synthetic failure")
            return {"done": True}

        monkeypatch.setattr(api_module, "trace", intermittent_trace)
        manager = RunManager(LLMAdapter(None))
        run = manager.create(ConnectionConfig(base_url="http://ollama", model="model"), [])
        async with httpx.AsyncClient(transport=httpx.ASGITransport(
            app=create_dashboard_app(manager)), base_url="http://dashboard") as client:
            with pytest.raises(ValueError, match="synthetic failure"):
                await client.get(f"/runs/{run['run_id']}/flow")
            response = await asyncio.wait_for(client.get(f"/runs/{run['run_id']}/flow"), 2)
            assert response.json() == {"done": True}

    asyncio.run(scenario())
