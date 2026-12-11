# reviewer-board

A read-only page: the reviewer order, who `reviewer-pick` would start today, and why each skipped one is skipped.
Stage 1 of the reviewer board; it changes nothing.

    python3 extras/reviewer-board/board.py            # http://127.0.0.1:8765/ and /api/board.json
    python3 extras/reviewer-board/board.py --port 9000 --repo /path/to/repo

Standard library only. It binds to 127.0.0.1. Every write method answers 405.

## Where each thing comes from

- Order and today's pick: `skills/wave/scripts/reviewer-pick` and the `reviewer_models` setting. Never recomputed here.
- Why one is skipped: `reviewer-pick` says which entries it skipped; the reason is the line in the quota marks file
  (`$JSTACK_QUOTA_MARKS`, default `~/.config/jstack/quota-marks.txt`).
- The Hub: `GET /v0/management/auth-files` on `$REVIEWER_BOARD_HUB` (default `http://127.0.0.1:8317`), with the key
  read in process from `$REVIEWER_BOARD_HUB_KEY_FILE` (default `~/.cli-proxy-api/management.key`). The key is never
  printed, stored or sent to the page. Only provider, paused or not and the retry time are kept; no emails or tokens.
  The Hub bans an address after a few refused calls, so a refusal is remembered for 10 minutes.
- Level: the `(high)` suffix of the model in `reviewer_models`; without it the page says the level is not given.

The unit in `reviewer-board.service.example` is an example; nothing here installs it.
