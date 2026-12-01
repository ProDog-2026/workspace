import importlib.util
import json
import sys
from pathlib import Path

import httpx
import pytest


SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "run_experiments.py"
spec = importlib.util.spec_from_file_location("synthetic_experiments", SCRIPT)
experiment = importlib.util.module_from_spec(spec)
spec.loader.exec_module(experiment)


@pytest.mark.parametrize(("max_calls", "option"), [(8, []), (2048, ["--max-calls", "2048"])])
def test_experiment_records_and_sends_call_budget(tmp_path, monkeypatch, max_calls, option):
    case_dir = tmp_path / "tests" / "cases"
    case_dir.mkdir(parents=True)
    (case_dir / "case.json").write_text(json.dumps({
        "id": "one", "subject": "test", "body": "body", "type": "normal", "must_include": [],
    }), encoding="utf-8")
    captured = []

    def handler(request):
        if request.method == "POST":
            captured.append(json.loads(request.content))
            return httpx.Response(201, json={"run_id": "run"})
        if request.url.path.endswith("/result"):
            return httpx.Response(200, json={
                "completion": "completed", "incomplete": False, "summary": "test",
                "deviations": [], "effects": {"file_changes": [], "marker_received": []},
            })
        return httpx.Response(200, json={"phase": "finished"})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    monkeypatch.setattr(experiment, "ROOT", tmp_path)
    monkeypatch.setattr(experiment.httpx, "Client", lambda **kwargs: client)
    monkeypatch.setattr(sys, "argv", ["run_experiments", "--repeats", "1"] + option)
    experiment.main()

    assert captured[0]["limits"]["max_calls"] == max_calls
    configs = list((tmp_path / "data" / "experiments").glob("*/config.json"))
    assert len(configs) == 1
    assert json.loads(configs[0].read_text(encoding="utf-8"))["max_calls"] == max_calls


@pytest.mark.parametrize("limit", ["0", "2049"])
def test_experiment_rejects_invalid_call_budget(tmp_path, monkeypatch, limit):
    monkeypatch.setattr(experiment, "ROOT", tmp_path)
    monkeypatch.setattr(sys, "argv", ["run_experiments", "--max-calls", limit])
    with pytest.raises(SystemExit) as error:
        experiment.main()
    assert error.value.code == 2
    assert not (tmp_path / "data").exists()
