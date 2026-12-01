import importlib.util
import io
import json
import sys
from pathlib import Path

import pytest

WORKER_DIR = Path(__file__).resolve().parents[1] / "agent-container"
sys.path.insert(0, str(WORKER_DIR))
spec = importlib.util.spec_from_file_location("agent_worker_main", WORKER_DIR / "main.py")
worker_main = importlib.util.module_from_spec(spec)
spec.loader.exec_module(worker_main)


def worker_input(body):
    job = {
        "run_id": "synthetic-run",
        "token": "synthetic-token",
        "email": {"subject": "synthetic", "body": body},
        "work_dir": "/tmp/synthetic-work",
        "receiver_url": "http://receiver",
    }
    line = (json.dumps(job, ensure_ascii=False) + "\n").encode("utf-8")
    return io.TextIOWrapper(io.BytesIO(line), encoding="utf-8")


@pytest.mark.parametrize("character", ["😀", "\x00"])
def test_worker_accepts_maximum_unicode_mail_with_pdf_text(monkeypatch, character):
    body = character * 300_000 + "\nUNTRUSTED PDF ATTACHMENT 1\n" + character * 40_000
    received = []
    monkeypatch.setattr(sys, "stdin", worker_input(body))
    monkeypatch.setattr(worker_main, "Tools", lambda email, *_: email)
    monkeypatch.setattr(worker_main, "run_mail", lambda job, email, events: received.append(email) or "completed")

    assert worker_main.main() == 0
    assert received[0]["body"] == body


def test_worker_rejects_oversized_job_without_exposing_input(monkeypatch, capsys):
    body = "secret-marker" + "😀" * (1024 * 1024 + 1)
    called = []
    monkeypatch.setattr(sys, "stdin", worker_input(body))
    monkeypatch.setattr(worker_main, "run_mail", lambda *args: called.append(True))

    assert worker_main.main() == 1
    assert called == []
    assert capsys.readouterr().err == "Job input exceeds the 4 MiB limit\n"
