"""Stage 2 of the reviewer board: the one write. It must validate, back up first, touch only its own line, refuse
foreign origins and ask for confirmation, and never print the Hub key."""
import http.client
import importlib.util
import json
import os
import re
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

from conftest import ROOT, sh

SETTINGS = ROOT / "skills/jstack/scripts/jstack-settings"
spec = importlib.util.spec_from_file_location("board_edit", ROOT / "extras/reviewer-board/board.py")
board = importlib.util.module_from_spec(spec)
spec.loader.exec_module(board)

FILE = """# Juan's preferences
# a comment that must survive
reviewer_models: cursor:grok-x, hub:muse-x(high), claude:opus-x, auto   # trailing note
routing: strongest model first
computer_use: ssh somewhere ~/.local/bin/cu
"""
NEW = "hub:muse-x(medium), cursor:grok-x, claude:opus-x, auto"


@pytest.fixture
def mine(tmp_path, monkeypatch):
    """A COPY of a settings file (never the real one) and a clean environment around it."""
    path = tmp_path / "settings"
    path.write_text(FILE)
    path.chmod(0o640)
    monkeypatch.delenv("JSTACK_REVIEWER_MODELS", raising=False)
    monkeypatch.setenv("JSTACK_USER_SETTINGS", str(path))
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("JSTACK_QUOTA_SOURCE", str(tmp_path / "none.txt"))
    monkeypatch.setenv("JSTACK_QUOTA_MARKS", str(tmp_path / "marks.txt"))
    monkeypatch.setenv("REVIEWER_BOARD_HUB_KEY_FILE", str(tmp_path / "no-key"))
    board._hub_cache.update(at=0.0, value=None)
    return path


def backups(path):
    return sorted(path.parent.glob(path.name + ".bak-*"))


def setter(value, *extra, check=False):
    return sh([str(SETTINGS), "reviewer_models", "--set", value, *extra], check=check)


# --- the writer: jstack-settings --set ---------------------------------------------------------------------------

def test_set_changes_only_the_reviewer_line_and_keeps_every_other_byte(mine):
    setter(NEW, check=True)
    old, new = FILE.splitlines(keepends=True), mine.read_text().splitlines(keepends=True)
    assert len(old) == len(new)
    assert [n for o, n in zip(old, new) if o != n] == [f"reviewer_models: {NEW}\n"]
    assert new[0:2] == old[0:2] and new[3:] == old[3:]
    assert oct(mine.stat().st_mode & 0o777) == "0o640"


def test_set_makes_a_dated_backup_with_the_old_content_before_writing(mine):
    out = json.loads(setter(NEW, check=True).stdout)
    found = backups(mine)
    assert len(found) == 1 and re.search(r"\.bak-\d{8}-\d{6}$", found[0].name)
    assert found[0].read_text() == FILE and out["backup"] == str(found[0])


def test_set_adds_the_line_when_the_file_has_none_and_creates_a_missing_file(mine, tmp_path):
    mine.write_text("routing: x")
    setter("auto", check=True)
    assert mine.read_text() == "routing: x\nreviewer_models: auto\n"
    fresh = tmp_path / "sub" / "settings"
    sh([str(SETTINGS), "reviewer_models", "--set", "cursor, auto"], env={"JSTACK_USER_SETTINGS": str(fresh)})
    assert fresh.read_text() == "reviewer_models: cursor, auto\n" and backups(fresh) == []


@pytest.mark.parametrize("bad", [
    "", "cursor, , auto", "grok-4.7", "cursor:grok x", "auto, cursor:grok-x", "hub:muse(max)", "hub:muse(xhigh)",
    "hub:muse()", "Cursor:grok", "cursor:grok, cursor:grok", "cursor:grok;rm -rf", "cursor:grok\nroutine: x"])
def test_set_refuses_an_invalid_list_and_leaves_the_file_and_backups_alone(mine, bad):
    got = setter(bad)
    assert got.returncode == 3 and got.stderr.startswith("jstack-settings:")
    assert mine.read_text() == FILE and backups(mine) == []


@pytest.mark.parametrize("ok", ["auto", "cursor", "cursor, claude:opus-x, auto", "hub:muse-ember-1.1-free(low), auto",
                                "hub:a/b:c(medium)"])
def test_set_accepts_provider_alone_provider_model_levels_and_auto_last(mine, ok):
    assert setter(ok).returncode == 0


def test_set_dry_run_validates_but_writes_and_backs_up_nothing(mine):
    out = json.loads(setter(NEW, "--dry-run", check=True).stdout)
    assert out["after"] == NEW and mine.read_text() == FILE and backups(mine) == []


def test_set_refuses_when_the_file_changed_since_the_page_looked(mine):
    got = setter(NEW, "--expect", "cursor:something-else, auto")
    assert got.returncode == 3 and mine.read_text() == FILE
    assert setter(NEW, "--expect", "cursor:grok-x, hub:muse-x(high), claude:opus-x, auto").returncode == 0


def test_set_only_writes_reviewer_models(mine):
    got = sh([str(SETTINGS), "routing", "--set", "x"], check=False)
    assert got.returncode == 2 and mine.read_text() == FILE


def test_source_says_which_layer_wins(mine, tmp_path):
    assert sh([str(SETTINGS), "reviewer_models", "--source", "--repo", str(tmp_path)]).stdout.strip() == "user"
    env = {"JSTACK_REVIEWER_MODELS": "auto"}
    assert sh([str(SETTINGS), "reviewer_models", "--source"], env=env).stdout.strip() == "env"


# --- the service ------------------------------------------------------------------------------------------------

@pytest.fixture
def served(mine, monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    board.Handler.repo = str(tmp_path)
    server = ThreadingHTTPServer(("127.0.0.1", 0), board.Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    port = server.server_address[1]

    def call(path, body, origin="same", ctype="application/json", host="same", method="POST"):
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=60)
        headers = {"Content-Type": ctype} if ctype else {}
        if origin:
            headers["Origin"] = f"http://127.0.0.1:{port}" if origin == "same" else origin
        if host != "same":
            headers["Host"] = host
        conn.request(method, path, body=json.dumps(body), headers=headers)
        resp = conn.getresponse()
        return resp.status, json.loads(resp.read() or b"{}")

    yield call
    server.shutdown()


GOOD = {"entries": NEW.split(", "), "expect": "cursor:grok-x, hub:muse-x(high), claude:opus-x, auto"}


def test_preview_says_before_after_and_what_changes_in_plain_words_and_writes_nothing(served, mine):
    status, got = served("/api/reviewers/preview", GOOD)
    assert status == 200 and got["saved"] is False and backups(mine) == [] and mine.read_text() == FILE
    assert got["before_words"][1] == "hub · muse-x · nivel Alta" and got["after_words"][0] == "hub · muse-x · nivel Media"
    assert "hub · muse-x: pasa del puesto 2 al 1." in got["changes"]
    assert "hub · muse-x: el nivel pasa de Alta a Media." in got["changes"]
    assert "cursor · grok-x: pasa del puesto 1 al 2." in got["changes"]


def test_save_without_the_explicit_confirmation_writes_nothing(served, mine):
    status, got = served("/api/reviewers/save", GOOD)
    assert status == 400 and "confirmación" in got["error"] and mine.read_text() == FILE and backups(mine) == []
    assert served("/api/reviewers/save", {**GOOD, "confirm": "yes"})[0] == 400
    assert mine.read_text() == FILE


def test_save_with_confirmation_writes_a_backup_and_only_the_reviewer_line(served, mine):
    status, got = served("/api/reviewers/save", {**GOOD, "confirm": True})
    assert status == 200 and got["saved"] is True and Path(got["backup"]).read_text() == FILE
    lines = mine.read_text().splitlines()
    assert lines[2] == f"reviewer_models: {NEW}" and lines[:2] == FILE.splitlines()[:2] and lines[3:] == FILE.splitlines()[3:]
    status, board_json = served("/api/board.json", {}, method="GET")
    assert [r["entry"] for r in board_json["rows"]] == NEW.split(", ") and board_json["editable"] is True


@pytest.mark.parametrize("kwargs", [
    {"origin": "http://evil.example"}, {"origin": "http://127.0.0.1:1"}, {"origin": None}, {"origin": "null"},
    {"ctype": "text/plain"}, {"ctype": None}, {"host": "evil.example"}])
def test_a_write_from_a_foreign_origin_host_or_type_is_refused_and_changes_nothing(served, mine, kwargs):
    for path in ("/api/reviewers/preview", "/api/reviewers/save"):
        status, _ = served(path, {**GOOD, "confirm": True}, **kwargs)
        assert status == 403
    assert mine.read_text() == FILE and backups(mine) == []


def test_an_invalid_list_is_a_422_in_plain_words_and_writes_nothing(served, mine):
    status, got = served("/api/reviewers/save", {"entries": ["auto", "cursor:grok-x"], "expect": GOOD["expect"], "confirm": True})
    assert status == 422 and "auto" in got["error"] and mine.read_text() == FILE and backups(mine) == []
    assert served("/api/reviewers/save", {"entries": "x", "confirm": True})[0] == 400


def test_a_stale_page_cannot_overwrite_a_file_that_changed_meanwhile(served, mine):
    mine.write_text(FILE.replace("cursor:grok-x", "cursor:other"))
    status, got = served("/api/reviewers/save", {**GOOD, "confirm": True})
    assert status == 422 and "cambió" in got["error"] and "other" in mine.read_text() and backups(mine) == []


def test_when_env_or_the_repo_overrides_the_list_the_page_cannot_edit_it(served, mine, monkeypatch):
    monkeypatch.setenv("JSTACK_REVIEWER_MODELS", "claude:opus-x, auto")
    status, got = served("/api/reviewers/save", {**GOOD, "confirm": True})
    assert status == 422 and "manda sobre tu archivo" in got["error"] and mine.read_text() == FILE
    assert served("/api/board.json", {}, method="GET")[1]["editable"] is False


def test_the_hub_key_is_read_from_its_file_and_never_shows_up_in_any_answer(served, mine, tmp_path, monkeypatch):
    key = tmp_path / "management.key"
    key.write_text("SECRET-KEY-123")
    monkeypatch.setenv("REVIEWER_BOARD_HUB_KEY_FILE", str(key))
    monkeypatch.setattr(board, "HUB_URL", "http://127.0.0.1:9")      # nothing listens: only the failure text comes back
    seen = [served("/api/board.json", {}, method="GET")[1], served("/api/reviewers/preview", GOOD)[1],
            served("/api/reviewers/save", {**GOOD, "confirm": True})[1]]
    assert "SECRET-KEY-123" not in json.dumps(seen) and "SECRET-KEY-123" not in mine.read_text()
    assert board.hub_key() == "SECRET-KEY-123"


def test_the_service_listens_only_on_loopback():
    source = (ROOT / "extras/reviewer-board/board.py").read_text()
    assert 'ThreadingHTTPServer(("127.0.0.1"' in source and "0.0.0.0" not in source


def test_the_page_offers_arrows_a_level_choice_and_an_explicit_confirmation():
    page = (ROOT / "extras/reviewer-board/index.html").read_text()
    for needed in ('"Subir "', '"Bajar "', "draggable", "Sí, guardar", "Seguir editando", "Antes", "Después", "Baja", "Media", "Alta"):
        assert needed in page
    assert "Máxima" not in page          # the Hub does not accept it, so the page does not offer it
