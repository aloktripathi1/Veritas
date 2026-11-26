"""scripts/smoke.py against a real uvicorn server on localhost (SQLite, scripted model, no network beyond loopback)."""
import importlib.util
import socket
import threading
import time
from pathlib import Path

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("uvicorn")
pytest.importorskip("langgraph")

import uvicorn  # noqa: E402

from sakshya.api import create_app  # noqa: E402
from sakshya.db import Store  # noqa: E402
from sakshya.llm import ScriptedLLM  # noqa: E402
from tests.helpers import dev_settings  # noqa: E402
from tests.test_pipeline import EXTRACTION, GOOD  # noqa: E402
from tests.test_service import UsageLLM  # noqa: E402

spec = importlib.util.spec_from_file_location("smoke", Path(__file__).resolve().parents[1] / "scripts" / "smoke.py")
smoke = importlib.util.module_from_spec(spec)
spec.loader.exec_module(smoke)


@pytest.fixture
def server(tmp_path, pack):
    db = Store(f"sqlite:///{tmp_path / 'smoke.db'}")
    _, key = db.create_key("smoke", 600, 5.0, 10**7)
    state = {}

    def start(llm, **cfg):
        app = create_app(llm=llm, store=db, docs_root=pack, settings=dev_settings(**cfg))
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        srv = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
        t = threading.Thread(target=srv.run, daemon=True)
        t.start()
        while not srv.started:
            time.sleep(0.05)
        state.update(srv=srv, t=t)
        return f"http://127.0.0.1:{port}", key
    yield start
    if state:
        state["srv"].should_exit = True
        state["t"].join(5)
    db.close()


def run_smoke(monkeypatch, base, key, *args):
    monkeypatch.setenv("SMOKE_API_KEY", key)
    smoke.FAILED.clear()
    return smoke.main(["--base-url", base, "--cold-start-budget", "20", "--poll", "0.3", *args])


def test_smoke_passes_against_a_demo_server(server, monkeypatch, capsys):
    base, key = server(ScriptedLLM([]), demo_mode=True)
    assert run_smoke(monkeypatch, base, key) == 0
    out = capsys.readouterr().out
    assert "PASS  cached demo brief is served" in out and "PASS  request without an API key is refused" in out and "FAIL" not in out


def test_smoke_live_run_reports_tokens_and_cost(server, monkeypatch, capsys, pack):
    base, key = server(UsageLLM([EXTRACTION, GOOD]), est_run_usd=0.1)
    assert run_smoke(monkeypatch, base, key, "--live", "--docs-dir", ".") == 0
    out = capsys.readouterr().out
    assert "PASS  live run passed validation" in out and "PASS  token usage and cost were recorded" in out


def test_smoke_fails_when_the_key_is_wrong(server, monkeypatch, capsys):
    base, _ = server(ScriptedLLM([]), demo_mode=True)
    assert run_smoke(monkeypatch, base, "sk_wrong") == 1
    assert "FAIL  valid key is accepted" in capsys.readouterr().out


def test_smoke_waits_for_the_expected_build(server, monkeypatch, capsys):
    monkeypatch.setenv("SAKSHYA_GIT_SHA", "deadbeef")
    base, key = server(ScriptedLLM([]), demo_mode=True)
    assert run_smoke(monkeypatch, base, key, "--expect-sha", "deadbeef") == 0
    assert "PASS  new build is live" in capsys.readouterr().out
