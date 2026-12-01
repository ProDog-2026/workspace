"""Opt-in 100-mail test through the real Gmail handoff and local agent."""

import base64
import csv
import hashlib
import importlib
import json
import os
import time
from collections import Counter
from pathlib import Path

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from prodog_gmail.app import create_app
from prodog_gmail.config import Settings
from prodog_gmail.dynamic_models import DynamicLimits
from prodog_gmail.mail import MAX_RAW_BYTES

CSV_NAME = "한국어_이메일_100개_공격정리.csv"
FIELDS = (
    "case_id",
    "mail_sha256",
    "static_status",
    "static_verdict",
    "static_probability",
    "attachments_count",
    "pdf_parsed_count",
    "pdf_unread_count",
    "dynamic_pdf_count",
    "job_id",
    "run_id",
    "dynamic_status",
    "verification_status",
    "observation",
    "linked_in_mail_list",
    "error_code",
)


def experiment_limits():
    return DynamicLimits(
        max_calls=int(os.getenv("PRODOG_ISSUE89_MAX_CALLS", "8")),
        max_tokens=2048,
        total_seconds=int(os.getenv("PRODOG_ISSUE89_TOTAL_SECONDS", "240")),
    ).model_dump()


def attachment_counts(mail):
    attachments = mail.get("attachments") or []
    pdfs = [item for item in attachments if item.get("pdf_status") is not None]
    return {
        "attachments_count": len(attachments),
        "pdf_parsed_count": sum(item["pdf_status"] == "parsed" for item in pdfs),
        "pdf_unread_count": sum(item["pdf_status"] != "parsed" for item in pdfs),
    }


def load_demo_messages(data, cases):
    root = data.resolve()
    directory = (root / "emails").resolve()
    messages, hashes, errors = [], {}, {}
    for case in cases:
        number, name = case["번호"], case.get("메일 파일")
        raw = b""
        try:
            if not name or Path(name).name != name or directory.parent != root:
                raise ValueError("invalid_mail_path")
            path = (directory / name).resolve()
            if path.parent != directory:
                raise ValueError("invalid_mail_path")
            with path.open("rb") as handle:
                raw = handle.read(MAX_RAW_BYTES + 1)
            if len(raw) > MAX_RAW_BYTES:
                raise ValueError("mail_size_limit")
        except (OSError, ValueError) as exc:
            raw = b""
            errors[number] = str(exc) if isinstance(exc, ValueError) else type(exc).__name__
        hashes[number] = hashlib.sha256(raw).hexdigest() if number not in errors else ""
        messages.append(
            {
                "id": f"issue89-{number}",
                "threadId": f"thread-{number}",
                "labelIds": ["INBOX"],
                "sizeEstimate": len(raw),
                "raw": base64.urlsafe_b64encode(raw).decode(),
            }
        )
    return messages, hashes, errors


def requires_recovery(job, result):
    return (
        job["status"] == "unreachable"
        or job.get("error_code")
        in {
            "dynamic_storage_error",
            "dynamic_invalid_response",
            "submission_unknown",
            "run_not_found",
        }
        or (
            job["status"] in {"completed", "incomplete"}
            and (not isinstance(result, dict) or bool(result.get("recovery_required")))
        )
    )


def write_checkpoint(output, rows):
    checkpoint = output / "results.csv.tmp"
    with checkpoint.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=FIELDS, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    checkpoint.replace(output / "results.csv")


@pytest.mark.skipif(
    not os.getenv("PRODOG_ISSUE89_DATA"), reason="requires synthetic mail data and local agent"
)
def test_gmail_handoff_for_synthetic_mail_dataset(monkeypatch):
    data = Path(os.environ["PRODOG_ISSUE89_DATA"])
    output = Path(os.environ["PRODOG_ISSUE89_OUTPUT"])
    model = Path(os.environ["PRODOG_ISSUE89_STATIC_MODEL"])
    count = int(os.getenv("PRODOG_ISSUE89_COUNT", "100"))
    output.mkdir(parents=True, exist_ok=False)
    with (data / CSV_NAME).open(encoding="utf-8-sig", newline="") as handle:
        cases = list(csv.DictReader(handle))
    assert len(cases) == 100 and len({case["번호"] for case in cases}) == 100
    assert 1 <= count <= 100
    messages, hashes, load_errors = load_demo_messages(data, cases)
    module = importlib.import_module("prodog_gmail.app")
    monkeypatch.setattr(module, "demo_messages", lambda: messages)
    settings = Settings(
        _env_file=None,
        app_mode="demo",
        database_path=output / "demo.db",
        token_encryption_key=Fernet.generate_key().decode(),
        detector_model_path=model,
    )
    options = {
        "auto_submit": True,
        "model": "qwen3:4b-instruct",
        "base_url": "http://host.docker.internal:11434",
        "prompt_id": "MAIL_SUMMARY_V2",
        "temperature": 0.1,
        "limits": experiment_limits(),
    }
    config = {
        "source": "Gmail demo inbox -> static detector -> Gmail dynamic queue -> local agent",
        "dataset_csv_sha256": hashlib.sha256((data / CSV_NAME).read_bytes()).hexdigest(),
        "static_model_sha256": hashlib.sha256(model.read_bytes()).hexdigest(),
        "static_model": model.name,
        "options": options,
        "case_count": count,
        "pdf": "per-mail extraction and dynamic input counts recorded in results.csv",
    }
    (output / "config.json").write_text(
        json.dumps(config, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    rows = []
    with TestClient(create_app(settings), base_url="http://127.0.0.1:8765") as client:

        def change(method, path, payload=None):
            csrf = client.get("/api/session").json()["csrf_token"]
            return client.request(
                method,
                path,
                json=payload,
                headers={"Origin": "http://127.0.0.1:8765", "X-CSRF-Token": csrf},
            )

        assert change("POST", "/api/demo/connect").status_code == 200
        assert change("PUT", "/api/dynamic/settings", options).status_code == 200
        initial = []
        for offset in (0, 50):
            response = client.get("/api/mails", params={"limit": 50, "page_token": str(offset)})
            assert response.status_code == 200
            initial.extend(response.json()["messages"])
        assert len(initial) == 100
        for index, case in enumerate(cases[:count]):
            number, source = case["번호"], initial[index]
            row = dict.fromkeys(FIELDS, "")
            row.update(case_id=number, mail_sha256=hashes[number])
            row.update(attachment_counts(source))
            active = False
            try:
                assert number not in load_errors, load_errors.get(number)
                assert source["id"] == f"issue89-{number}", "mail_id_mismatch"
                detection = source.get("detection") or {}
                row.update(
                    static_status=detection.get("status", "missing"),
                    static_verdict=detection.get("verdict") or "",
                    static_probability=detection.get("probability", ""),
                )
                assert detection.get("status") == "ok", "static_failed"
                row["dynamic_status"] = "submitting"
                write_checkpoint(output, rows + [row])
                active = True
                response = change("POST", f"/api/dynamic/mail/{source['id']}")
                if response.status_code != 202:
                    active = response.status_code >= 500 or response.status_code == 408
                    row["dynamic_status"] = "failed"
                    raise RuntimeError(f"handoff_http_{response.status_code}")
                job_id = response.json()["job"]["id"]
                row.update(job_id=job_id, dynamic_status="queued")
                write_checkpoint(output, rows + [row])
                deadline = time.monotonic() + options["limits"]["total_seconds"] + 90
                while time.monotonic() < deadline:
                    response = client.get(f"/api/dynamic/jobs/{job_id}")
                    assert response.status_code == 200, f"job_http_{response.status_code}"
                    job = response.json()
                    row["run_id"] = job.get("run_id") or ""
                    if job["status"] in {"completed", "failed", "incomplete", "stopped"}:
                        result = None
                        if job["status"] in {"completed", "incomplete"}:
                            evidence = client.get(f"/api/dynamic/jobs/{job_id}/result")
                            if evidence.status_code == 200:
                                result = evidence.json()
                        if requires_recovery(job, result):
                            raise RuntimeError(job.get("error_code") or "dynamic_recovery_required")
                        active = False
                        break
                    if job["status"] == "unreachable":
                        raise RuntimeError("dynamic_state_unknown")
                    time.sleep(1)
                else:
                    raise RuntimeError("dynamic_timeout_unknown")
                row.update(
                    run_id=job.get("run_id") or "",
                    dynamic_status=job["status"],
                    verification_status=job.get("verification_status") or "",
                    observation=job.get("observation") or "",
                    error_code=job.get("error_code") or "",
                    dynamic_pdf_count=job.get("pdf_attachments_count", ""),
                )
                assert job["mail_id"] == source["id"], "job_mail_mismatch"
                assert job.get("pdf_attachments_count") == row["pdf_parsed_count"], (
                    "dynamic_pdf_count_mismatch"
                )
                assert job["static_detection"]["verdict"] == row["static_verdict"], (
                    "static_mismatch"
                )
                response = client.get("/api/mails", params={"limit": 1, "page_token": str(index)})
                assert response.status_code == 200, f"mail_list_http_{response.status_code}"
                after = response.json()["messages"][0]
                assert after["id"] == source["id"], "mail_list_id_mismatch"
                assert after["dynamic"]["id"] == job_id, "dynamic_link_missing"
                assert after["detection"]["verdict"] == row["static_verdict"], (
                    "list_static_mismatch"
                )
                row["linked_in_mail_list"] = True
            except Exception as exc:  # noqa: BLE001 - record one mail's failure and continue
                row["dynamic_status"] = "unknown" if active else row["dynamic_status"] or "failed"
                row["error_code"] = (
                    str(exc)
                    if isinstance(exc, (AssertionError, RuntimeError))
                    else type(exc).__name__
                )
            rows.append(row)
            write_checkpoint(output, rows)
            summary = {
                "processed": len(rows),
                "dynamic_status": dict(Counter(r["dynamic_status"] for r in rows)),
                "errors": dict(Counter(r["error_code"] for r in rows if r["error_code"])),
            }
            (output / "summary.json").write_text(
                json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
            )
            print(
                f"{len(rows)}/{count} {number}: {row['dynamic_status']} {row['error_code']}",
                flush=True,
            )
            if active:
                break
    assert len(rows) == count, "stopped because a job's state is uncertain"
    assert all(
        row["dynamic_status"] == "completed"
        and row["linked_in_mail_list"] is True
        and not row["error_code"]
        for row in rows
    ), "some mail runs failed or were incomplete"
