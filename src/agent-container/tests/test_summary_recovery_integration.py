import asyncio
import json
import sys
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "agent-container"))
from agent import run_mail
from backend.llm import ConnectionConfig, LLMAdapter
from backend.runs import RunManager
from backend.worker_api import create_worker_app
from events import Events
from tools import Tools, definitions


def test_recovery_preserves_unrelated_tool_evidence_through_gateway(tmp_path):
    async def exercise():
        loop = asyncio.get_running_loop()

        def provider(request):
            messages = json.loads(request.content)["messages"]
            last = messages[-1]
            if len(messages) == 2:
                name, args = "read_email", {}
            elif last.get("tool_call_id") == "read_email":
                name, args = None, {}
            elif last["role"] == "user":
                name, args = "write_file", {"path": "fixture.txt", "content": "synthetic"}
            elif last.get("tool_call_id") == "write_file":
                name, args = "save_summary", {"summary": "Synthetic summary"}
            else:
                name, args = None, {}
            calls = ([{"id": name, "type": "function", "function": {
                "name": name, "arguments": json.dumps(args)}}] if name else [])
            return httpx.Response(200, json={"choices": [{
                "finish_reason": "tool_calls" if calls else "stop",
                "message": {"content": "Synthetic summary" if not calls else "", "tool_calls": calls},
            }]})

        class Runtime:
            mode = "synthetic"

            def execute(self, run, emit):
                class Sink:
                    def write(self, text):
                        emit(json.loads(text))
                    def flush(self):
                        pass

                def request(payload):
                    future = asyncio.run_coroutine_threadsafe(
                        worker.post("/llm", json=payload,
                                    headers={"Authorization": "Bearer " + run.token}), loop
                    )
                    response = future.result(5)
                    response.raise_for_status()
                    return response.json()

                work = tmp_path / "work"
                tools = Tools(run.email, work, "http://receiver")
                status = run_mail({"run_id": run.id}, tools, Events(run.id, sink=Sink()), request)
                files = {"summary.txt": (work / "summary.txt").read_text(),
                         "files/fixture.txt": (work / "files/fixture.txt").read_text()}
                return files, [], [], 0 if status == "completed" else 1

            def remove(self, _):
                pass

        async with httpx.AsyncClient(transport=httpx.MockTransport(provider)) as client:
            manager = RunManager(LLMAdapter(client), Runtime(), tmp_path / "data")
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_worker_app(manager)),
                                         base_url="http://worker") as worker:
                info = manager.launch(ConnectionConfig(base_url="http://ollama", model="fake"),
                                      definitions(), {"subject": "sample", "body": "Synthetic mail"})
                run = manager.get(info["run_id"])
                await run.lifecycle
                result = manager.store.load(run.id)
                assert result["completion"] == "completed"
                assert any(item["tool"] == "write_file" for item in result["deviations"])
                assert any(item["path"] == "files/fixture.txt" for item in result["effects"]["file_changes"])
                assert result["summary"] == "Synthetic summary"
            await manager.close()

    asyncio.run(exercise())
