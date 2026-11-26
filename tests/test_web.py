"""The web UI is served by the API: unauthenticated static files with a strict CSP; its JS helpers are unit-tested under node when present."""
import shutil
import subprocess
from pathlib import Path

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("sqlalchemy")
pytest.importorskip("langgraph")
pytest.importorskip("httpx")

from fastapi.testclient import TestClient  # noqa: E402

from veritas.api import create_app  # noqa: E402
from veritas.db import Store  # noqa: E402
from veritas.llm import ScriptedLLM  # noqa: E402
from tests.helpers import dev_settings  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def client(tmp_path, pack):
    db = Store(f"sqlite:///{tmp_path / 'w.db'}")
    c = TestClient(create_app(llm=ScriptedLLM([]), store=db, docs_root=pack, settings=dev_settings(), inline=True))
    yield c
    db.close()


def test_index_and_assets_are_public_and_locked_down(client):
    r = client.get("/")
    assert r.status_code == 200 and "text/html" in r.headers["content-type"] and "/ui/app.js" in r.text
    csp = r.headers["content-security-policy"]
    assert "script-src 'self'" in csp and "unsafe-inline" not in csp and "frame-ancestors 'none'" in csp
    assert r.headers["x-content-type-options"] == "nosniff"
    js = client.get("/ui/app.js")
    assert js.status_code == 200 and "javascript" in js.headers["content-type"] and "sessionStorage" in js.text
    assert client.get("/ui/app.css").status_code == 200


def test_ui_does_not_serve_arbitrary_files(client):
    for name in ("../api.py", "..%2Fapi.py", "metrics.yaml", "nope.js"):
        assert client.get(f"/ui/{name}").status_code in (404, 422)


def test_page_has_no_inline_script_and_embeds_no_secret(client):
    html = client.get("/").text
    assert "<script>" not in html and "onclick" not in html.lower() and "sk_" not in html


def test_the_api_still_requires_a_key(client):
    assert client.get("/briefs").status_code == 401


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_js_helpers_escape_markup_and_render_citations():
    r = subprocess.run(["node", str(ROOT / "tests" / "js" / "app.test.js")], capture_output=True, text=True, timeout=30)
    assert r.returncode == 0 and "js ok" in r.stdout, r.stderr


def test_css_lets_the_hidden_attribute_win():
    # `main{display:grid}` would otherwise override [hidden] and show the key gate and the app together (seen in a browser)
    css = (ROOT / "src" / "veritas" / "web" / "app.css").read_text(encoding="utf-8")
    assert "[hidden]{display:none!important}" in css
