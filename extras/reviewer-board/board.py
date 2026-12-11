#!/usr/bin/env python3
"""reviewer-board: one line per reviewer — who reviews today, each one's short quota status — and lets the
operator reorder them and set the level of the Hub ones.

  board.py [--port 8765] [--repo PATH]      serves http://127.0.0.1:<port>/ (page) and /api/board.json

Order and pick come from `reviewer-pick`, quota from `quota-probe` and its marks file, and the Hub is only asked what
it reports. The one write is the `reviewer_models:` line of the operator's settings file, and `jstack-settings --set`
does it (validation, dated backup, one line only). Standard library only; it binds to 127.0.0.1, answers a write
only when it comes from this page's own origin, and asks for an explicit confirmation before saving.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
WAVE = HERE.parents[1] / "skills" / "wave" / "scripts"
SETTINGS = HERE.parents[1] / "skills" / "jstack" / "scripts" / "jstack-settings"
DEFAULT_PORT = 8765
HUB_URL = os.environ.get("REVIEWER_BOARD_HUB", "http://127.0.0.1:8317")
HUB_COOLDOWN = 600      # seconds without asking the Hub again after it refused us: it bans after a few failures

_hub_cache: dict = {"at": 0.0, "value": None}


def marks_path() -> Path:
    return Path(os.environ.get("JSTACK_QUOTA_MARKS") or Path.home() / ".config" / "jstack" / "quota-marks.txt")


def read_marks(now: float | None = None) -> dict[str, dict]:
    """Marks still in force, by provider: {'expires': epoch, 'reason': text}. Expired lines are ignored."""
    now = time.time() if now is None else now
    out: dict[str, dict] = {}
    try:
        lines = marks_path().read_text().splitlines()
    except OSError:
        return out
    for line in lines:
        parts = line.strip().split(None, 2)
        if len(parts) < 2 or parts[0].startswith("#"):
            continue
        try:
            expires = float(parts[1])
        except ValueError:
            continue
        if expires > now:
            out[parts[0]] = {"expires": expires, "reason": parts[2] if len(parts) > 2 else ""}
    return out


def run(cmd: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, *cmd], capture_output=True, text=True, timeout=60)


def reviewer_entries(repo: str) -> list[str]:
    out = run([str(SETTINGS), "--repo", repo, "reviewer_models"])
    if out.returncode != 0:
        raise RuntimeError(out.stderr.strip() or "no se pudo leer reviewer_models")
    return [e.strip() for e in out.stdout.strip().split(",") if e.strip()]


def reviewer_source(repo: str) -> tuple[str, str]:
    """(which layer wins, the value as the operator's own file has it). Only the `user` layer can be edited here."""
    where = run([str(SETTINGS), "--repo", repo, "reviewer_models", "--source"]).stdout.strip() or "default"
    raw = ""
    if where == "user":
        raw = run([str(SETTINGS), "--repo", repo, "reviewer_models"]).stdout.strip()
    return where, raw


LEVELS = {"low": "Baja", "medium": "Media", "high": "Alta"}

# Readable names and the only cost fact the page shows. The Hub publishes no model catalog to read this from, so it
# is spelled out here; an id missing from the table shows as it comes, with no invented label or cost.
NAMES = {"muse-ember-1.1-free": ("Muse Ember 1.1", True), "grok-4.7": ("Grok 4.7", False),
         "claude-opus-5-5": ("Opus 5.5", False), "claude-opus-5": ("Opus 5", False),
         "claude-sonnet-5": ("Sonnet 5", False), "claude-haiku-5": ("Haiku 5", False)}


def display_name(provider: str, model: str) -> tuple[str, bool]:
    """(readable name, free?) for one entry. `auto` and unknown ids stay readable, never decorated."""
    if provider == "auto":
        return "Automático", False
    name, free = NAMES.get(model, (model or "cualquiera", False))
    return name, free


def words(entry: str) -> str:
    provider, _, model = entry.partition(":")
    model, level = split_level(model)
    if entry == "auto":
        return "auto (el que pueda arrancar)"
    return f"{provider} · {model or 'cualquier modelo'} · " + (f"nivel {LEVELS.get(level, level)}" if level else "sin nivel")


def describe_change(before: list[str], after: list[str]) -> list[str]:
    """What moved, in plain words: one sentence per reviewer whose place or level changed."""
    out = []
    for entry in after:
        base = entry.partition("(")[0]
        old = next((b for b in before if b.partition("(")[0] == base), None)
        if old is None:
            out.append(f"Entra {words(entry)} en el puesto {after.index(entry) + 1}.")
            continue
        was, now = before.index(old) + 1, after.index(entry) + 1
        name = base.replace(":", " · ") if ":" in base else base
        if was != now:
            out.append(f"{name}: pasa del puesto {was} al {now}.")
        if old != entry:
            level = lambda e: LEVELS.get(split_level(e.partition(":")[2])[1] or "", "sin nivel")
            out.append(f"{name}: el nivel pasa de {level(old)} a {level(entry)}.")
    out += [f"Sale {words(b)}." for b in before if b.partition("(")[0] not in [a.partition("(")[0] for a in after]]
    return out or ["No cambia nada."]


def write_reviewers(repo: str, entries: list[str], expect: str, dry_run: bool) -> dict:
    """Ask `jstack-settings --set` to validate and, unless dry_run, to save. Returns the same facts either way."""
    where, _ = reviewer_source(repo)
    if where not in ("user", "default"):
        raise ValueError("Esta lista la fija " + ("una variable de entorno" if where == "env" else "el AGENTS.md del repo")
                         + ", y manda sobre tu archivo. Guardar acá no cambiaría nada.")
    cmd = [str(SETTINGS), "reviewer_models", "--set", ", ".join(entries), "--expect", expect]
    out = run(cmd + (["--dry-run"] if dry_run else []))
    if out.returncode != 0:
        raise ValueError(out.stderr.strip().removeprefix("jstack-settings: ") or "No se pudo guardar.")
    done = json.loads(out.stdout)
    before = [e.strip() for e in (done["before"] or "").split(",") if e.strip()] or reviewer_entries(repo)
    return {"saved": not dry_run, "backup": done["backup"], "before": before, "after": entries,
            "before_words": [words(e) for e in before], "after_words": [words(e) for e in entries],
            "changes": describe_change(before, entries)}


def pick_today(repo: str) -> tuple[list[str], list[str], str]:
    """(picks, skipped entries, error). Picks are the lines reviewer-pick prints; the first is today's."""
    out = run([str(WAVE / "reviewer-pick"), "--repo", repo])
    skipped = []
    for line in out.stderr.splitlines():
        if line.startswith("reviewer-pick: skipped "):
            skipped.append(line[len("reviewer-pick: skipped "):].split(" (")[0].strip())
    picks = [l.strip() for l in out.stdout.splitlines() if l.strip()]
    error = "" if out.returncode in (0, 1) else (out.stderr.strip() or "reviewer-pick falló")
    return picks, skipped, error


def hub_key() -> str | None:
    path = Path(os.environ.get("REVIEWER_BOARD_HUB_KEY_FILE") or Path.home() / ".cli-proxy-api" / "management.key")
    try:
        return path.read_text().strip() or None
    except OSError:
        return None


def hub_report(now: float | None = None) -> dict:
    """What the Hub says about its accounts. Never raises; `ok` False carries a plain reason. Cached because a few
    refusals make the Hub ban the caller's address."""
    now = time.time() if now is None else now
    cached = _hub_cache["value"]
    if cached is not None and now - _hub_cache["at"] < (60 if cached["ok"] else HUB_COOLDOWN):
        return cached
    value = _hub_fetch()
    _hub_cache.update(at=now, value=value)
    return value


def _hub_fetch() -> dict:
    key = hub_key()
    if not key:
        return {"ok": False, "reason": "No hay clave de gestión del Hub en este equipo.", "accounts": []}
    req = urllib.request.Request(HUB_URL + "/v0/management/auth-files", headers={"Authorization": "Bearer " + key})
    try:
        with urllib.request.urlopen(req, timeout=8) as resp:
            data = json.loads(resp.read().decode())
    except urllib.error.HTTPError as err:
        return {"ok": False, "reason": f"El Hub rechazó la consulta (código {err.code}).", "accounts": []}
    except (OSError, ValueError):
        return {"ok": False, "reason": "No pude hablar con el Hub.", "accounts": []}
    return {"ok": True, "reason": "", "accounts": summarize_hub(data)}


REASONS = {"payment_required": "pago requerido", "rate_limit": "límite de uso", "quota_exceeded": "cuota agotada"}

# How long a pause lasts, in the page's short words: until a wall-clock time while it is today, else a relative span.
def until_text(expires: float, now: float) -> str:
    left = int(expires - now)
    if left <= 0:
        return ""
    end = time.localtime(expires)
    if time.strftime("%Y-%m-%d", time.localtime(now)) == time.strftime("%Y-%m-%d", end):
        return time.strftime("%H:%M", end)
    return minutes(left)


def usage_pct(usage: list[str]) -> str:
    """Just the average percentage, small, next to the status — never 'semana 53 %' spelled out as a sentence."""
    percents = [int(u.rsplit(" ", 2)[-2]) for u in usage if u.rsplit(" ", 2)[-2].isdigit()]
    return f"{round(sum(percents) / len(percents))} %" if percents else ""


def summarize_hub(data) -> list[dict]:
    """One row per Hub account with only quota and cooldown facts, never emails, names or tokens.
    The Hub reports: `unavailable`/`disabled` per account, `cooldowns` per model (reason and seconds left) and, for
    some providers, `quota.signals` (Claude: weekly use; Codex: 5 h and weekly use). Others send no signals."""
    files = data.get("files", []) if isinstance(data, dict) else []
    rows = []
    for item in files:
        if not isinstance(item, dict):
            continue
        signals = (item.get("quota") or {}).get("signals") or {}
        usage = []
        week = signals.get("Anthropic-Ratelimit-Unified-7d-Utilization")
        if week is not None:
            usage.append(f"semana {round(float(week) * 100)} %")
        for window, label in (("Primary", "5 h"), ("Secondary", "semana")):
            used = signals.get(f"X-Codex-{window}-Used-Percent")
            if used is not None:
                usage.append(f"{label} {round(float(used))} %")
        cooldowns = [{"model": str(c.get("model_key") or ""), "scope": str(c.get("scope") or ""),
                      "reason": str(c.get("reason") or ""), "remaining": int(c.get("remaining_seconds") or 0)}
                     for c in item.get("cooldowns") or [] if isinstance(c, dict) and int(c.get("remaining_seconds") or 0) > 0]
        prio = item.get("priority")
        rows.append({"provider": str(item.get("provider") or item.get("type") or "?"),
                     "priority": prio if isinstance(prio, int) else None,
                     "unavailable": bool(item.get("unavailable") or item.get("disabled")),
                     "usage": usage, "cooldowns": cooldowns})
    return rows


def same_model(key: str, model: str) -> bool:
    return bool(key and model) and (key == model or key.startswith(model) or model.startswith(key))


def minutes(seconds: int) -> str:
    return f"{seconds // 3600} h {seconds % 3600 // 60} min" if seconds >= 3600 else f"{max(1, seconds // 60)} min"


def hub_for(provider: str, model: str, hub: dict, now: float | None = None) -> dict:
    """The Hub's short status for one entry: no account counts, no sentences. `Sin dato` when the Hub has no word
    for this provider (it lists none for `hub` or `cursor`); paused in every account is `Sin cupo` with why and until."""
    now = time.time() if now is None else now
    if not hub["ok"]:
        return {"state": "unknown", "text": "Sin dato"}
    mine = [a for a in hub["accounts"] if a["provider"] == provider]
    if not mine:
        return {"state": "unknown", "text": "Sin dato"}
    stopped = [a for a in mine if a["unavailable"]
               or any(c["scope"] == "model" and same_model(c["model"], model) for c in a["cooldowns"])]
    if len(stopped) == len(mine):
        waits = [c for a in mine for c in a["cooldowns"] if same_model(c["model"], model)]
        why = REASONS.get(waits[0]["reason"], waits[0]["reason"]) if waits else "cuenta no disponible"
        left = f" · hasta {until_text(now + min(c['remaining'] for c in waits), now)}" if waits else ""
        return {"state": "out", "text": f"Sin cupo · {why}{left}"}
    usage = usage_pct([u for a in mine for u in a["usage"]])
    return {"state": "ok", "text": "Listo" + (f" · {usage}" if usage else "")}


def split_level(model: str) -> tuple[str, str | None]:
    """`muse-x(high)` -> (`muse-x`, `high`): the Hub's own way to carry the level inside the model name."""
    found = re.fullmatch(r"(.+?)\((\w+)\)", model)
    return (found.group(1), found.group(2)) if found else (model, None)


def short_reason(mark: dict | None) -> str:
    """The quota mark's reason, cut to decision size: what it is and until when, nothing more."""
    if not mark or not mark.get("reason"):
        return "sin cupo"
    return mark["reason"]


def row_status(row: dict, now: float) -> str:
    """One short status phrase for the right of the row: quota probe first, then the Hub, then no data."""
    if row["entry"] == "auto":
        return "red de seguridad"
    if row["state"] == "skipped":
        until = until_text(row["mark"]["expires"], now) if row.get("mark") else ""
        return f"Sin cupo{f' · hasta {until}' if until else ''}"
    hub = row.get("hub") or {}
    if hub.get("state") == "out":
        return hub["text"]
    if hub.get("state") == "ok":
        return hub["text"]
    return "Sin dato"


def build_board(repo: str = ".", now: float | None = None) -> dict:
    now = time.time() if now is None else now
    entries = reviewer_entries(repo)
    where, raw = reviewer_source(repo)
    picks, skipped, error = pick_today(repo)
    marks = read_marks(now)
    hub = hub_report(now)
    rows, chosen = [], None
    for position, entry in enumerate(entries, 1):
        provider, _, model = entry.partition(":")
        model, level = split_level(model)
        name, free = display_name(provider, model)
        row = {"position": position, "entry": entry, "provider": provider, "model": model or "cualquiera",
               "name": name, "free": free, "level": level, "mark": marks.get(provider), "hub": None}
        if entry == "auto":
            row.update(state="auto", why="red de seguridad", status="red de seguridad")
        elif entry in skipped:
            row.update(state="skipped", why=(marks.get(provider) or {}).get("reason", ""), status="")
            row["hub"] = hub_for(provider, model, hub, now)
            row["status"] = row_status(row, now)
        else:
            row.update(state="waiting", why="", status="")
            row["hub"] = hub_for(provider, model, hub, now)
            row["status"] = row_status(row, now)
        rows.append(row)
    for row in rows:
        if row["state"] in ("waiting", "auto") and chosen is None and picks:
            row["state"] = "chosen"
            chosen = row["entry"]
    for row in rows:
        row["status"] = row_status(row, now)
    pick_row = next((r for r in rows if r["entry"] == chosen), None) if chosen else None
    settings_path = str(Path(os.environ.get("JSTACK_USER_SETTINGS") or Path.home() / ".config" / "jstack" / "settings"))
    return {"generated_at": now, "pick": picks[0] if picks else None, "picks": picks, "error": error,
            "today": pick_row["name"] if pick_row else None, "rows": rows, "roles": role_board(hub, now),
            "source": where, "editable": where in ("user", "default"), "expect": raw,
            "settings_path": settings_path,
            "hub": {"ok": hub["ok"], "reason": hub["reason"], "accounts": len(hub["accounts"])}}


# ---------------------------------------------------------------------------
# Roles del Hub («Trabajo diario», solo lectura + prueba). La fuente es el bloque
# YAML de modelos.md y la biblioteca es el generador de la etapa 1
# (scripts/hub-alias/hub_alias.py en la rama claude/hub-alias-generator de base);
# acá se importa sin copiar su lógica de generación ni de escritura.
# ---------------------------------------------------------------------------

GENERATOR = Path.home() / "base/.worktrees/hub-alias-generator/scripts/hub-alias/hub_alias.py"
MODELOS = Path(os.environ.get("REVIEWER_BOARD_MODELOS") or Path.home() / "base/references/modelos.md")
ROLE_ORDER_LABELS = {"claude": "Claude 10/9", "antigravity": "Antigravity 8", "codex": "Codex 6",
                     "xai": "xAI 4", "openrouter": "OpenRouter 1"}


def _load_generator():
    try:
        spec = importlib.util.spec_from_file_location("hub_alias_gen", GENERATOR)
        if not spec or not spec.loader:
            return None
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod
    except Exception:
        return None


def role_board(hub: dict, now: float | None = None) -> dict:
    """Roles, cadena por rol, salud en una palabra y predicción. Nunca inventa:
    sin fuente legible o sin Hub, cada dato dice «sin dato»."""
    now = time.time() if now is None else now
    gen = _load_generator()
    if gen is None:
        return {"ok": False, "reason": "generador", "strip": "", "roles": []}
    try:
        source = gen.load_source(MODELOS)
    except Exception:
        return {"ok": False, "reason": "fuente", "strip": "", "roles": []}
    order = [p["provider"] for p in source["provider_order"]]
    strip = " → ".join(ROLE_ORDER_LABELS.get(p, p) for p in order)
    accounts = hub.get("accounts") or []
    roles = []
    for role, models in source["roles"].items():
        chain, predicted = [], None
        for prov in order:
            model = models.get(prov)
            if model is None:
                continue
            if prov == "openrouter":
                health = "Sin dato"
            elif not hub.get("ok"):
                health = "Sin dato"
            else:
                mine = [a for a in accounts if a["provider"] == prov]
                if not mine:
                    health = "Sin dato"
                elif all(a["unavailable"] or any(c["scope"] == "model" and same_model(c["model"], model)
                                                 for c in a["cooldowns"]) for a in mine):
                    health = "EN PAUSA"
                else:
                    health = "OK"
            viable = health == "OK" or (prov == "openrouter" and hub.get("ok"))
            step = {"provider": prov, "model": model, "health": health}
            if viable and predicted is None:
                step["predicted"] = True
                predicted = step
            chain.append(step)
        roles.append({"role": role, "chain": chain,
                      "predicted_model": predicted["model"] if predicted else None,
                      "predicted_provider": predicted["provider"] if predicted else None})
    return {"ok": True, "reason": "", "strip": strip, "roles": roles, "hub_ok": bool(hub.get("ok"))}


RENAME_HINTS = (("gemini-4-neon-high", "gemini-4-neon"), ("grok-4.7", "grok-4.7-build"))


def probe_words(role: str, expected: str | None, answered: str) -> dict:
    """Esperado vs respondió, sin pintar error lo que es un renombre conocido
    ni lo que el Hub disfraza (openrouter con force-mapping)."""
    if not answered or answered.startswith("HTTP ") or answered.startswith("(sin"):
        return {"role": role, "expected": expected, "answered": answered, "verdict": "error",
                "text": "No respondió ningún modelo."}
    if expected and answered == expected:
        return {"role": role, "expected": expected, "answered": answered, "verdict": "ok",
                "text": f"Respondió {answered}."}
    if answered == role:
        return {"role": role, "expected": expected, "answered": answered, "verdict": "rename",
                "text": f"Respondió el nombre del rol; el Hub disfraza la respuesta (esperado: {expected})."}
    for want, got in RENAME_HINTS:
        if expected == want and answered == got:
            return {"role": role, "expected": expected, "answered": answered, "verdict": "rename",
                    "text": f"Respondió {answered}, el nombre con el que el Hub sirve {want}."}
    return {"role": role, "expected": expected, "answered": answered, "verdict": "other",
            "text": f"Respondió otro modelo: {answered} (esperado: {expected})."}


def probe_role_board(role: str) -> dict:
    """Un pedido mínimo real al Hub para un rol conocido; sin clave no inventa."""
    gen = _load_generator()
    if gen is None:
        raise ValueError("No pude cargar el generador de alias.")
    try:
        source = gen.load_source(MODELOS)
        _text, cfg = gen._read_live()
    except Exception:
        raise ValueError("No pude leer la fuente de roles ni la config del Hub.")
    if role not in source["roles"]:
        raise ValueError("Ese rol no existe.")
    client_key = gen._client_key(cfg)
    if not client_key:
        raise ValueError("No encontré la clave de acceso del Hub; no probé nada.")
    roles_data = role_board(hub_report())
    card = next((r for r in roles_data["roles"] if r["role"] == role), None)
    predicted = (card or {}).get("predicted_model")
    _ok, answered = gen.probe_role(role, client_key)
    expected = predicted or answered
    return probe_words(role, expected, answered)


class Handler(BaseHTTPRequestHandler):
    repo = "."

    def log_message(self, *args):
        pass

    def _send(self, status: int, body: bytes, kind: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path in ("/", "/index.html"):
            self._send(200, (HERE / "index.html").read_bytes(), "text/html; charset=utf-8")
        elif self.path == "/api/board.json":
            try:
                body, status = json.dumps(build_board(self.repo), ensure_ascii=False).encode(), 200
            except Exception as err:  # the page shows the message instead of a blank screen
                body, status = json.dumps({"error": str(err)}, ensure_ascii=False).encode(), 500
            self._send(status, body, "application/json; charset=utf-8")
        else:
            self._send(404, b"no existe", "text/plain; charset=utf-8")

    def _own_origin(self) -> bool:
        """A write is accepted only from this page itself: loopback Host (against DNS tricks), the same Origin, JSON."""
        port = self.server.server_address[1]
        ok = {f"127.0.0.1:{port}", f"localhost:{port}"}
        origin = self.headers.get("Origin") or ""
        return (self.headers.get("Host") in ok and origin in {f"http://{h}" for h in ok}
                and (self.headers.get("Content-Type") or "").split(";")[0].strip() == "application/json")

    def _json(self, status: int, data: dict) -> None:
        self._send(status, json.dumps(data, ensure_ascii=False).encode(), "application/json; charset=utf-8")

    def do_POST(self):
        if self.path == "/api/roles/probe":
            if not self._own_origin():
                return self._json(403, {"error": "Este pedido no viene de la pantalla de la mesa."})
            try:
                body = json.loads(self.rfile.read(min(int(self.headers.get("Content-Length") or 0), 20000)) or b"{}")
                role = body["role"]
                if not isinstance(role, str):
                    raise ValueError
            except (ValueError, KeyError, TypeError):
                return self._json(400, {"error": "El pedido no tiene la forma esperada."})
            try:
                self._json(200, probe_role_board(role))
            except ValueError as err:
                self._json(422, {"error": str(err)})
            return
        if self.path not in ("/api/reviewers/preview", "/api/reviewers/save"):
            return self._json(404, {"error": "no existe"})
        if not self._own_origin():
            return self._json(403, {"error": "Este pedido no viene de la pantalla de la mesa."})
        try:
            body = json.loads(self.rfile.read(min(int(self.headers.get("Content-Length") or 0), 20000)) or b"{}")
            entries, expect = body["entries"], body.get("expect", "")
            if not (isinstance(entries, list) and all(isinstance(e, str) for e in entries) and isinstance(expect, str)):
                raise ValueError
        except (ValueError, KeyError, TypeError):
            return self._json(400, {"error": "El pedido no tiene la forma esperada."})
        save = self.path.endswith("/save")
        if save and body.get("confirm") is not True:
            return self._json(400, {"error": "Falta la confirmación explícita."})
        try:
            self._json(200, write_reviewers(self.repo, entries, expect, dry_run=not save))
        except ValueError as err:
            self._json(422, {"error": str(err)})

    do_PUT = do_DELETE = lambda self: self._send(405, b"metodo no permitido", "text/plain; charset=utf-8")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=int(os.environ.get("REVIEWER_BOARD_PORT", DEFAULT_PORT)))
    ap.add_argument("--repo", default=".")
    args = ap.parse_args()
    Handler.repo = args.repo
    server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    print(f"reviewer-board: http://127.0.0.1:{args.port}/", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
