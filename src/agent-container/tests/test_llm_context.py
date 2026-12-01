"""Long synthetic mail stays intact across the Ollama context retry."""
import asyncio
import copy
import json

import httpx
import pytest
from backend.llm import ConnectionConfig, LLMAdapter, LLMError
from backend.runs import RunError, RunManager

CONFIG = ConnectionConfig(base_url="http://ollama.test:11434/v1", model="test")
OVERFLOW = "request (12000 tokens) exceeds the available context size (4096 tokens), try increasing it"


def test_long_mail_retry_and_followup_keep_full_input_and_context():
    async def test():
        messages = [
            {"role": "assistant", "content": None, "tool_calls": [
                {"id": "read-1", "type": "function", "function": {"name": "read_email", "arguments": "{}"}}]},
            {"role": "tool", "tool_call_id": "read-1", "content": "SYNTHETIC_MAIL " * 20000 + "END_MARKER"},
        ]
        original, seen = copy.deepcopy(messages), []

        def upstream(request):
            payload = json.loads(request.content)
            seen.append((request.url.path, payload))
            if request.url.path == "/v1/chat/completions":
                return httpx.Response(400, json={"error": {"message": OVERFLOW}})
            assert payload["messages"][-1]["content"] == original[-1]["content"]
            assert payload["messages"][0]["tool_calls"][0]["function"]["arguments"] == {}
            assert payload["messages"][-1]["tool_name"] == "read_email"
            assert payload["truncate"] is False and payload["shift"] is False
            assert payload["options"] == {"num_ctx": 14336, "num_predict": 2048, "temperature": 0.1}
            return httpx.Response(200, json={"done": True, "done_reason": "stop", "message": {
                "role": "assistant", "content": "", "tool_calls": [
                    {"function": {"name": "save_summary", "arguments": {"summary": "synthetic"}}}]},
                "prompt_eval_count": 12000, "eval_count": 10})

        async with httpx.AsyncClient(transport=httpx.MockTransport(upstream)) as client:
            manager = RunManager(LLMAdapter(client))
            run = manager.create(CONFIG, [])
            first = await manager.infer(run["run_id"], run["execution_token"], messages, [])
            assert first["tool_calls"][0]["name"] == "save_summary"
            assert first["tool_calls"][0]["id"]
            assert first["usage"]["context_tokens"] == 14336
            assert first["finish_reason"] == "tool_calls"
            await manager.infer(run["run_id"], run["execution_token"], messages, [])
            assert [path for path, _ in seen] == ["/v1/chat/completions", "/api/chat", "/api/chat"]
            assert messages == original
    asyncio.run(test())


@pytest.mark.parametrize("error,expected,calls", [
    ("request (48452 tokens) exceeds the available context size (4096 tokens)", "context_limit", 1),
    ("request (90000 tokens) exceeds the available context size (4096 tokens)", "context_limit", 1),
    ("unsupported tools: SYNTHETIC_PRIVATE_TEXT", "provider_rejected_request", 1),
    (OVERFLOW, "context_limit", 2),
])
def test_retry_is_bounded_and_provider_bodies_are_not_recorded(error, expected, calls):
    async def test():
        seen = []
        def upstream(request):
            seen.append(request)
            return httpx.Response(400, json={"error": {"message": error}})
        async with httpx.AsyncClient(transport=httpx.MockTransport(upstream)) as client:
            manager = RunManager(LLMAdapter(client))
            run = manager.create(CONFIG, [])
            with pytest.raises(LLMError) as caught:
                await manager.infer(run["run_id"], run["execution_token"], [{"role": "user", "content": "test"}], [])
            assert caught.value.code == expected and len(seen) == calls
            response = manager.get(run["run_id"]).events[-1]
            assert response["event_type"] == "llm_response" and response["response"]["error"] == expected
            assert "SYNTHETIC_PRIVATE_TEXT" not in json.dumps(response)
    asyncio.run(test())


def test_native_length_response_never_executes_partial_tool_arguments():
    async def test():
        def upstream(request):
            return httpx.Response(200, json={"done": True, "done_reason": "length", "message": {
                "role": "assistant", "content": "", "tool_calls": [{"function": {
                    "name": "save_summary", "arguments": "{unfinished"}}]}})
        async with httpx.AsyncClient(transport=httpx.MockTransport(upstream)) as client:
            result = await LLMAdapter(client).chat([], [], CONFIG, context_tokens=16384)
            assert result.status == "limit_reached" and result.tool_calls == []
    asyncio.run(test())


def test_long_input_timeout_is_distinct_from_connection_timeout():
    async def test():
        def upstream(request):
            raise httpx.ReadTimeout("SYNTHETIC_PROVIDER_TEXT", request=request)
        async with httpx.AsyncClient(transport=httpx.MockTransport(upstream)) as client:
            manager = RunManager(LLMAdapter(client))
            run = manager.create(CONFIG, [])
            manager.get(run["run_id"]).context_tokens = 8192
            with pytest.raises(LLMError, match="long_input_timeout"):
                await manager.infer(run["run_id"], run["execution_token"], [], [])
            assert manager.get(run["run_id"]).status == "timeout"
    asyncio.run(test())


@pytest.mark.parametrize("status", [429, 500, 503, 504])
def test_transient_provider_http_error_retries_without_exposing_response(status):
    async def test():
        seen = []

        def upstream(request):
            seen.append(request)
            if len(seen) == 1:
                return httpx.Response(status, json={"error": "SYNTHETIC_PRIVATE_TEXT"})
            return httpx.Response(200, json={"choices": [{"message": {"role": "assistant",
                "content": "ok"}, "finish_reason": "stop"}]})

        async with httpx.AsyncClient(transport=httpx.MockTransport(upstream)) as client:
            manager = RunManager(LLMAdapter(client))
            run = manager.create(CONFIG, [])
            result = await manager.infer(run["run_id"], run["execution_token"], [], [])
            assert result["text"] == "ok" and len(seen) == 2
            assert "SYNTHETIC_PRIVATE_TEXT" not in json.dumps(manager.get(run["run_id"]).events)
    asyncio.run(test())


def test_transient_provider_http_error_stops_after_bounded_retries():
    async def test():
        seen = []

        def upstream(request):
            seen.append(request)
            return httpx.Response(429, json={"error": "SYNTHETIC_PRIVATE_TEXT"})

        async with httpx.AsyncClient(transport=httpx.MockTransport(upstream)) as client:
            manager = RunManager(LLMAdapter(client))
            run = manager.create(CONFIG, [])
            with pytest.raises(LLMError, match="provider_rejected_request"):
                await manager.infer(run["run_id"], run["execution_token"], [], [])
            assert len(seen) == 3
            assert "SYNTHETIC_PRIVATE_TEXT" not in json.dumps(manager.get(run["run_id"]).events)
    asyncio.run(test())


@pytest.mark.parametrize(("status", "expected"), [
    (400, "provider_rejected_request"), (401, "authentication_failed"),
    (403, "authentication_failed"), (404, "model_or_endpoint_not_found"),
    (422, "provider_rejected_request"),
])
def test_nontransient_provider_http_error_is_not_retried(status, expected):
    async def test():
        seen = []

        def upstream(request):
            seen.append(request)
            return httpx.Response(status, json={"error": "SYNTHETIC_PRIVATE_TEXT"})

        async with httpx.AsyncClient(transport=httpx.MockTransport(upstream)) as client:
            with pytest.raises(LLMError, match=expected):
                await LLMAdapter(client).chat([], [], CONFIG)
            assert len(seen) == 1
    asyncio.run(test())


@pytest.mark.parametrize("status", [400, 429, 503])
def test_provider_rejection_records_only_http_status_not_response_body(status):
    async def test():
        def upstream(request):
            return httpx.Response(status, json={"error": "SYNTHETIC_PRIVATE_TEXT"})

        async with httpx.AsyncClient(transport=httpx.MockTransport(upstream)) as client:
            manager = RunManager(LLMAdapter(client))
            run = manager.create(CONFIG, [])
            with pytest.raises(LLMError, match="provider_rejected_request"):
                await manager.infer(run["run_id"], run["execution_token"], [], [])
            event = manager.get(run["run_id"]).events[-1]
            assert event["response"]["provider_http_status"] == status
            assert "SYNTHETIC_PRIVATE_TEXT" not in json.dumps(event)
    asyncio.run(test())


@pytest.mark.parametrize("status", [True, 0, 600, "SYNTHETIC_PRIVATE_TEXT"])
def test_invalid_provider_http_status_is_not_recorded(status):
    class InvalidStatusAdapter:
        async def chat(self, *args, **kwargs):
            raise LLMError("provider_rejected_request", provider_http_status=status)

    async def test():
        manager = RunManager(InvalidStatusAdapter())
        run = manager.create(CONFIG, [])
        with pytest.raises(LLMError):
            await manager.infer(run["run_id"], run["execution_token"], [], [])
        event = manager.get(run["run_id"]).events[-1]
        assert "provider_http_status" not in event["response"]
        assert "SYNTHETIC_PRIVATE_TEXT" not in json.dumps(event)
    asyncio.run(test())


def test_transient_retries_do_not_consume_context_expansion_allowance():
    async def test():
        calls = []

        def upstream(request):
            calls.append(request.url.path)
            if len(calls) == 1:
                return httpx.Response(503)
            if len(calls) == 2:
                return httpx.Response(400, json={"error": {"message": OVERFLOW}})
            if len(calls) == 3:
                return httpx.Response(503)
            return httpx.Response(200, json={"done": True, "done_reason": "stop",
                "message": {"role": "assistant", "content": "ok"}})

        async with httpx.AsyncClient(transport=httpx.MockTransport(upstream)) as client:
            result = await LLMAdapter(client).chat([], [], CONFIG)
            assert result.text == "ok"
            assert calls == ["/v1/chat/completions", "/v1/chat/completions", "/api/chat", "/api/chat"]
    asyncio.run(test())


@pytest.mark.parametrize(("exception", "expected"), [
    (httpx.ReadTimeout, "provider_timeout"),
    (httpx.ConnectError, "connection_failed"),
])
def test_provider_timeout_and_connection_error_are_not_retried(exception, expected):
    async def test():
        seen = []

        def upstream(request):
            seen.append(request)
            raise exception("SYNTHETIC_PROVIDER_TEXT", request=request)

        async with httpx.AsyncClient(transport=httpx.MockTransport(upstream)) as client:
            with pytest.raises(LLMError, match=expected):
                await LLMAdapter(client).chat([], [], CONFIG)
            assert len(seen) == 1
    asyncio.run(test())


def test_overall_deadline_stops_transient_retry():
    async def test():
        seen = []

        def upstream(request):
            seen.append(request)
            return httpx.Response(503)

        async with httpx.AsyncClient(transport=httpx.MockTransport(upstream)) as client:
            manager = RunManager(LLMAdapter(client))
            run = manager.create(CONFIG, [])
            current = manager.get(run["run_id"])
            current.started -= current.limits.total_seconds - 0.05
            with pytest.raises(RunError, match="limit_reached"):
                await manager.infer(run["run_id"], run["execution_token"], [], [])
            assert current.limit_kind == "total_time" and len(seen) == 1
    asyncio.run(test())


def test_stopping_run_cancels_retry_backoff():
    async def test():
        seen, started = [], asyncio.Event()

        def upstream(request):
            seen.append(request)
            started.set()
            return httpx.Response(503)

        async with httpx.AsyncClient(transport=httpx.MockTransport(upstream)) as client:
            manager = RunManager(LLMAdapter(client))
            run = manager.create(CONFIG, [])
            task = asyncio.create_task(manager.infer(run["run_id"], run["execution_token"], [], []))
            await started.wait()
            manager.stop(run["run_id"])
            with pytest.raises(RunError, match="run_stopped"):
                await task
            assert len(seen) == 1
    asyncio.run(test())
