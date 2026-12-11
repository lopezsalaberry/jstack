"""Roles del Hub en solo lectura + prueba: la sección «Trabajo diario» lee la cadena de cada rol,
su salud en una palabra y la predicción; el botón Probar muestra esperado vs respondió sin disfraz,
y no hay ningún guardado de roles todavía."""
import importlib.util
import json
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("board_roles", ROOT / "extras/reviewer-board/board.py")
board = importlib.util.module_from_spec(spec)
spec.loader.exec_module(board)

MODELOS = """# Datos para generar los alias

```yaml
version: 1
alias_options: {fork: true, force_mapping: false}
provider_order:
  - {provider: claude, priority: 10}
  - {provider: antigravity, priority: 8}
  - {provider: codex, priority: 6}
  - {provider: xai, priority: 4}
  - {provider: openrouter, priority: 1, kind: openai-compatibility}
roles:
  rol-codigo:
    claude: claude-sonnet-5-5
    antigravity: gemini-4-neon-high
    codex: gpt-6.1-sol
    xai: grok-4.7
    openrouter: deepseek/deepseek-v4.1-flash-1017
  rol-ui:
    claude: claude-opus-5-5
    antigravity: gemini-4-neon-high
untouched_aliases: [design, code]
```
"""


@pytest.fixture
def modelos(tmp_path, monkeypatch):
    path = tmp_path / "modelos.md"
    path.write_text(MODELOS)
    monkeypatch.setattr(board, "MODELOS", path)
    return path


def hub(accounts):
    return {"ok": True, "reason": "", "accounts": accounts}


def account(provider, priority=None, unavailable=False, cooldowns=None):
    return {"provider": provider, "priority": priority, "unavailable": unavailable,
            "usage": [], "cooldowns": cooldowns or []}


def test_roles_show_the_global_strip_the_chain_health_and_the_prediction(modelos):
    data = board.role_board(hub([account("claude", 10), account("antigravity", 8)]))
    assert data["ok"] and "Claude 10/9" in data["strip"] and "OpenRouter 1" in data["strip"]
    codigo = data["roles"][0]
    assert codigo["role"] == "rol-codigo"
    assert [s["provider"] for s in codigo["chain"]] == ["claude", "antigravity", "codex", "xai", "openrouter"]
    assert codigo["chain"][0]["health"] == "OK" and codigo["chain"][0].get("predicted") is True
    assert codigo["predicted_model"] == "claude-sonnet-5-5"
    assert codigo["chain"][-1]["health"] == "Sin dato"  # openrouter no sale en auth-files


def test_a_paused_first_step_predicts_the_next_one_and_says_en_pausa(modelos):
    paused = account("claude", 10, cooldowns=[
        {"model": "claude-sonnet-5-5", "scope": "model", "reason": "rate_limit", "remaining": 600}])
    data = board.role_board(hub([paused, account("antigravity", 8)]))
    codigo = data["roles"][0]
    assert codigo["chain"][0]["health"] == "EN PAUSA"
    assert codigo["predicted_model"] == "gemini-4-neon-high" and codigo["predicted_provider"] == "antigravity"


def test_without_hub_data_nothing_is_predicted_and_no_light_is_invented(modelos):
    data = board.role_board({"ok": False, "reason": "sin hub", "accounts": []})
    codigo = data["roles"][0]
    assert codigo["predicted_model"] is None
    assert all(s["health"] == "Sin dato" for s in codigo["chain"])


def test_probe_words_distinguish_exact_rename_disguise_and_other(modelos):
    assert board.probe_words("rol-codigo", "claude-sonnet-5-5", "claude-sonnet-5-5")["verdict"] == "ok"
    assert board.probe_words("rol-codigo", "gemini-4-neon-high", "gemini-4-neon")["verdict"] == "rename"
    assert board.probe_words("rol-codigo", "grok-4.7", "grok-4.7-build")["verdict"] == "rename"
    disguised = board.probe_words("rol-codigo", "deepseek/deepseek-v4.1-flash-1017", "rol-codigo")
    assert disguised["verdict"] == "rename" and "dismfraza" not in disguised["text"] or "disfraza" in disguised["text"]
    assert board.probe_words("rol-codigo", "claude-sonnet-5-5", "gpt-6.1-sol")["verdict"] == "other"
    assert board.probe_words("rol-codigo", "claude-sonnet-5-5", "HTTP 503: x")["verdict"] == "error"


def test_the_probe_endpoint_answers_expected_vs_answered_and_refuses_foreign_origin(modelos, monkeypatch):
    board.Handler.repo = "."
    monkeypatch.setattr(board, "_hub_fetch", lambda: hub([account("claude", 10)]))
    board._hub_cache.update(at=0.0, value=None)

    def fake_probe(role, key):
        assert key  # la clave de acceso del Hub se lee en proceso, nunca llega a la página
        return True, "claude-sonnet-5-5"

    gen = board._load_generator()
    if gen is not None:
        monkeypatch.setattr(gen, "probe_role", fake_probe)
        monkeypatch.setattr(gen, "_read_live", lambda: ("{}", {"access": {"api-keys": ["la-clave"]}}))
    server = ThreadingHTTPServer(("127.0.0.1", 0), board.Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    port = server.server_address[1]
    base = f"http://127.0.0.1:{port}"
    try:
        def post(path, body, origin):
            req = urllib.request.Request(base + path, data=json.dumps(body).encode(), method="POST",
                                         headers={"Content-Type": "application/json", "Origin": origin})
            return urllib.request.urlopen(req, timeout=10)

        if gen is not None:
            got = json.loads(post("/api/roles/probe", {"role": "rol-codigo"}, base).read())
            assert got["answered"] == "claude-sonnet-5-5" and got["verdict"] == "ok"
            assert "la-clave" not in json.dumps(got)
        with pytest.raises(urllib.error.HTTPError) as err:
            post("/api/roles/probe", {"role": "rol-codigo"}, "http://otro.example")
        assert err.value.code == 403
        page = urllib.request.urlopen(base + "/").read().decode()
        assert "Trabajo diario" in page and "Probar" in page and "/api/roles/probe" in page
        assert "roles/save" not in page and "roles/preview" not in page
    finally:
        server.shutdown()
