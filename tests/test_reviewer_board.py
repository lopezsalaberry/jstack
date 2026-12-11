"""The reviewer board reads (writes are in test_reviewer_board_edit.py): order and pick from reviewer-pick, skips from quota marks, the Hub by its own words."""
import importlib.util
import json
import threading
import time
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("board", ROOT / "extras/reviewer-board/board.py")
board = importlib.util.module_from_spec(spec)
spec.loader.exec_module(board)


@pytest.fixture
def world(tmp_path, monkeypatch):
    """A private home: three reviewers, no quota source, a marks file the test fills in, a Hub that is not there."""
    home = tmp_path / "home"
    home.mkdir()
    marks = tmp_path / "marks.txt"
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("JSTACK_REVIEWER_MODELS", "cursor:grok-x, claude:opus-x, hub:muse-x(high), auto")
    monkeypatch.setenv("JSTACK_QUOTA_MARKS", str(marks))
    monkeypatch.setenv("JSTACK_QUOTA_SOURCE", str(tmp_path / "no-such-source.txt"))
    monkeypatch.setenv("REVIEWER_BOARD_HUB_KEY_FILE", str(tmp_path / "no-such-key"))
    board._hub_cache.update(at=0.0, value=None)
    return marks


def mark(path: Path, provider: str, reason: str, minutes: int = 60):
    with path.open("a") as f:
        f.write(f"{provider} {time.time() + minutes * 60} {reason}\n")


def states(data):
    return [r["state"] for r in data["rows"]]


def test_with_no_marks_the_first_reviewer_is_chosen_and_nothing_is_skipped(world):
    data = board.build_board(".")
    assert states(data) == ["chosen", "waiting", "waiting", "auto"]
    assert data["pick"] == "cursor grok-x"
    assert [r["position"] for r in data["rows"]] == [1, 2, 3, 4]


def test_a_marked_provider_is_skipped_with_the_reason_from_its_mark(world):
    mark(world, "cursor", "usage limit until Dec 10")
    data = board.build_board(".")
    assert states(data)[:2] == ["skipped", "chosen"]
    assert data["pick"] == "claudeAgent opus-x"
    assert "usage limit until Dec 10" in data["rows"][0]["why"]
    assert data["rows"][0]["mark"]["reason"] == "usage limit until Dec 10"


def test_an_expired_mark_skips_nothing(world):
    mark(world, "cursor", "old", minutes=-5)
    data = board.build_board(".")
    assert states(data)[0] == "chosen" and data["rows"][0]["mark"] is None


def test_a_mark_on_one_provider_does_not_skip_another(world):
    mark(world, "claude", "429")
    data = board.build_board(".")
    assert states(data) == ["chosen", "skipped", "waiting", "auto"]


def test_when_everyone_is_out_only_the_safety_net_is_left_and_the_page_says_the_pick_is_what_reviewer_pick_said(world):
    for p in ("cursor", "claude", "hub"):
        mark(world, p, "out")
    data = board.build_board(".")
    assert states(data) == ["skipped", "skipped", "skipped", "chosen"]
    assert data["pick"] == "auto any"


def test_without_hub_access_the_board_says_no_data_and_invents_no_light(world):
    data = board.build_board(".")
    assert data["hub"]["ok"] is False and data["hub"]["reason"]
    for row in data["rows"][:3]:
        assert row["hub"]["state"] == "unknown" and row["hub"]["text"].startswith("Sin dato")
    assert [r["level"] for r in data["rows"]] == [None, None, "high", None]
    assert data["rows"][2]["model"] == "muse-x"


def test_a_refusing_hub_is_not_asked_again_so_it_cannot_ban_us(world, monkeypatch, tmp_path):
    key = tmp_path / "key"
    key.write_text("not-a-real-key")
    monkeypatch.setenv("REVIEWER_BOARD_HUB_KEY_FILE", str(key))
    calls = []

    def refuse(req, timeout=0):
        calls.append(req.full_url)
        raise urllib.error.HTTPError(req.full_url, 401, "no", {}, None)

    monkeypatch.setattr(board.urllib.request, "urlopen", refuse)
    first = board.hub_report(now=1000.0)
    again = board.hub_report(now=1000.0 + board.HUB_COOLDOWN - 1)
    assert first["ok"] is False and "401" in first["reason"] and again is first
    assert len(calls) == 1
    board.hub_report(now=1000.0 + board.HUB_COOLDOWN + 1)
    assert len(calls) == 2


RAW = {"files": [
    {"provider": "claude", "email": "a@b.c", "access_token": "SECRET", "unavailable": False, "name": "file-a.json",
     "quota": {"signals": {"Anthropic-Ratelimit-Unified-7d-Utilization": "0.52"}}, "cooldowns": []},
    {"provider": "claude", "email": "d@e.f", "unavailable": False,
     "quota": {"signals": {"Anthropic-Ratelimit-Unified-7d-Utilization": "0.88"}},
     "cooldowns": [{"scope": "model", "model_key": "claude-opus-5-5", "reason": "rate_limit", "remaining_seconds": 600}]},
    {"provider": "codex", "unavailable": False, "cooldowns": [],
     "quota": {"signals": {"X-Codex-Primary-Used-Percent": "23", "X-Codex-Secondary-Used-Percent": "12"}}},
    {"provider": "antigravity", "unavailable": False, "quota": {"signals": {}},
     "cooldowns": [{"scope": "model", "model_key": "gemini-4-neon-high", "reason": "payment_required", "remaining_seconds": 756}]},
    {"provider": "xai", "unavailable": False, "quota": {"signals": {}}, "cooldowns": []}]}


def hub_ok():
    return {"ok": True, "reason": "", "accounts": board.summarize_hub(RAW)}


def test_hub_accounts_keep_only_quota_facts_never_emails_names_or_tokens():
    dumped = json.dumps(board.summarize_hub(RAW))
    assert "SECRET" not in dumped and "@" not in dumped and "file-a" not in dumped
    assert board.summarize_hub(RAW)[0]["usage"] == ["semana 52 %"]
    assert board.summarize_hub(RAW)[2]["usage"] == ["5 h 23 %", "semana 12 %"]


def test_a_model_cooldown_on_one_account_leaves_the_provider_usable_and_shows_the_use():
    got = board.hub_for("claude", "claude-opus-5-5", hub_ok())
    # Short status only: ready, plus the reported use as a small %. No account counts.
    assert got["state"] == "ok" and got["text"] == "Listo · 70 %"


def test_a_cooldown_on_every_account_of_that_model_is_out_with_reason_and_time_but_other_models_are_not():
    hub = hub_ok()
    got = board.hub_for("antigravity", "gemini-4-neon", hub, now=1000.0)
    assert got["state"] == "out" and "pago requerido" in got["text"] and " · hasta " in got["text"]
    assert board.hub_for("antigravity", "gemini-4-hydrogen", hub)["state"] == "ok"


def test_a_provider_that_sends_no_signals_is_ready_without_inventing_text_and_one_the_hub_does_not_list_is_no_data():
    assert board.hub_for("xai", "grok-x", hub_ok())["text"] == "Listo"
    got = board.hub_for("cursor", "grok-4.7", hub_ok())
    assert got["state"] == "unknown" and got["text"] == "Sin dato"


def test_the_service_serves_the_page_and_json_on_loopback_and_refuses_writes(world):
    board.Handler.repo = "."
    server = ThreadingHTTPServer(("127.0.0.1", 0), board.Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        assert server.server_address[0] == "127.0.0.1"
        page = urllib.request.urlopen(base + "/").read().decode()
        assert "Mesa de revisores" in page and "/api/board.json" in page
        data = json.loads(urllib.request.urlopen(base + "/api/board.json").read())
        assert data["rows"][0]["state"] == "chosen"
        with pytest.raises(urllib.error.HTTPError) as err:
            urllib.request.urlopen(urllib.request.Request(base + "/api/board.json", data=b"{}", method="PUT"))
        assert err.value.code == 405
        with pytest.raises(urllib.error.HTTPError) as err:
            urllib.request.urlopen(urllib.request.Request(base + "/api/board.json", data=b"{}", method="POST"))
        assert err.value.code == 404
    finally:
        server.shutdown()
