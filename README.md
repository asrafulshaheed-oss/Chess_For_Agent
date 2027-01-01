<div align="center">

# Chess Arena

**Agentic AI Chess Intelligence — evaluate how well language models actually play chess.**

Try it now : https://boss-defender.github.io/Chess_For_Agent

<p>
  <a href="https://github.com/boss-defender/Chess_For_Agent"><img alt="GitHub" src="https://img.shields.io/badge/GitHub-boss--defender-1c3a2e?style=flat-square&logo=github"></a>
  <a href="https://github.com/asrafulshaheed-oss/Chess_For_Agent"><img alt="GitHub Mirror" src="https://img.shields.io/badge/GitHub-asrafulshaheed--oss-1c3a2e?style=flat-square&logo=github"></a>
  <a href="https://boss-defender.github.io/Chess_For_Agent/"><img alt="Static App" src="https://img.shields.io/badge/Static%20App-GitHub%20Pages-c9a86a?style=flat-square"></a>
</p>
<p>
  <img alt="Python" src="https://img.shields.io/badge/Python-3.10%2B-254c3c?style=flat-square&logo=python&logoColor=white">
  <img alt="Engine" src="https://img.shields.io/badge/Engine-python--chess-254c3c?style=flat-square">
  <img alt="Backend" src="https://img.shields.io/badge/Backend-FastAPI-254c3c?style=flat-square">
  <img alt="Tests" src="https://img.shields.io/badge/Tests-227%20passed-c9a86a?style=flat-square">
</p>

A local-first chess arena for **AI vs AI** and **Human vs AI** evaluation. Strict engine-validated moves, honest reasoning-effort detection, four clock modes with **move-timeout turn skipping** (a timeout never declares a winner), live rule changes, mid-game model swapping, live reasoning changes, honest thinking/activity streams, optional table talk, final AI reviews, hierarchical persistent match memory, hash-chained move audit/tamper detection, and a premium board.

</div>

---

## Two ways to play

| | **Single-file app** | **Full Python backend** |
|---|---|---|
| Entry point | **`index.html`** — double-click it | `python main.py` |
| Install | Nothing — one self-contained file | Python 3.10+ and `requirements.txt` |
| AI calls | Direct from your browser to the provider | Server-side via FastAPI |
| Works on | `file://`, GitHub Pages, any static host | `http://127.0.0.1:8000` |
| Best for | Instant play, sharing, GitHub Pages | Local providers with strict CORS, API/automation |

> Both share the same rules engine, **Verdant Court** emerald/gold visual language, animations and features.

---

## Quick start

**Option A — zero install**

1. Open [`index.html`](index.html) (double-click locally, or use the [hosted preview](https://boss-defender.github.io/Chess_For_Agent/)).
2. In **Configure your AI arena**, choose a provider for White and Black, paste an API key if required, pick a model or paste a Google Colab tunnel URL, choose reasoning effort and time control.
3. Click **Test connection**, then **Start AI Match**.

**Option B — Python backend**

```bash
git clone https://github.com/boss-defender/Chess_For_Agent.git
cd Chess_For_Agent
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python main.py
```

The server starts at `http://127.0.0.1:8000` and opens your default browser.

<details>
<summary><b>Installation details &amp; startup options</b></summary>

- **Linux** (tested on Arch-based Omarchy; designed for any distro including Kali, Ubuntu, Debian, Fedora), macOS should work. **Python 3.10+** (3.12 recommended).
- With `uv`:

  ```bash
  uv venv .venv --python python3
  uv pip install --python .venv/bin/python -r requirements.txt
  ```

- Flags: `--host 0.0.0.0`, `--port 8000`, `--no-browser`.
- Environment: `CHESS_ARENA_HOST`, `CHESS_ARENA_PORT`, `CHESS_ARENA_NO_BROWSER=1`.
- Optional keys: copy `.env.example` to `.env` (git-ignored). Keys pasted in the UI stay in memory only.

</details>

---

## Feature highlights

| Feature | What it does |
|---|---|
| **Strict chess engine** | Legal moves, check/checkmate, stalemate, castling, en passant, all four promotions, fifty/seventy-five-move, threefold/fivefold repetition, insufficient material, FEN and PGN. |
| **Independent players** | Configure White and Black separately — Human or AI, different providers, models, API keys and reasoning effort. |
| **Reasoning effort** | Detected honestly from provider metadata, llama.cpp `/props`, Ollama `/api/show`, or a clearly-labelled manual override. |
| **Four clock modes** | Unlimited, move clock, shared match clock (capture-count result), or both with move limit ≤ ¼ total time. Move-time expiry **skips the current turn** (board, captures, castling, history unchanged; en passant cleared; fresh full timer for the next side; no win modal/winner; repeats indefinitely) and is fully separated from overall-match timeout in modes 3/4. |
| **Dynamic rules** | Change clock limits or switch modes mid-match; elapsed time is preserved, both AIs are notified, in-flight requests are resubmitted. |
| **Mid-game swap** | Change a player's API key, model or provider (API ↔ local ↔ Colab) without restarting; connection is tested first and the in-flight request is replaced. |
| **Human-only undo** | Undo repeatedly in Human vs AI (even while AI thinks); restores the genuine position; impossible in AI vs AI. Can be enabled/disabled from Arena Options. |
| **Live thinking stream** | **Open Thinking / Activity** button opens a collapsible panel streaming provider-exposed reasoning and visible output in real time while a model plays. |
| **Table talk** | Optional short comments (max 10 words, 2-4 recommended) from AI or human; visible in AI vs AI; both AIs see recent comments in their context. |
| **Final reviews** | After the game every AI writes a short 2-3 line review; in AI vs AI both review each other sequentially (the second can acknowledge the first); humans see all reviews. |
| **Previous-match memory** | Full persistent match records (moves detail, comments, timeout application events, reviews, mistakes, PGN, provider reliability) are stored with search/detail/export/delete/clear. Context is hierarchical, indexed, identity-aware and character-budgeted for 100+ matches. |
| **Live reasoning effort** | Change either AI's reasoning effort mid-match from the game screen; the in-flight request is cancelled and resubmitted with the new effort and both players are notified. |
| **Elapsed time** | Always tracked and displayed, in unlimited and limited modes. |
| **Win / loss / draw animations** | Crown celebration with confetti, loss emblem/shake, draw pulse/ring — over the board and in the result modal. |
| **Full-board AI awareness** | Every AI request gets one validated atomic snapshot: FEN, 8×8 ASCII board, structured piece inventory (both colors, all 64 squares mapped), board hash, check state, castling/en passant/clocks, latest + last White/Black actual moves, exhaustive legal moves, timeout counters/notices, and one TURN TIME BUDGET block. Optional **AI Context Inspector** shows exactly what each AI received. |
| **Dual histories** | Append-only hash-chained `logs/chess_history.jsonl` (accepted legal moves only) and `logs/event_history.jsonl` (timeouts, skipped turns, provider/model/API/reasoning/rule changes, cancellations, comments, game start/end); timeout notices mirrored to `logs/timeout_events.jsonl`; verified on resume with tamper halt/alert. |
| **Human-only time warnings** | No mid-generation clock warnings are ever injected or used to cancel/resubmit AI. Spaced one-time UI milestones (5m/3m/1m/30s scaled; nothing below 30s) go to the human UI only; authoritative deadlines are enforced independently with hard `asyncio.wait_for` cancellation and stale-response rejection. |
| **Anti-cheat by design** | AI's only mutation channel is `{move, comment}` via `/api/move`; strict UCI → legal-move membership → FEN-change check → validator-only `board.push`; all other mutation routes return 403 + `CHEAT_ATTEMPT`; hash-chained `logs/move_audit.jsonl` verified live and on resume (tamper halts and writes `progress/ALERT_TAMPER.md`); adapters are pure; secrets never enter prompts. |

---

<details>
<summary><b>Play the single-file app — configuration, live matches &amp; browser notes</b></summary>

`index.html` is a complete client-side arena: no server process is required.

- **Configuration inputs:** provider select, Base URL, API key, model / Google Colab tunnel URL, reasoning effort, Test connection, advanced generation settings (temperature, max tokens, request timeout, manual reasoning override), game mode, four time-control modes with ¼ validation, selectable feature toggles, Save / Copy JSON / Reset. Settings persist in the browser; **API keys are never stored** and are cleared from the form when the provider changes.
- **Live AI matches:** AI vs AI and Human vs AI; streaming responses; clocks with dynamic warnings; pause/resume; human undo; resign; retry; live event feed; stats; PGN copy.
- **Mid-game swap:** **⇄ Swap Model** changes the selected player's provider / API key / model / reasoning effort / request timeout mid-match. The new connection is tested before applying; an in-flight request for that player is cancelled and resubmitted with the new model; board, clocks and history are untouched.
- **Table talk:** optional comments (max 10 words) from AI and human in a clearly visible panel; AI comments appear in AI vs AI too and are included in the opponent's next prompt.
- **Final reviews & match memory:** when a game ends each AI writes a short final review (visible to humans, and in AI vs AI the second reviewer can respond to the first). Match summaries — result, moves, mistakes, stats and reviews — are saved locally in the browser (`localStorage`) and shown to each AI in later games; **Clear match memory** wipes them.
- **Live reasoning effort:** the **Reasoning effort** selector under the board changes either AI's effort mid-game; the request in flight is cancelled and resubmitted with the new effort and a change notice.
- **Thinking & time:** **Open Thinking / Activity** opens the collapsible panel streaming provider-exposed reasoning/visible output; an always-visible elapsed line tracks total and move time in every clock mode.
- **Offline demo:** a rules-strict local board (two-player hot-seat + small built-in minimax bot) works with no network.
- **CORS note:** Token Harbor and OpenRouter allow browser calls (`Access-Control-Allow-Origin: *`). Local servers such as Ollama may require `OLLAMA_ORIGINS=*` to accept a `file://` origin; on GitHub Pages (HTTPS) browsers block mixed-content requests to `http://localhost` — use the Python backend or run `index.html` locally for those providers.

</details>

<details>
<summary><b>Provider setup guides</b></summary>

<details>
<summary><b>Token Harbor (API)</b></summary>

- Base URL: `https://tokenharbor.ai/v1`
- Key: `TOKENHARBOR_API_KEY` in the environment, `.env`, or pasted in the setup panel.
- `/v1/models` exposes explicit `reasoning.efforts` / `supported_efforts` / `default_effort`; only advertised values are offered.

</details>

<details>
<summary><b>OpenRouter (API)</b></summary>

- Base URL: `https://openrouter.ai/api/v1`
- Key: `OPENROUTER_API_KEY` or paste in the UI. The connection test verifies the key via `/api/v1/key`.
- Reasoning support is read from `supported_parameters`: `reasoning` maps to `{"reasoning":{"effort": ...}}`, `reasoning_effort` maps to the top-level field.

</details>

<details>
<summary><b>Google Colab / Colab-Crush tunnel</b></summary>

1. Start a Colab notebook that runs `llama-server` (llama.cpp) behind a Cloudflare quick tunnel (see the reference workflow in `Help_Source/Colab-Crush`).
2. Copy the `https://....trycloudflare.com` URL.
3. Choose **Google Colab / llama-server URL**, paste the URL, leave the model empty to auto-detect, optionally add an API key if the tunnel requires one.
4. **Test connection** reads `GET {root}/props` and `GET {root}/v1/models`: model alias, context window and reasoning tiers (`chat_template_caps.reasoning_effort_levels`, template scanning, `enable_thinking` → `off`).

</details>

<details>
<summary><b>Ollama (local)</b></summary>

```bash
ollama serve
ollama pull qwen3:8b
```

Choose **Ollama (local)**, base URL `http://localhost:11434`, refresh models, test. Thinking-capable models expose `off / low / medium / high` mapped to Ollama's `think` parameter.

</details>

<details>
<summary><b>LM Studio (local)</b></summary>

1. Start LM Studio → Developer → Start Server (default port `1234`), load a model.
2. Choose **LM Studio (local)**, base URL `http://localhost:1234/v1`, refresh models, test.

Metadata from `/api/v0/models` provides context length and load state; `gpt-oss` models get a clearly-labelled family heuristic for reasoning levels.

</details>

<details>
<summary><b>Custom OpenAI-compatible endpoint</b></summary>

Provide the base URL (a bare host gets `/v1` appended automatically), optional API key, and model id. Only parameters advertised in `supported_parameters` are sent. When no reasoning metadata is exposed, only Auto is available unless a manual override is configured.

</details>

</details>

<details>
<summary><b>Time controls, dynamic rules &amp; undo semantics</b></summary>

| Mode | Total time | Move time | Result on expiry |
|---|---|---|---|
| 1 — Unlimited | ∞ | ∞ | No deadline. Stall warning only; never silently forfeited. |
| 2 — Move clock | ∞ | limited | Active player's turn is **skipped**; match continues, board/history unchanged, fresh full timer for the next side, timeout counter increments. Repeats indefinitely — never a win. |
| 3 — Match clock | limited | ∞ | At total expiry, most captured pieces wins; tie = draw (separate total-timeout handler). |
| 4 — Full timer | limited | limited | Move limit ≤ total / 4 (enforced in backend and UI). Move expiry skips the turn (total clock keeps running, never reset by skip/undo/reasoning change); total timeout uses capture-count rule. |

- **Total time** is the shared duration of the whole match measured from match start — not a per-player chess clock. **Move time** is measured from the beginning of the current turn.
- **Warnings** scale with the limit (e.g. 60 s → 20, 15, 10, 5, 4, 3, 2, 1 s; 20 min → 5, 4, 3, 1 min, 30 s, 15 s, 5 s). Warnings reach the AI via cancel-and-resubmit with updated context.
- **Dynamic changes** preserve elapsed total time; a deadline already in the past applies immediately. Every change is logged and included in the next AI context.
- **Pause/Resume** freezes clocks and cancels in-flight requests; resume reschedules the AI turn.
- **Human undo** removes the human's last move and any AI reply after it (repeated undo walks back multiple moves). Overall elapsed time is **not** refunded; the move clock restarts fresh for the human's new turn. Undo is unavailable in AI vs AI and can never be requested by an AI.

</details>

<details>
<summary><b>Mid-game swap — API key, model or provider</b></summary>

Available in both apps through **⇄ Swap Model**:

- Change only an API key, only a model, or switch provider type entirely — API (Token Harbor / OpenRouter) ↔ local (Ollama / LM Studio) ↔ Google Colab tunnel ↔ custom endpoint.
- The replacement connection is validated first (model discovery, reasoning capability check). On failure the old player remains active.
- Switching provider never forwards the previous provider's API key to the new provider.
- If it is that player's turn, the in-flight request is cancelled and resubmitted with the new model; the new prompt includes a notice about the change.
- Board, clocks, history and stats remain intact; the change is recorded as a `player_changed` event and included in both AI players' context.

</details>

<details>
<summary><b>Table talk — optional comments (max 10 words)</b></summary>

- AI models may include an optional `"chat"` field in their JSON response: `{"move":"e2e4","comment":"...","chat":"nice move"}`. Any short message is allowed — at most **10 words**, with 2-4 words recommended (`nice move`, `good game`, `my bad`, ...). It is completely optional.
- The prompt tells every model the word limit and examples; over-long AI messages are truncated to 10 words.
- Humans have a **Table Talk** input in live matches (optional, max 10 words enforced with a clear error).
- Comments are shown prominently in the Table Talk panel, live event feed and toasts — including in AI vs AI.
- Recent comments are included in each AI's next context (`TABLE TALK`), and a human comment arriving while an AI is thinking triggers a cancel-and-resubmit so the model sees it promptly.

</details>

<details>
<summary><b>Final reviews, previous-match memory &amp; live reasoning effort</b></summary>

- **Final review:** as soon as the game finishes, each AI player is asked for a brief plain-text review (2-3 lines recommended, no hard word limit, capped at 1200 characters). In AI vs AI the players are asked sequentially, so the second player receives the first player's review and can acknowledge it. In Human vs AI the human sees the AI's review; in AI vs AI the human observer sees both.
- **Previous-match memory:** every finished match creates a full persistent record — mode, player identities (model/provider/seat), result, reason, PGN, final FEN, moves detail (UCI/SAN/actor/captures/comments/effort/latency), captures, comments/table talk, timeout application events, key mistakes, turning points, provider reliability, per-player stats and final reviews. Future prompts receive a hierarchical, indexed, identity-aware, character-budgeted context (`PREVIOUS MATCH MEMORY`): summary/index + objective mistake counters + recent match detail + compact older-match index within the configured budget (default 7000 chars, up to 60000), so 100+ matches stay bounded and relevant. Memory scope can be shared or isolated by model/provider identity.
  - Single-file app: stored in `localStorage` (`chessArenaMatchMemoryV1`), with full **Match Memory** modal (search, filter by result/mode, inspect full record/reviews/comments/mistakes/timeouts/PGN, copy/export JSON, delete one record, clear all) and a remembered-count indicator.
  - Python backend: stored in `logs/match_history.json` plus `logs/matches/`, `logs/reviews/`, `logs/comments.json` (ignored by git); REST endpoints support search/detail/export/delete/clear.
  - Undoing a finished Human vs AI game drops its premature summary; the game is recorded again when it ends.
- **Live reasoning effort:** while a match is running, pick a player and a level from the **Reasoning effort** row and press **Apply**. Only levels advertised for that model are offered; unsupported levels are rejected with a warning and leave the game untouched. Each side is independent. The change is logged as `REASONING_CHANGE` with old/new level in `logs/session.json`/audit, both AIs are notified in their next prompt (own level for the changed side, honest opponent-change notice for the other, never claiming an unchanged side changed), and an in-flight request for that side is cancelled/resubmitted with the new effort while board/active side/remaining clocks are preserved. Works for API, local and Colab backends; model switches redetect capabilities.

</details>

<details>
<summary><b>Security &amp; anti-cheat model</b></summary>

- **Trusted:** chess engine, game controller, clocks, validator, result calculation, audit log.
- **Untrusted:** provider responses and model text. AI's only permitted mutation is a `{move, comment}` proposal through the single authoritative move endpoint `/api/move`. Any AI request to another state-mutating route or with extra state fields (`fen`, `board`, `clock`, ...) returns **403** and logs `CHEAT_ATTEMPT`.
- **Strict commit pipeline:** exact UCI regex `^[a-h][1-8][a-h][1-8][qrbn]?$` → `Move.from_uci` → legal-move membership → FEN before/after must differ → `board.push` only inside the trusted engine validator (replay/skip helpers stay inside `engine.py`). No strategic/Stockfish filter, so every genuinely legal move is accepted (castling, en passant, underpromotion, sacrifices, unusual moves). Illegal moves are rejected, logged as `ILLEGAL_MOVE`, and retried while the move clock continues; retry failure or expiry converges on turn skip (no win).
- **Race prevention:** request IDs, turn IDs, state version, cancellation tokens, monotonic deadlines and atomic accept-vs-timeout checks ensure a delayed/stale response can never mutate the board; wrong-turn/duplicate/timeout-skip attacks are rejected and audited.
- **Tamper evidence:** every accepted move appends an immutable hash-chained entry to `logs/move_audit.jsonl` (`seq`, `player`, `raw_response`, `parsed_move`, `fen_before`, `fen_after`, `chain_hash`, `timestamp`; each hash includes the previous hash). After each move the FEN is recomputed from move+skip history and compared with the board; mismatch halts with `CRITICAL TAMPER_DETECTED`. Resume verifies the whole chain and refuses tampered state with `progress/ALERT_TAMPER.md`.
- **Sandbox boundary:** provider adapters are pure HTTP/text adapters with no board object references and no `eval`/`exec`/`subprocess`/`os.system` reachable from AI output. AI output is parsed as text only; no AI-generated code is executed. Prompt context is scrubbed of absolute paths, env-var assignments and credential patterns. Because the static browser app ships inspectable JavaScript and calls providers directly from the browser, its strongest app-level guards are documented honestly; strict server authority belongs to the Python backend.
- Control actions (`undo`, `resign`, `pause`, `change_clock`, `swap_player`, `chat`, `reasoning`, memory admin, ...) are authorized server-side for the human owner; AI cannot invoke them. Rejected/stale/unauthorized/tamper/timeout-skip/provider-change/clock-change/undo/admin events are audited.
- State-changing HTTP requests enforce same-origin; responses carry CSP, `nosniff` and `X-Frame-Options: DENY`.
- Secrets are redacted from logs, errors, state/session files, audit records and model prompts; `.env` is git-ignored. Token-count fields are never redacted.

</details>

<details>
<summary><b>Testing</b></summary>

```bash
cd work
.venv/bin/python -m pytest -q          # 227 passed, 2 skipped (229 collected)
```

The suite covers chess rules, parsing (including optional chat), all four clock modes with a controllable fake clock, provider adapters against mocked HTTP transports, mid-game swaps, table talk, final reviews, hierarchical persistent match memory (100+ matches, CRUD/export), live reasoning-effort changes including in-flight cancel/resubmit and session `REASONING_CHANGE` logging, move-timeout turn skipping (AI and human, repeated, total-time separation, prompt notices, en passant, delayed stale responses), strict legal move acceptance, anti-cheat HTTP 403/`CHEAT_ATTEMPT`/move audit hash chain/tamper halt/restore refusal, provider failure resilience, game modes, and REST/WebSocket APIs. The `Timeout & Anti-Cheat` bugfix matrix lives in `tests/test_bugfix_anticheat.py` (25 tests); timeout-skip move numbering, frozen-chat context and illegal+timeout notice regressions live in `tests/test_regressions_extra.py`. Browser smoke tests with headless Chrome verify the single-file app offline demo, live AI matches, thinking stream, swap flow, chat, live reasoning changes, match memory, final reviews, clocks and win/loss/draw animations; a full-app smoke test drives the Python-backed UI against a mock provider.

**Real Token Harbor test** (opt-in; uses `TOKENHARBOR_API_KEY` or read-only `~/.claude/settings.json`, never printed):

```bash
CHESS_ARENA_REAL_TEST=1 .venv/bin/python -m pytest tests/test_real_tokenharbor.py -s
```

Verified live with `deepseek-v4.1-flash:free`: connection + model discovery (105 models), provider-metadata reasoning capabilities (`low/medium/high/xhigh`, default `xhigh`), legal move submission, and a 2-ply AI-vs-AI game. The root static app was also verified live in headless Chrome with the same model (4 plies, commentary, clocks, context inspector, thinking panel, zero console errors).

</details>

<details>
<summary><b>Project structure</b></summary>

```text
.
├── index.html                  # Self-contained single-file app (file:// + GitHub Pages)
├── Extra/                      # Original specification documents + board reference images
├── main.py                     # Python entry point (server + browser)
├── requirements.txt
├── .env.example
├── pytest.ini
├── chess_arena/
│   ├── config.py               # paths, env, secret redaction
│   ├── engine.py               # authoritative python-chess wrapper
│   ├── clocks.py               # 4 modes, warnings, dynamic limits, pause
│   ├── move_parser.py          # untrusted response + optional chat parsing
│   ├── prompts.py              # AI context, table talk, reviews, match memory, system prompt
│   ├── reasoning.py            # capability detection/normalisation
│   ├── security.py             # control-action authorization
│   ├── storage.py              # atomic state + append-only audit + match history
│   ├── evaluation.py           # per-player statistics
│   ├── context_builder.py      # full-board snapshot + turn context + dual history context
│   ├── game.py                 # GameController (turns, AI, undo, swap, chat, reviews, memory)
│   ├── server.py               # FastAPI REST + WebSocket + static
│   └── providers/              # base, openai_compat, colab, ollama, lmstudio, registry
├── web/
│   ├── index.html
│   ├── css/{style,tokens}.css     # tokens.css = Verdant Court theme tokens/overrides
│   └── js/{api,pieces,board,app}.js
├── tests/                      # pytest suite (227 passed, 2 opt-in skipped)
└── .github/workflows/pages.yml # GitHub Pages deployment
```

</details>

<details>
<summary><b>Known limitations</b></summary>

- Human vs Human is not supported; claimable draws are auto-claimed; no tournament/bracket runner or built-in Stockfish analysis.
- Reasoning detection is best-effort and honestly labelled: LM Studio `gpt-oss` levels are a family heuristic, OpenRouter levels are standard values inferred from parameter support, anything undiscovered is Auto-only unless a manual override is set.
- Unlimited move time has no chess deadline, but transport watchdogs (first token 600 s, idle 300 s by default, configurable) recover from stalled streams; after bounded retries the game enters an actionable error state rather than fabricating a move or forfeiting.
- After a server restart the saved match is restored read-only for inspection: the board is rebuilt from saved move+skip history, clocks and `timeout_count` are restored, and the move-audit hash chain is verified. Tampered/inconsistent audit state refuses resume, halts and writes `progress/ALERT_TAMPER.md`; restored matches require a new game to continue playing.
- Match memory context is hierarchical and character-budgeted (default 7000 chars, configurable 500–60000): summary/index + objective mistake counters + recent detail + compact older-match index; reviews are capped at 1200 characters. Records themselves keep full moves/comments/reviews (up to 200 local records) and are searchable/exportable.
- A static browser page cannot hide its JavaScript/source or protect in-memory API keys from a user with developer tools; it never persists keys to localStorage/config exports. Real server-side authority (single `/api/move` channel, enforced 403s, hash-chained audit, tamper halt) is provided by the Python backend, which is the recommended deployment for adversarial/untrusted models.
- Browser direct calls require provider CORS; local HTTP providers may need `OLLAMA_ORIGINS=*` locally or the Python backend.
- GitHub Pages legacy builds can be slow on new repositories; the repo includes an Actions workflow fallback.

</details>

---

<div align="center">

**[Play the static app](https://boss-defender.github.io/Chess_For_Agent/)** · **[boss-defender/Chess_For_Agent](https://github.com/boss-defender/Chess_For_Agent)** · **[asrafulshaheed-oss/Chess_For_Agent](https://github.com/asrafulshaheed-oss/Chess_For_Agent)**

<sub>Chess Arena — strict rules, real models, honest evaluation.</sub>

</div>
