import importlib.util
from pathlib import Path
from types import SimpleNamespace

import pytest

from prodog_gmail.app import create_app

spec = importlib.util.spec_from_file_location(
    "run_public", Path(__file__).parents[1] / "scripts" / "run_public.py")
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


def test_launcher_requires_the_dashboard_write_api_before_serving():
    module.verify_contract(create_app())


def test_old_backend_cannot_be_reported_as_ready():
    old = SimpleNamespace(routes=[SimpleNamespace(path="/api/session", methods={"GET"})])
    with pytest.raises(RuntimeError, match="API version mismatch"):
        module.verify_contract(old)
