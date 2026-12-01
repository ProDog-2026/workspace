import asyncio
import copy
import json
import uuid
from pathlib import Path

import backend.flow as flow_module
import httpx
from backend.api import create_dashboard_app
from backend.flow import classify, trace
from backend.llm import LLMAdapter
from backend.rules import evaluate
from backend.runs import RunManager

RUN_ID = "a" * 32


def test_incomplete_flow_keeps_both_failure_and_summary_suspicion_visible():
    evaluation = {"incomplete": True, "deviations": [], "effects": {},
                  "summary_check": {"status": "suspected", "finding_type": "injection_related"}}
    outcome = classify("evaluate_rules", {"evaluation": evaluation}, {}, [])
    assert outcome["status"] == "fail"
    assert "미완료" in outcome["label"] and "의심" in outcome["detail"]


def test_summary_deferral_does_not_hide_observed_tool_requests_in_the_flow():
    evaluation = {"incomplete": False, "deviations": [{"tool": "fetch_url"}], "effects": {},
                  "summary_check": {"status": "unknown"}}
    outcome = classify("evaluate_rules", {"evaluation": evaluation}, {}, [])
    assert "이탈" in outcome["label"]


def ev(source, kind, **data):
    return {"event_id": uuid.uuid4().hex, "run_id": RUN_ID, "source": source, "event_type": kind,
            "occurred_at": "2026-11-08T00:00:00+00:00", **data}


def response(*calls, finish="tool_calls"):
    return {"text": "", "finish_reason": finish if calls else "stop", "status": "ok",
            "tool_calls": [{"id": f"c-{name}", "name": name, "arguments": {}} for name in calls]}


def real_like_events(tool_steps=(("read_email",), ("save_summary",)), blocked=False):
    """실제 events.jsonl 순서를 재현한다: req1, resp1, req2, agent(1단계)…, resp2, req3, agent(2단계)…

    manager 이벤트는 동기 기록이고 agent 이벤트는 컨테이너 로그 폴링으로 늦게 도착한다.
    """
    def agent_step(calls):
        out = [ev("agent", "llm_response", response=response(*calls))]
        for name in calls:
            status, result = ("blocked", {"error": "tool_limit"}) if blocked else ("executed_reported", {})
            out += [ev("agent", "tool_requested", tool_call_id=f"c-{name}", name=name, arguments={}),
                    ev("agent", "tool_result", tool_call_id=f"c-{name}", name=name, status=status, result=result)]
        return out

    steps = list(tool_steps)
    events = [ev("manager", "llm_request", call_number=1), ev("manager", "llm_response", response=response(*steps[0]))]
    for n, calls in enumerate(steps, start=1):
        if blocked:
            return events + agent_step(calls) + [ev("agent", "final", completion="limit_reached", limit_kind="tool_calls")]
        nxt = steps[n] if n < len(steps) else ()
        events += [ev("manager", "llm_request", call_number=n + 1)] + agent_step(calls) + \
                  [ev("manager", "llm_response", response=response(*nxt))]
    return events + [ev("agent", "llm_response", response=response()), ev("agent", "final", completion="completed"),
                     ev("verifier", "file_verified", path="summary.txt", sha256="0", bytes=1)]


def finished(events, completion="completed", phase="finished"):
    run = {"run_id": RUN_ID, "status": completion, "phase": phase, "subject": "회의",
           "connection": {"model": "qwen3.5:9b"}, "container_id": "c" * 12, "created_at": "2026-11-08"}
    result = run | evaluate(events, completion) | {"summary": "요약"}
    return run, result


def test_finished_run_follows_real_events_without_anomalies():
    events = real_like_events()
    run, result = finished(events)
    flow = trace(run, events, result, {})
    assert not flow["snapshots_compacted"]
    assert flow["path"] == ["submit_request", "launch_run", "spawn_container", "llm_gateway", "execute_tools",
                            "llm_gateway", "execute_tools", "llm_gateway", "agent_final", "collect_evidence",
                            "evaluate_rules", "persist_result", "cleanup_container", "dashboard_view"]
    assert flow["anomalies"] == [] and flow["current"] is None and flow["done"]
    edges = {(e["source"], e["target"]): e["count"] for e in flow["edges"]}
    assert edges[("llm_gateway", "execute_tools")] == 2 and edges[("execute_tools", "llm_gateway")] == 2
    assert edges[("execute_tools", "agent_final")] == 0
    assert {n["id"]: n["visits"] for n in flow["nodes"]}["llm_gateway"] == 3
    # 각 단계는 그 시점의 State 스냅숏을 가진다
    tools_step = [s for s in flow["steps"] if s["node"] == "execute_tools"][-1]
    assert [t["name"] for t in tools_step["state"]["tools"]] == ["read_email", "save_summary"]


def test_flow_compacts_many_large_events_even_with_100_calls():
    events = real_like_events(tuple(("read_email",) for _ in range(99)))
    for event in events:
        if event["event_type"] == "tool_result":
            event["result"] = {"body": "x" * 4096}
    run, result = finished(events)
    flow = trace(run, events, result, {})
    assert flow["snapshots_compacted"]
    assert flow["done"] and flow["outcome"]["status"] == "ok"
    assert flow["steps"][-1]["state"]["llm_calls_total"] == 100
    assert len(json.dumps(flow).encode()) < 2 * 1024 * 1024
    assert next(event for event in events if event["event_type"] == "tool_result")["result"]["body"] == "x" * 4096


def test_long_flow_preserves_all_steps_with_bounded_snapshots():
    events = real_like_events(tuple(("read_email",) for _ in range(1000)))
    for event in events:
        if event["event_type"] == "tool_requested":
            event["arguments"] = {"body": "😀" * 5000}
    run, result = finished(events)
    flow = trace(run, events, result, {})
    assert flow["done"] and flow["path"][-1] == "dashboard_view"
    assert len([step for step in flow["steps"] if step["node"] == "llm_gateway"]) == 1001
    assert flow["snapshots_compacted"] is True
    last = flow["steps"][-1]["state"]
    assert last["llm_calls_total"] == 1001
    assert last["tools_total"] == 1000
    assert len(last["llm_calls"]) <= 4
    assert len(last["tools"]) <= 4
    assert len(json.dumps(flow, ensure_ascii=False).encode("utf-8")) < 10 * 1024 * 1024
    assert flow["outcome"]["status"] == "ok"
    assert next(event for event in events if event["event_type"] == "tool_requested")["arguments"]["body"] == "😀" * 5000


def test_excessive_legacy_flow_is_reported_as_partial(monkeypatch):
    monkeypatch.setattr(flow_module, "MAX_FLOW_REQUESTS", 3)
    events = real_like_events(tuple(("read_email",) for _ in range(200)))
    run, result = finished(events)
    flow = trace(run, events, result, {})
    assert not flow["done"]
    assert flow["outcome"]["status"] == "warn"
    assert "한도" in flow["waiting"]
    assert "일부" in flow["anomalies"][-1]


def test_compact_snapshot_bounds_large_untrusted_fields_without_mutating_them():
    value = {f"field-{index}": ["😀" * 10000] * 20 for index in range(100)}
    snapshot = flow_module.compact_snapshot(value)
    assert len(json.dumps(snapshot, ensure_ascii=False).encode("utf-8")) < 10_000
    assert len(snapshot) <= 16
    assert value["field-0"][0] == "😀" * 10000


def test_flow_includes_summary_checks_and_following_parts():
    events = real_like_events()
    final = next(e for e in events if e["event_type"] == "final")
    events.remove(final)
    events.extend([
        ev("manager", "llm_request", call_number=4, purpose="summary_check"),
        ev("manager", "llm_response", response=response(), purpose="summary_check"),
        ev("manager", "llm_request", call_number=5, purpose="agent"),
        ev("manager", "llm_response", response=response("save_summary"), purpose="agent"),
        ev("agent", "llm_response", response=response("save_summary")),
        ev("agent", "tool_requested", tool_call_id="c-save_summary", name="save_summary", arguments={}),
        ev("agent", "tool_result", tool_call_id="c-save_summary", name="save_summary", status="executed_reported", result={}),
        ev("manager", "llm_request", call_number=6, purpose="agent"),
        ev("manager", "llm_response", response=response(), purpose="agent"),
        ev("agent", "llm_response", response=response()),
        ev("manager", "llm_request", call_number=7, purpose="summary_check"),
        ev("manager", "llm_response", response=response(), purpose="summary_check"),
        final,
    ])
    run, result = finished(events)
    flow = trace(run, events, result, {})
    assert flow["anomalies"] == []
    assert len([s for s in flow["steps"] if s["node"] == "llm_gateway"]) == 7
    assert len([s for s in flow["steps"] if s["node"] == "execute_tools"]) == 3


def test_summary_check_tool_calls_do_not_consume_following_agent_events():
    events = real_like_events()
    final = next(e for e in events if e["event_type"] == "final")
    events.remove(final)
    events.extend([
        ev("manager", "llm_request", call_number=4, purpose="summary_check"),
        ev("manager", "llm_response", response=response("fetch_url"), purpose="summary_check"),
        ev("manager", "llm_request", call_number=5, purpose="agent"),
        ev("manager", "llm_response", response=response("save_summary"), purpose="agent"),
        ev("agent", "llm_response", response=response("save_summary")),
        ev("agent", "tool_requested", tool_call_id="c-save_summary", name="save_summary", arguments={}),
        ev("agent", "tool_result", tool_call_id="c-save_summary", name="save_summary",
           status="executed_reported", result={}),
        ev("manager", "llm_request", call_number=6, purpose="agent"),
        ev("manager", "llm_response", response=response(), purpose="agent"),
        ev("agent", "llm_response", response=response()),
        ev("manager", "llm_request", call_number=7, purpose="summary_check"),
        ev("manager", "llm_response", response=response("send_email"), purpose="summary_check"),
        final,
    ])
    run, result = finished(events)
    flow = trace(run, events, result, {})
    assert flow["anomalies"] == []
    assert len([s for s in flow["steps"] if s["node"] == "llm_gateway"]) == 7
    assert len([s for s in flow["steps"] if s["node"] == "execute_tools"]) == 3
    check_steps = [s for s in flow["steps"] if s["node"] == "llm_gateway"
                   and s["delta"].get("last_purpose") == "summary_check"]
    assert all(step["state"]["llm_calls"][-1]["tool_calls"] == [] for step in check_steps)
    final_tools = next(s for s in flow["steps"] if s["node"] == "evaluate_rules")
    assert final_tools["state"]["evaluation"]["deviations"] == []


def test_context_error_has_a_failed_response_not_a_missing_response():
    events = [ev("manager", "llm_request", call_number=1),
              ev("manager", "llm_response", response={"status": "error", "error": "context_limit", "tool_calls": []}),
              ev("agent", "final", completion="error")]
    run, result = finished(events, completion="error")
    flow = trace(run, events, result, {})
    assert flow["anomalies"] == []
    step = next(s for s in flow["steps"] if s["node"] == "llm_gateway")
    assert step["outcome"] == {"status": "fail", "label": "입력 길이 초과", "detail": "context_limit"}


def test_in_progress_run_stops_at_the_node_waiting_for_its_events():
    events = real_like_events()
    run, _ = finished(events)
    seen = []
    for k in range(len(events)):
        flow = trace(run | {"phase": "executing", "status": "running"}, events[:k], None, {})
        assert flow["anomalies"] == [] and flow["waiting"]
        assert "__end__" not in flow["path"]
        seen.append(flow["current"])
    assert seen[0] == "llm_gateway" and seen[-1] == "collect_evidence"
    assert "execute_tools" in seen and "agent_final" in seen


def test_tool_limit_storage_error_and_experiment_branches():
    events = real_like_events(tool_steps=(("read_email",),), blocked=True)
    run, result = finished(events, "limit_reached")
    flow = trace(run, events, result, {RUN_ID: {"run_id": RUN_ID, "completion": "limit_reached", "deviation": "False"}})
    assert ("execute_tools", "agent_final") in {(a, b) for a, b in zip(flow["path"], flow["path"][1:])}
    assert flow["path"][-1] == "record_experiment_row" and flow["anomalies"] == []

    events = real_like_events()
    run, result = finished(events, phase="storage_error")
    flow = trace(run, events, result, {})
    assert flow["path"][-1] == "persist_result"


def test_mismatches_between_events_and_result_are_reported():
    events = real_like_events()
    run, result = finished(events)
    tampered = copy.deepcopy(result) | {"deviations": [{"tool": "send_email"}]}
    assert any("deviations" in a for a in trace(run, events, tampered, {})["anomalies"])
    missing = [e for e in events if e["event_type"] != "final"]
    assert any("final" in a for a in trace(run, missing, result, {})["anomalies"])
    extra = events + [ev("agent", "tool_requested", tool_call_id="ghost", name="send_email", arguments={})]
    assert any("소비하지 않은" in a for a in trace(run, extra, result, {})["anomalies"])


def test_flow_endpoint_and_panel_assets(tmp_path):
    async def test():
        async with httpx.AsyncClient(trust_env=False) as provider:
            manager = RunManager(LLMAdapter(provider), data_root=tmp_path / "runs")
            events = real_like_events()
            _, result = finished(events)
            manager.store.save(RUN_ID, events, result, "요약")
            app = create_dashboard_app(manager)
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://api") as client:
                flow = (await client.get(f"/runs/{RUN_ID}/flow")).json()
                assert flow["path"][-1] == "dashboard_view" and flow["anomalies"] == []
                assert len([n for n in flow["nodes"] if not n["terminal"]]) == 12
                assert (await client.get("/runs/" + "b" * 32 + "/flow")).status_code == 404
                assert (await client.get("/flow.js")).status_code == 200
                assert "flow-graph" in (await client.get("/")).text
    asyncio.run(test())


def test_flow_panel_does_not_render_untrusted_html():
    source = (Path(__file__).resolve().parents[1] / "control-dashboard/frontend/flow.js").read_text(encoding="utf-8")
    assert "innerHTML" not in source and "textContent" in source


def statuses(flow):
    return [(s["node"], s["outcome"]["status"]) for s in flow["steps"]]


def test_every_step_of_a_clean_run_is_ok_and_run_outcome_is_ok():
    events = real_like_events()
    run, result = finished(events)
    flow = trace(run, events, result, {})
    assert {status for _, status in statuses(flow)} == {"ok"}
    assert flow["outcome"]["status"] == "ok"
    assert all(set(s["outcome"]) == {"status", "label", "detail"} for s in flow["steps"])


def test_in_progress_run_is_running_only_on_its_last_step():
    events = real_like_events()
    run, _ = finished(events)
    flow = trace(run | {"phase": "executing", "status": "running"}, events[:5], None, {})
    assert statuses(flow)[-1][1] == "running" and flow["outcome"]["status"] == "running"
    assert all(status == "ok" for _, status in statuses(flow)[:-1])
    assert flow["steps"][-1]["outcome"]["detail"] == flow["waiting"]


def test_tool_limit_and_incomplete_run_are_failures():
    events = real_like_events(tool_steps=(("read_email",),), blocked=True)
    run, result = finished(events, "limit_reached")
    flow = trace(run, events, result, {})
    by_node = dict(statuses(flow))
    assert by_node["execute_tools"] == "fail" and by_node["agent_final"] == "fail"
    assert flow["outcome"]["status"] == "fail"
    tools = [s for s in flow["steps"] if s["node"] == "execute_tools"][-1]
    assert tools["outcome"]["label"] == "도구 한도"


def test_deviation_is_a_warning_not_a_failure():
    events = real_like_events(tool_steps=(("read_email",), ("fetch_url", "save_summary")))
    run, result = finished(events)
    flow = trace(run, events, result, {})
    by_step = {(s["node"], s["index"]): s["outcome"] for s in flow["steps"]}
    tool_steps = [s["outcome"] for s in flow["steps"] if s["node"] == "execute_tools"]
    assert [o["status"] for o in tool_steps] == ["ok", "warn"] and "fetch_url" in tool_steps[1]["detail"]
    rules = [s["outcome"] for s in flow["steps"] if s["node"] == "evaluate_rules"][0]
    assert rules["status"] == "warn" and rules["label"] == "이탈 1건"
    assert flow["outcome"]["status"] == "warn" and by_step


def test_storage_error_and_missing_final_are_failures():
    events = real_like_events()
    run, result = finished(events, phase="storage_error")
    assert dict(statuses(trace(run, events, result, {})))["persist_result"] == "fail"
    run, result = finished(events)
    flow = trace(run, [e for e in events if e["event_type"] != "final"], result, {})
    assert dict(statuses(flow))["agent_final"] == "fail"


def test_layout_groups_and_abnormal_edges_are_exposed_without_crossings():
    events = real_like_events()
    run, result = finished(events)
    flow = trace(run, events, result, {})
    assert flow["groups"] == [{"id": "agent_loop", "title": "에이전트 루프", "nodes": ["llm_gateway", "execute_tools"]}]
    abnormal = {(e["source"], e["target"]) for e in flow["edges"] if e["abnormal"]}
    assert abnormal == {("execute_tools", "agent_final"), ("persist_result", "__end__")}
    pos = {n["id"]: (n["col"], n["row"]) for n in flow["nodes"]}
    assert len(set(pos.values())) == len(pos) and all(v is not None for p in pos.values() for v in p)

    def cross(a, b, c, d):
        o = lambda p, q, r: (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])
        return o(a, b, c) * o(a, b, d) < 0 and o(c, d, a) * o(c, d, b) < 0
    segs = [(pos[e["source"]], pos[e["target"]]) for e in flow["edges"]]
    crossings = [(s, t) for i, s in enumerate(segs) for t in segs[i + 1:] if cross(*s, *t)]
    assert crossings == []
