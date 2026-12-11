# reviewer-board

One line per reviewer: who `reviewer-pick` would start today and each one's short quota status. The operator can
reorder and set the level of the Hub entries and save it.

    python3 extras/reviewer-board/board.py            # http://127.0.0.1:8765/ and /api/board.json
    python3 extras/reviewer-board/board.py --port 9000 --repo /path/to/repo

Standard library only (the roles section also needs PyYAML, through the stage-1 generator). It binds to 127.0.0.1.

## Daily work roles (stage 3, read-only + probe)

Below the reviewer list, «Trabajo diario» shows the readout of the Hub roles (`rol-codigo`, `rol-sully`, `rol-ui`,
`rol-orquestador`, `rol-revision`): the fixed global order strip, one card per role with its provider → model chain,
one-word health (OK / EN PAUSA / Sin dato) and «respondería hoy». The source is the YAML block in
`references/modelos.md`, read through the stage-1 generator (`scripts/hub-alias/hub_alias.py`, branch
`claude/hub-alias-generator` of base) imported as a library — no copy of its logic. Health comes from
`GET /v0/management/auth-files` (cached like the rest); openrouter is a key group and always says «Sin dato».
«Probar» sends one minimal real request per role and shows esperado vs respondió from the response `model`:
known renames (antigravity, xai) and the openrouter force-mapping disguise are «renombre», never a painted error.
There is no save button for roles yet; edits are stage 4. The demo on port 8791 keeps pointing at the copy
`~/.cache/reviewer-board-demo/settings`.

## Changing the order and the level (stage 2)

On the page: the arrows (or dragging a row) move a reviewer; the level choice (Baja, Media, Alta, or none) appears on
`hub` entries only, because the level is written inside the model name, `muse-ember-1.1-free(high)`, and the Hub only
accepts `low`, `medium` and `high`. Other providers get no suffix, and there is no "Máxima". Nothing is written until
"Revisar y guardar…" shows the list before and after, in words, and the operator answers "Sí, guardar".

The rules, each with a test in `tests/test_reviewer_board_edit.py`:

- The write is `jstack-settings reviewer_models --set VALUE`: the board never edits the file itself. It validates every
  entry (`provider:model`, a provider alone, or `auto`; the level only `(low|medium|high)`; `auto` last; no repeats).
- Before writing it copies the file to `<settings>.bak-YYYYMMDD-HHMMSS`; then it replaces only the
  `reviewer_models:` line (every other byte stays) and swaps the file in atomically, keeping its permissions.
- The file is `$JSTACK_USER_SETTINGS`, default `~/.config/jstack/settings`. If `JSTACK_REVIEWER_MODELS` or the repo's
  `AGENTS.md` sets the list, those win over the file, so the page says so and does not save.
- If the file changed after the page loaded, saving is refused (`--expect`); reload and try again.
- A write is accepted only with `Origin` equal to the page's own `http://127.0.0.1:<port>` (or `localhost`), a loopback
  `Host`, `Content-Type: application/json` and `"confirm": true`. Anything else answers 403/400 and changes nothing.
- No history yet: that is stage 3. The dated backups are the only trace.

## Where each thing comes from

- Order and today's pick: `skills/wave/scripts/reviewer-pick` and the `reviewer_models` setting. Never recomputed here.
- Why one is skipped: `reviewer-pick` says which entries it skipped; the reason is the line in the quota marks file
  (`$JSTACK_QUOTA_MARKS`, default `~/.config/jstack/quota-marks.txt`).
- The Hub: `GET /v0/management/auth-files` on `$REVIEWER_BOARD_HUB` (default `http://127.0.0.1:8317`), with the key
  read in process from `$REVIEWER_BOARD_HUB_KEY_FILE` (default `~/.cli-proxy-api/management.key`, the official source of
  the Hub management key; do not put the key in the unit file, the repo or an environment variable). The key is never
  printed, stored or sent to the page. Only provider, paused or not and the retry time are kept; no emails or tokens.
  The Hub bans an address after a few refused calls, so a refusal is remembered for 10 minutes.
- Level: the `(high)` suffix of the model in `reviewer_models`; without it the row shows no level at all.
- Readable names and `Gratis`: the Hub publishes no model catalog, so `NAMES` in `board.py` spells the known ids;
  an unknown id shows as it comes, with no invented label or cost.
- The save bar appears only with unsaved changes, with what changed and who would review today under the draft
  order (recomputed from the same marks/Hub statuses, which do not depend on order). Data refreshes every minute
  only while nothing is unsaved.

The unit in `reviewer-board.service.example` is an example; nothing here installs it.
