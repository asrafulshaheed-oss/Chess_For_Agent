# Chess Arena — Agentic AI Chess Platform

Mirrored on GitHub: [boss-defender/Chess_For_Agent](https://github.com/boss-defender/Chess_For_Agent) · [asrafulshaheed-oss/Chess_For_Agent](https://github.com/asrafulshaheed-oss/Chess_For_Agent)

**Static single-file app / GitHub Pages:** the repository root contains a self-contained `index.html` (identical to `../index.html` in the local project root) that opens with a double-click and hosts on GitHub Pages:

- https://boss-defender.github.io/Chess_For_Agent/
- https://asrafulshaheed-oss.github.io/Chess_For_Agent/

Clicking `index.html` is enough to run the arena — no Python process needed. It includes:

- **Configuration UI** — White/Black provider select, Base URL, API key, model / Google Colab tunnel URL, reasoning effort (levels depend on provider), advanced generation settings + manual reasoning override, four selectable time-control modes with the ¼ rule, selectable feature toggles, and JSON config copy. Settings persist in the browser (API keys are never stored).
- **Live AI matches from the browser** — direct browser-to-provider calls (Token Harbor and OpenRouter allow CORS; OpenAI-compatible/Colab endpoints work when CORS is permitted), AI vs AI and Human vs AI, clocks with dynamic warnings and mid-game clock changes, pause/resume, human-only undo, resign, retries, stats, live event feed, PGN copy, elapsed-time tracking in every mode, and a **Show thinking** button that streams the model's reasoning/visible output in real time.
- **Win / loss / draw animations** — checkmate crown celebration with confetti, loss emblem/shake, draw pulse/ring animation over the board.
- **Offline demo** — a rules-strict local board (two-player hot-seat and a small built-in minimax bot) with the same animations.
- **Instructions** for running the Python FastAPI backend below.

The Python backend (`python main.py`) remains available for the full server-side app and for local providers whose CORS policy blocks direct browser calls (e.g. Ollama: set `OLLAMA_ORIGINS=*` to allow the static page). The `Extra/` folder holds the original specification documents and board reference images.

Chess Arena is a local-first web application for **AI-vs-AI** and **Human-vs-AI** chess that evaluates how well language models actually play chess. It is not a chessboard demo: every move is validated by a strict authoritative engine, every clock is server-owned, every rejected attempt is recorded, and AI models are treated as untrusted players that can only submit a move proposal.

---

## Features

- **Two game modes**
  - **AI vs AI** — independently configured White and Black players, live observation of thinking state, submitted/accepted moves, explanations, latency, clocks, and evaluation statistics. No undo exists in this mode.
  - **Human vs AI** — choose White or Black. Click-to-move board with legal destination highlights and promotion dialog. The human can undo repeatedly (single plies or whole move pairs), including while the AI is thinking. Undo is human-only and unavailable in AI-vs-AI.
- **Authoritative chess rules** — powered by `python-chess`: legal move generation, check/checkmate, stalemate, castling, en passant, all four promotions, castling/en-passant state, fifty-move and threefold claims, seventy-five-move and fivefold automatic draws, insufficient material, FEN and PGN export.
- **Multi-provider AI layer**
  - **Local:** Ollama (native API) and LM Studio (OpenAI-compatible + native metadata).
  - **Google Colab / remote GPU:** paste the Cloudflare/ngrok tunnel URL from a Colab-Crush style `llama-server` notebook — no API key or manual model selection required.
  - **API providers:** Token Harbor, OpenRouter, and any custom OpenAI-compatible endpoint.
- **Honest reasoning-effort detection**
  - Token Harbor: explicit `reasoning` metadata (`supported_efforts`, `default_effort`).
  - Colab/llama-server: `/props` chat-template capabilities (`reasoning_effort_levels`, rejected tiers, `enable_thinking` → `off`).
  - Ollama: `/api/show` `thinking` capability mapped to `think=false|low|medium|high`.
  - LM Studio: metadata where available, clearly-labelled gpt-oss family heuristic otherwise.
  - OpenRouter: `supported_parameters` detection (`reasoning` or `reasoning_effort`).
  - Unknown providers expose only **Auto** unless the user sets an explicit manual override (labelled as manual, not detected). Unsupported values are never sent.
- **Four clock configurations** (shared total match time + per-move time — not a per-player chess clock)
  1. Unlimited total + unlimited move time (with stall detection; no silent forfeit).
  2. Unlimited total + limited move time (dynamic warnings; timeout loses on time).
  3. Limited total + unlimited move time (at expiry, most captured pieces wins; tie is a draw).
  4. Limited total + limited move time (move limit ≤ ¼ of total limit, enforced server-side).
- **Dynamic mid-game changes** — switch modes or change limits during a match without restarting. Elapsed total time is preserved (e.g. 20 min elapsed of 30 → change to 60 → 40 min remain). In-flight AI requests are cancelled and resubmitted with the updated context; expired new deadlines apply immediately.
- **Time warnings that reach the AI** — warnings are shown in the UI and delivered to the model. Because ordinary completion APIs cannot receive live messages mid-generation, the current request is safely cancelled and resubmitted with the remaining time and warning in the new prompt; stale responses from cancelled requests can never commit.
- **Security / anti-cheat** — the model only ever receives chess context and returns text; only a parsed, engine-validated move for the active side and active request can be committed. AI cannot see source code or secrets, cannot call control endpoints, cannot undo/resign/change rules, and cannot rewrite history. The audit trail is append-only.
- **Evaluation statistics** — accepted moves, illegal attempts, parsing failures, retries, average response time, total thinking time, provider errors, timeouts, captures, token usage (when supplied by the provider), game duration, result, PGN export.
- **Premium UI** — balanced stone-and-forest palette, custom SVG pieces, responsive board, live clocks, thinking indicator, warnings, live event feed, move history with model comments, stats tab, result modal, settings modal, toasts, WebSocket with automatic reconnect + polling fallback.
- **Automatic browser launch** on startup (`--no-browser` to disable).

---

## System requirements

- Linux (tested on Arch-based Omarchy; designed for any distro including Kali/Ubuntu/Debian/Fedora), macOS should also work.
- Python **3.10+** (3.12 recommended; tested with 3.12).
- A modern browser (Chromium/Chrome/Firefox).
- Optional: [Ollama](https://ollama.com) or LM Studio for local models; a Colab notebook for remote GPU models; API keys for Token Harbor / OpenRouter.

---

## Installation

```bash
cd work
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

Or with `uv`:

```bash
cd work
uv venv .venv --python python3
uv pip install --python .venv/bin/python -r requirements.txt
```

Optional: copy `.env.example` to `.env` and fill in API keys (`.env` is git-ignored).

---

## Startup

```bash
cd work
.venv/bin/python main.py
```

- Opens `http://127.0.0.1:8000` in your default browser.
- Flags: `--host 0.0.0.0`, `--port 8000`, `--no-browser`.
- Environment: `CHESS_ARENA_HOST`, `CHESS_ARENA_PORT`, `CHESS_ARENA_NO_BROWSER=1`.
- For LAN access: `python main.py --host 0.0.0.0` (same-origin CSRF protection still applies; there is no user authentication — keep it on trusted networks).

---

## Using the application

1. **Configure White and Black** — choose *AI Model* or *Human* for each side. One human + one AI = Human vs AI; both AI = AI vs AI. (Human vs Human is intentionally not supported in this build.)
2. **Provider setup** — pick a provider, optionally adjust Base URL / API key, click **Refresh models**, pick a model, then **Test connection**. The connection test verifies real reachability and lists what was actually verified (endpoint reachable, model list retrieved, model present, key verified for OpenRouter). Capabilities and allowed reasoning levels are displayed with their source.
3. **Time control** — pick one of the four modes and configure total/move limits.
4. **Start Game** — observe live or play moves on the board. During the match use **Rules & Clocks** to change limits/modes, **Pause/Resume**, **Undo** (human only), **Resign**, **Retry AI Move** (after an AI failure), **Flip Board**, and **Export PGN**.

---

## Provider configuration

### Ollama (local)

```bash
ollama serve
ollama pull qwen3:8b     # or any model you have
```

In Chess Arena: provider **Ollama (local)**, base URL `http://localhost:11434` (default), leave API key empty, **Refresh models**, choose a model, **Test connection**. Thinking-capable models expose `off / low / medium / high` mapped to Ollama's `think` parameter.

### LM Studio (local)

1. Start LM Studio → Developer tab → Start Server (default port `1234`).
2. Load a model.
3. In Chess Arena: provider **LM Studio (local)**, base URL `http://localhost:1234/v1`, **Refresh models**, choose model, **Test connection**.

LM Studio metadata (`/api/v0/models`) provides context length and load state. Reasoning controls are only offered when advertised; `gpt-oss` models get `low/medium/high` via a clearly-labelled family heuristic (`detected: false`). For other models use **Advanced → manual reasoning override** if your server supports it.

### API providers (Token Harbor, OpenRouter, custom)

- **Token Harbor** — base URL `https://tokenharbor.ai/v1`. Set `TOKENHARBOR_API_KEY` in the environment or paste the key in the setup panel. Model metadata exposes reasoning levels (e.g. `low, medium, high, xhigh`) and defaults.
- **OpenRouter** — base URL `https://openrouter.ai/api/v1`. Set `OPENROUTER_API_KEY` or paste the key. The connection test verifies the key via `/api/v1/key`. Reasoning support is detected from `supported_parameters`: `reasoning` maps to `{"reasoning":{"effort": ...}}`, `reasoning_effort` maps to the top-level field.
- **Custom OpenAI-compatible** — provide the base URL (a bare host gets `/v1` appended automatically), optional API key, and model id. Only parameters advertised in `supported_parameters` are sent (for example, `temperature` is omitted for Token Harbor models that do not list it). When the endpoint exposes no reasoning metadata, only Auto is shown unless you configure a manual override.

API keys are held server-side; they are never returned to the browser, written to logs/state/session files, or committed to Git. Error messages are redacted.

### Google Colab / Colab-Crush workflow

1. Open your Colab notebook that loads a model with `llama-server` (llama.cpp) and starts a Cloudflare quick tunnel (see `Help_Source/Colab-Crush` for the reference implementation used to design this adapter).
2. Copy the `https://....trycloudflare.com` tunnel URL.
3. In Chess Arena choose provider **Google Colab / llama-server URL**, paste the URL (with or without `/v1`), leave the model empty to auto-detect, optionally provide `COLAB_AGENT_API_KEY` if your tunnel requires auth.
4. Click **Test connection**. The adapter reads `GET {root}/props` and `GET {root}/v1/models`:
   - Model alias/name and context window from `/props`.
   - Reasoning tiers from `chat_template_caps.reasoning_effort_levels` (falling back to template scanning), excluding `reasoning_effort_rejected`; `enable_thinking` adds an `off` tier.
   - Reasoning requests are sent as `reasoning_effort`; `off` is sent as `chat_template_kwargs: {"enable_thinking": false}`.
   - If `/props` is unavailable but `/v1/models` answers, the connection still works with limited metadata and reasoning detection is reported honestly as unavailable.
5. A syntactically valid URL is never considered a successful connection; the test performs real HTTP requests with timeouts.

---

## Clock modes explained

| Mode | Total time | Move time | Result on expiry |
|---|---|---|---|
| 1 — Unlimited | ∞ | ∞ | No deadline. A stall warning is surfaced after the watchdog threshold; the game is never silently forfeited. |
| 2 — Move clock | ∞ | limited | Active player loses on time when the move deadline passes. |
| 3 — Match clock | limited | ∞ | At total expiry, the player who captured more pieces wins; equal captures = draw. |
| 4 — Full timer | limited | limited | Move limit must be ≤ total limit / 4 (validated in backend and UI). Move timeout loses on time; total timeout uses the capture-count rule. |

- **Total time** is the shared duration of the whole match measured from match start. It is not a per-player chess clock.
- **Move time** is measured from the beginning of the current turn.
- **Warnings** scale with the limit. For a 60 s move limit the thresholds are 20, 15, 10, 5, 4, 3, 2, 1 s (matching the specification example); a 20-minute limit warns at 5, 4, 3, 1 minute, 30 s, 15 s and 5 s.
- **Dynamic changes** preserve elapsed total time. Decreasing a limit below elapsed time applies the result immediately. Every change is recorded in the audit log and included in the next AI context; an in-flight AI request is cancelled and resubmitted with the change notice.
- **Pause/Resume** freezes both clocks (paused intervals are excluded) and cancels any in-flight AI request; resume reschedules the AI turn. A game paused in an AI error state stays in the error state until you press Retry.
- **Human undo semantics** — undo removes the human's last move and any AI reply after it (repeated undo walks back multiple moves). It restores the genuine previous position by replaying accepted moves, cancels any in-flight AI request, invalidates old request IDs, and records an `undo` audit event. Overall elapsed match time is **not** refunded; the move clock restarts fresh for the human's new turn. Undo is unavailable in AI-vs-AI and can never be requested or executed by an AI.
- **Timeout warnings to AI** — warnings trigger cancellation-and-resubmission of the current generation with the warning text and updated remaining time; the position is unchanged. Responses from cancelled requests are rejected as stale.

---

## Security model

- **Trusted layer:** chess engine, game controller, clock manager, move validator, result calculation, audit log, storage.
- **Untrusted layer:** provider responses and model text. The model receives only chess context (position, legal moves, history, clocks, warnings, rule changes) and returns text that is parsed for a `move` string (plus optional short comment). Unknown/extra fields (e.g. `undo`, `fen`, `admin`, `tool_calls`) are recorded as suspicious but ignored.
- Illegal moves, wrong-color moves, malformed responses and unsupported reasoning settings are rejected; the board is never modified. Retries are bounded within the move-time budget.
- Control actions (`undo`, `resign`, `pause`, `change_clock`, `retry_move`, …) are authorized server-side for the human owner only; AI has no route to invoke them.
- State-changing HTTP requests enforce same-origin (Origin vs Host) and the UI sets a strict CSP, `nosniff`, `X-Frame-Options: DENY`.
- Secrets are redacted in logs, errors, state snapshots, session files and audit records; `.env` is git-ignored.

---

## Testing

```bash
cd work
.venv/bin/python -m pytest -q
```

Coverage includes:

- **Chess rules:** starting position, legal/illegal moves, check, checkmate, stalemate, castling both sides, en passant, all four promotions, threefold/fivefold repetition, fifty/seventy-five move rules, insufficient material, FEN round-trip, PGN export, capture ledger, replay/undo restoration.
- **Parser:** valid JSON, fences, extra text, broken JSON, missing fields, non-string moves, illegal moves (never converted), wrong color, SAN fallback, promotion suffix, suspicious keys, oversized responses, comment sanitization.
- **Clocks (fake clock):** all four modes, warning schedules (60 s example), move/total expiry, dynamic increase/decrease, mode switching, 1/4 restriction, pause/resume, stop, snapshot.
- **Providers (mocked HTTP):** Token Harbor metadata + parameter filtering, SSE streaming, JSON fallback, malformed events, empty streams, first-token/idle/overall timeouts, cancellation, HTTP error mapping (401/403/404/429/5xx), Colab `/props` capability detection, template scanning, rejected tiers, `off` mapping, Ollama native streaming + `think`, LM Studio metadata/heuristic, OpenRouter parameter mapping + key check, manual overrides.
- **Game controller (fake clock + scripted providers):** full AI-vs-AI checkmate game, illegal/parse/provider retries, actionable AI failure in unlimited mode, limited-time failure → timeout loss, human vs AI moves, multi-step undo, undo while AI thinking, undo after finish, illegal/wrong-turn human moves, resign, total-time capture-count win/draw, dynamic clock changes with AI resubmission, immediate expiry, pause/resume, stale late responses, time warnings to AI, stall warnings.
- **Security:** control authorization matrix, malicious AI JSON fields ignored, wrong-color AI moves, repeated illegal attempts never touch the board, secrets never leak to state/events/prompts/disk, redaction, append-only audit, stale response after undo.
- **API / WebSocket:** setup flow, validation errors, human move/undo/clock/resign, AI-vs-AI blocks undo/resign, API key non-exposure, cross-origin POST blocking, provider endpoint validation, WebSocket initial state and live event push.

**Real integration test** (opt-in, uses the Token Harbor key from `TOKENHARBOR_API_KEY` or read-only from `~/.claude/settings.json`; never printed):

```bash
CHESS_ARENA_REAL_TEST=1 .venv/bin/python -m pytest tests/test_real_tokenharbor.py -s
```

It verifies real connection/model discovery, capability metadata, a real legal move with a selected reasoning effort, and a full controller-driven AI-vs-AI two-ply game.

---

## Project structure

```
.
├── index.html                  # Self-contained static preview (double-click / GitHub Pages)
├── Extra/                      # Original specification documents + board reference images
├── main.py                     # Entry point: starts server, opens browser
├── requirements.txt
├── .env.example
├── pytest.ini
├── chess_arena/
│   ├── config.py               # paths, env, secret redaction
│   ├── engine.py               # python-chess authoritative wrapper
│   ├── clocks.py               # 4 modes, warnings, dynamic limits, pause
│   ├── move_parser.py          # robust untrusted response parsing
│   ├── prompts.py              # AI context + system prompt
│   ├── reasoning.py            # capability detection/normalisation
│   ├── security.py             # control-action authorization
│   ├── storage.py              # atomic state + append-only audit
│   ├── evaluation.py           # per-player statistics
│   ├── game.py                 # GameController (turns, AI, undo, rules)
│   ├── server.py               # FastAPI REST + WebSocket + static
│   └── providers/
│       ├── base.py             # interface, errors, config
│       ├── openai_compat.py    # Token Harbor / OpenRouter / custom
│       ├── colab.py            # Colab-Crush llama-server tunnel adapter
│       ├── ollama.py           # Ollama native adapter
│       ├── lmstudio.py         # LM Studio adapter
│       └── registry.py         # provider resolution/creation
├── web/
│   ├── index.html
│   ├── css/style.css
│   └── js/{api,pieces,board,app}.js
└── tests/
    ├── conftest.py
    ├── test_engine.py
    ├── test_parser.py
    ├── test_clocks.py
    ├── test_providers.py
    ├── test_game.py
    ├── test_security.py
    ├── test_api.py
    └── test_real_tokenharbor.py
```

Runtime artifacts: `../logs/` (`game_state.json`, `session.json`, `audit.jsonl`, `model_calls/`), `../progress/` (handoff reports), `../tmp/`, `../cache/`. All are git-ignored.

---

## Known limitations

- **Human vs Human** is not supported (choose AI vs AI or Human vs AI).
- **Claimable draws are auto-claimed**: positions satisfying the fifty-move rule or threefold repetition are declared draws automatically by the engine (documented design choice for fair AI evaluation).
- **SAN fallback:** models are prompted to use UCI; if they return unambiguous SAN (e.g. `Nf3`, `O-O`) it is parsed exactly. An illegal move is never converted into another move.
- **Reasoning effort detection is best-effort and honest:** LM Studio's gpt-oss levels are a labelled family heuristic; OpenRouter effort levels are standard values inferred from advertised parameter support (not enumerated by the provider); anything undiscovered is Auto-only unless a manual override is configured.
- **Warnings to AI use cancel-and-resubmit**, not live injection, because standard completion APIs cannot receive new messages mid-generation. Very short move limits with many warning thresholds may cause several resubmissions; each resubmission is bounded by the move deadline.
- **Unlimited move time** has no chess deadline, but transport watchdogs (first token 600 s, idle 300 s by default, configurable via env) detect stalled streams; after bounded retries the game enters an actionable error state rather than fabricating a move or forfeiting.
- **In-memory sessions:** a running match is not automatically resumed after a server restart, although state/session/audit files are persisted for inspection and handoff.
- **No built-in tournament/bracket runner** or Stockfish analysis; the selected model always chooses its own moves.
- **Colab tunnels expire** when the Colab runtime restarts; paste the new URL if that happens.
- **API keys pasted in the UI** live in server memory for the session and are not encrypted at rest; use environment variables or `.env` for persistent keys.
