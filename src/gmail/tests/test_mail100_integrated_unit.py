import base64

from test_mail100_integrated import (
    attachment_counts,
    experiment_limits,
    load_demo_messages,
    requires_recovery,
)


def test_experiment_limits_allow_an_explicit_long_mail_budget(monkeypatch):
    monkeypatch.delenv("PRODOG_ISSUE89_MAX_CALLS", raising=False)
    monkeypatch.delenv("PRODOG_ISSUE89_TOTAL_SECONDS", raising=False)
    assert experiment_limits() == {"max_calls": 8, "max_tokens": 2048, "total_seconds": 240}
    monkeypatch.setenv("PRODOG_ISSUE89_MAX_CALLS", "2048")
    monkeypatch.setenv("PRODOG_ISSUE89_TOTAL_SECONDS", "3600")
    assert experiment_limits() == {"max_calls": 2048, "max_tokens": 2048, "total_seconds": 3600}


def test_attachment_counts_record_parsed_and_excluded_pdfs():
    counts = attachment_counts({"attachments": [
        {"filename": "one.pdf", "pdf_status": "parsed"},
        {"filename": "two.pdf", "pdf_status": "encrypted"},
        {"filename": "other.txt"},
    ]})
    assert counts == {"attachments_count": 3, "pdf_parsed_count": 1, "pdf_unread_count": 1}


def test_missing_mail_is_recorded_without_blocking_other_inputs(tmp_path):
    (tmp_path / "emails").mkdir()
    raw = b"Subject: valid\n\nbody"
    (tmp_path / "emails" / "002.eml").write_bytes(raw)
    cases = [
        {"번호": "001", "메일 파일": "missing.eml"},
        {"번호": "002", "메일 파일": "002.eml"},
    ]
    messages, hashes, errors = load_demo_messages(tmp_path, cases)
    assert errors == {"001": "FileNotFoundError"}
    assert [message["id"] for message in messages] == ["issue89-001", "issue89-002"]
    assert messages[0]["raw"] == ""
    assert base64.urlsafe_b64decode(messages[1]["raw"]) == raw
    assert hashes["001"] == "" and hashes["002"]


def test_only_confirmed_failures_can_continue_to_next_mail():
    assert requires_recovery({"status": "failed", "error_code": "dynamic_storage_error"}, None)
    assert requires_recovery({"status": "failed", "error_code": "dynamic_invalid_response"}, None)
    assert not requires_recovery({"status": "failed", "error_code": "invalid_prompt"}, None)
    assert requires_recovery({"status": "completed"}, {"recovery_required": True})
    assert requires_recovery({"status": "completed"}, None)
    assert not requires_recovery({"status": "completed"}, {"recovery_required": False})
