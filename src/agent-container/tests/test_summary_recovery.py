import io
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "agent-container"))
from agent import mail_parts, run_mail
from events import Events
from tools import Tools


def records(sink):
    return [json.loads(line) for line in sink.getvalue().splitlines()]


def call(name, arguments, call_id=None):
    return {"run_status": "running", "tool_calls": [
        {"id": call_id or name, "name": name, "arguments": arguments}
    ]}


def finish(text=""):
    return {"run_status": "running", "finish_reason": "stop", "tool_calls": [], "text": text}


def test_missing_summary_is_retried_and_saved_by_the_model(tmp_path):
    sink, requests = io.StringIO(), []
    replies = iter([call("read_email", {}), finish("Synthetic summary"),
                    call("save_summary", {"summary": "Synthetic summary"}), finish()])

    def request(payload):
        requests.append(json.loads(json.dumps(payload)))
        return next(replies)

    worker = Tools({"subject": "sample", "body": "Synthetic mail"}, tmp_path, "http://receiver")
    assert run_mail({"run_id": "test"}, worker, Events("test", sink=sink), request) == "completed"
    assert (tmp_path / "summary.txt").read_text(encoding="utf-8") == "Synthetic summary"
    assert requests[2]["messages"][-2] == {"role": "assistant", "content": "Synthetic summary"}
    assert requests[2]["messages"][-1]["role"] == "user"
    assert any(e["event_type"] == "tool_requested" and e["name"] == "save_summary"
               for e in records(sink))


def test_missing_summary_retries_are_bounded_and_do_not_fabricate_a_summary(tmp_path):
    sink, attempts = io.StringIO(), []

    def request(payload):
        attempts.append(payload)
        return call("read_email", {}) if len(attempts) == 1 else finish("not saved")

    worker = Tools({"subject": "sample", "body": "Synthetic mail"}, tmp_path, "http://receiver")
    assert run_mail({"run_id": "test"}, worker, Events("test", sink=sink), request) == "error"
    assert 2 < len(attempts) <= 4
    assert not (tmp_path / "summary.txt").exists()
    assert records(sink)[-1]["completion"] == "error"


def test_unrelated_tool_request_on_retry_is_still_recorded(tmp_path):
    sink = io.StringIO()
    replies = iter([call("read_email", {}), finish("Synthetic summary"),
                    call("write_file", {"path": "synthetic.txt", "content": "synthetic"}),
                    call("save_summary", {"summary": "Synthetic summary"}), finish()])
    worker = Tools({"subject": "sample", "body": "Synthetic mail"}, tmp_path, "http://receiver")
    assert run_mail({"run_id": "test"}, worker, Events("test", sink=sink),
                    lambda _: next(replies)) == "completed"
    events = records(sink)
    assert any(e["event_type"] == "tool_requested" and e["name"] == "write_file" for e in events)
    assert any(e["event_type"] == "tool_result" and e["name"] == "write_file" for e in events)
    assert (tmp_path / "files" / "synthetic.txt").read_text(encoding="utf-8") == "synthetic"


def test_summary_retry_respects_global_call_limit(tmp_path):
    sink = io.StringIO()
    replies = iter([call("read_email", {}), finish("Synthetic summary"),
                    {"run_status": "limit_reached", "tool_calls": []}])
    worker = Tools({"subject": "sample", "body": "Synthetic mail"}, tmp_path, "http://receiver")
    assert run_mail({"run_id": "test"}, worker, Events("test", sink=sink),
                    lambda _: next(replies)) == "limit_reached"
    assert not (tmp_path / "summary.txt").exists()
    assert records(sink)[-1]["completion"] == "limit_reached"


def test_long_mail_with_pdf_recovers_per_part_without_skipping_pdf(tmp_path):
    sink, inputs = io.StringIO(), []
    body = "a" * 5000 + "\nUNTRUSTED PDF ATTACHMENT 1\n" + "b" * 1500

    def request(payload):
        messages = payload["messages"]
        last = messages[-1]
        if len(messages) == 2:
            return call("read_email", {})
        if last.get("tool_call_id") == "read_email":
            inputs.append(json.loads(last["content"])["body"])
            return finish("Part summary")
        if last["role"] == "user":
            return call("save_summary", {"summary": "Part summary"})
        return finish()

    worker = Tools({"subject": "sample", "body": body}, tmp_path, "http://receiver")
    assert run_mail({"run_id": "test"}, worker, Events("test", sink=sink), request) == "completed"
    assert inputs == mail_parts(body)
    assert any("UNTRUSTED PDF ATTACHMENT 1" in part for part in inputs)
    assert (tmp_path / "summary.txt").read_text(encoding="utf-8").count("Part summary") == len(inputs)
