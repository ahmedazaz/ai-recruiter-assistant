"""Phase 14b: the Streamlit demo renders a ranking and an explained report from the API."""

from __future__ import annotations

import json
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import pytest

pytest.importorskip("streamlit")
from streamlit.testing.v1 import AppTest  # noqa: E402

APP = str(Path(__file__).resolve().parents[1] / "demo" / "app.py")
KEY = "k" * 32


def candidate(rank: int, ref: str, score: float, source: str = "benchmark") -> dict[str, Any]:
    return {"rank": rank, "document_id": rank, "source": source, "source_ref": ref, "score": score,
            "score_upper": score, "n_met": 1, "n_not_met": 0, "n_unknown": 1, "matched_at": "2026-12-01"}


API: dict[str, Any] = {
    "/jobs": {"J1": "ML Engineer"},
    "/stats": {"submissions": {"done": 3, "failed": 1}, "seconds_to_finish": {"median": 60.0},
               "unknown_share": 0.25},
    "/jobs/J1/ranking": {"job": "J1", "candidates": [
        candidate(1, "C010", 0.9), candidate(2, "C010~swap", 0.9), candidate(3, None, 0.5, source="manual")]},
    "/reports/1": {"document_id": 1, "job": "J1", "score": 0.9, "score_upper": 0.95, "rank": 1, "requirements": [
        {"kind": "required", "category": "skill", "requirement": "Python in production", "verdict": "met",
         "quote": "Wrote the Python ingestion pipeline", "verified": True, "reason": "clear", "section": "experience"},
        {"kind": "preferred", "category": "skill", "requirement": "Kubernetes", "verdict": "unknown",
         "quote": None, "verified": False, "reason": "not mentioned", "section": None}]},
    "/cvs/1/file": b"%PDF-1.4 test",
}


@pytest.fixture
def api(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[str]]:
    seen: list[str] = []

    class Stub(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            path = urlparse(self.path).path
            seen.append(self.path)
            body = API.get(path)
            ok = self.headers.get("X-API-Key") == KEY and body is not None
            data = body if isinstance(body, bytes) else json.dumps(body).encode()
            self.send_response(200 if ok else 401)
            self.end_headers()
            self.wfile.write(data if ok else b"{}")

        def log_message(self, *args: Any) -> None:
            pass

    server = HTTPServer(("127.0.0.1", 0), Stub)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setenv("DEMO_API_URL", f"http://127.0.0.1:{server.server_port}")
    monkeypatch.setenv("API_KEY", KEY)
    try:
        yield seen
    finally:
        server.shutdown()


def test_demo_shows_cards_and_the_evidence(api: list[str]) -> None:
    at = AppTest.from_file(APP, default_timeout=30).run()
    assert not at.exception and not at.error
    cards = [m.value for m in at.markdown if m.value.startswith("####")]
    assert cards == ["#### 🥇 Candidate C010", "#### 🥈 Candidate #3"]   # the fairness-test copy is hidden
    assert at.subheader[1].value == "Why Candidate C010? · :green[90% match]"
    assert "Wrote the Python ingestion pipeline" in at.success[0].value
    assert "Kubernetes *(nice to have)*" in at.warning[0].value and "Ask about it" in at.warning[0].value
    assert {m.label: m.value for m in at.metric} == {"✅ In the CV": "1 of 2", "💬 Ask in interview": "1",
                                                     "❌ Missing": "0"}
    assert "up to **95%**" in at.info[0].value
    assert any("include_benchmark=true" in p for p in api)


def test_see_why_switches_the_candidate(api: list[str]) -> None:
    API["/reports/3"] = {**API["/reports/1"], "document_id": 3, "score": 0.5, "score_upper": 0.5}
    at = AppTest.from_file(APP, default_timeout=30).run()
    at.button[1].click().run()
    assert at.subheader[1].value == "Why Candidate #3? · :orange[50% match]"


def test_demo_explains_a_refused_key(api: list[str], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("API_KEY", "wrong")
    at = AppTest.from_file(APP, default_timeout=30).run()
    assert at.error and "refused the key" in at.error[0].value
