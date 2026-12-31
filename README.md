<div align="center">

# Chess Arena

**Agentic AI Chess Intelligence — evaluate how well language models actually play chess.**

<p>
  <a href="https://github.com/boss-defender/Chess_For_Agent"><img alt="GitHub" src="https://img.shields.io/badge/GitHub-boss--defender-1c3a2e?style=flat-square&logo=github"></a>
  <a href="https://github.com/asrafulshaheed-oss/Chess_For_Agent"><img alt="GitHub Mirror" src="https://img.shields.io/badge/GitHub-asrafulshaheed--oss-1c3a2e?style=flat-square&logo=github"></a>
  <a href="https://boss-defender.github.io/Chess_For_Agent/"><img alt="Static App" src="https://img.shields.io/badge/Static%20App-GitHub%20Pages-c9a86a?style=flat-square"></a>
</p>
<p>
  <img alt="Python" src="https://img.shields.io/badge/Python-3.10%2B-254c3c?style=flat-square&logo=python&logoColor=white">
  <img alt="Engine" src="https://img.shields.io/badge/Engine-python--chess-254c3c?style=flat-square">
  <img alt="Backend" src="https://img.shields.io/badge/Backend-FastAPI-254c3c?style=flat-square">
  <img alt="Tests" src="https://img.shields.io/badge/Tests-161%20passed-c9a86a?style=flat-square">
</p>

A local-first chess arena for **AI vs AI** and **Human vs AI** evaluation. Strict engine-validated moves, honest reasoning-effort detection, four clock modes, live rule changes, mid-game model swapping, live thinking streams, optional table talk, final AI reviews, previous-match memory, and a premium board.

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

> Both share the same rules engine, visual language, animations and features.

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
| **Four clock modes** | Unlimited, move clock, shared match clock (capture-count result), or both with move limit ≤ ¼ total time. |
| **Dynamic rules** | Change clock limits or switch modes mid-match; elapsed time is preserved, both AIs are notified, in-flight requests are resubmitted. |
| **Mid-game swap** | Change a player's API key, model or provider (API ↔ local ↔ Colab) without restarting; connection is tested first and the in-flight request is replaced. |
| **Human-only undo** | Undo repeatedly in Human vs AI (even while AI thinks); restores the genuine position; impossible in AI vs AI. |
| **Live thinking stream** | **Show thinking** button streams reasoning tokens and visible output in real time while a model plays. |
| **Table talk** | Optional short comments (max 10 words, 2-4 recommended) from AI or human; visible in AI vs AI; both AIs see recent comments in their context. |
| **Final reviews** | After the game every AI writes a short 2-3 line review; in AI vs AI both review each other sequentially (the second can acknowledge the first); humans see all reviews. |
| **Previous-match memory** | Every finished match (result, moves, mistakes, stats, reviews) is stored; each new game includes a context-aware summary of past matches so models can learn from mistakes across rematches. |
| **Live reasoning effort** | Change either AI's reasoning effort mid-match from the game screen; the in-flight request is cancelled and resubmitted with the new effort and both players are notified. |
| **Elapsed time** | Always tracked and displayed, in unlimited and limited modes. |
| **Win / loss / draw animations** | Crown celebration with confetti, loss emblem/shake, draw pulse/ring — over the board and in the result modal. |
| **Anti-cheat by design** | Models only propose a move; the engine validates it, rejects illegal/wrong-color moves, blocks control actions server-side and redacts secrets. |

---

<details>
<summary><b>Play the single-file app — configuration, live matches &amp; browser notes</b></summary>

`index.html` is a complete client-side arena: no server process is required.

- **Configuration inputs:** provider select, Base URL, API key, model / Google Colab tunnel URL, reasoning effort, Test connection, advanced generation settings (temperature, max tokens, manual reasoning override), game mode, four time-control modes with ¼ validation, selectable feature toggles, Save / Copy JSON / Reset. Settings persist in the browser; **API keys are never stored**.
- **Live AI matches:** AI vs AI and Human vs AI; streaming responses; clocks with dynamic warnings; pause/resume; human undo; resign; retry; live event feed; stats; PGN copy.
- **Mid-game swap:** **⇄ Swap Model** changes the selected player's provider / API key / model / reasoning effort mid-match. The new connection is tested before applying; an in-flight request for that player is cancelled and resubmitted with the new model; board, clocks and history are untouched.
- **Table talk:** optional comments (max 10 words) from AI and human in a clearly visible panel; AI comments appear in AI vs AI too and are included in the opponent's next prompt.
- **Final reviews & match memory:** when a game ends each AI writes a short final review (visible to humans, and in AI vs AI the second reviewer can respond to the first). Match summaries — result, moves, mistakes, stats and reviews — are saved locally in the browser (`localStorage`) and shown to each AI in later games; **Clear match memory** wipes them.
- **Live reasoning effort:** the **Reasoning effort** selector under the board changes either AI's effort mid-game; the request in flight is cancelled and resubmitted with the new effort and a change notice.
- **Thinking & time:** **Show thinking** streams the model's reasoning/visible output; an always-visible elapsed line tracks total and move time in every clock mode.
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
| 2 — Move clock | ∞ | limited | Active player loses on time. |
| 3 — Match clock | limited | ∞ | At total expiry, most captured pieces wins; tie = draw. |
| 4 — Full timer | limited | limited | Move limit ≤ total / 4 (enforced in backend and UI). Move timeout loses; total timeout uses capture-count rule. |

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
- **Previous-match memory:** every finished match is stored as a summary — mode, players/models, result, move list (SAN), capture counts, duration, per-player stats (illegal attempts, parsing failures, timeouts, provider errors, accepted moves, average response) and final reviews. Each new game includes the last up to 100 summaries in every AI's turn context (`PREVIOUS MATCH MEMORY`), phrased from that player's perspective (`you WON` / `you LOST` / `draw`), so rematches become context-aware.
  - Single-file app: stored in `localStorage` (`chessArenaMatchMemoryV1`), with a **Clear match memory** button and a remembered-count indicator.
  - Python backend: stored in `logs/match_history.json` (last 200 kept, git-ignored).
  - Undoing a finished Human vs AI game drops its premature summary; the game is recorded again when it ends.
- **Live reasoning effort:** while a match is running, pick a player and a level from the **Reasoning effort** row and press **Apply**. Only levels advertised for that model are offered; the new level is sent on the next request, an in-flight request is cancelled and resubmitted with a notice, and the change appears in the event feed and rule-change context. Works in both apps.

</details>

<details>
<summary><b>Security &amp; anti-cheat model</b></summary>

- **Trusted:** chess engine, game controller, clocks, validator, result calculation, audit log.
- **Untrusted:** provider responses and model text. Only a parsed, engine-validated move for the active side and active request can be committed; suspicious fields (`undo`, `fen`, `admin`, ...) are recorded and ignored.
- Control actions (`undo`, `resign`, `pause`, `change_clock`, `swap_player`, `chat`, ...) are authorized server-side for the human owner; AI cannot invoke them.
- State-changing HTTP requests enforce same-origin; responses carry CSP, `nosniff` and `X-Frame-Options: DENY`.
- Secrets are redacted from logs, errors, state/session files, audit records and model prompts; `.env` is git-ignored.

</details>

<details>
<summary><b>Testing</b></summary>

```bash
cd work
.venv/bin/python -m pytest -q          # 161 passed, 2 skipped
```

The suite covers chess rules, parsing (including optional chat), all four clock modes with a fake clock, provider adapters against mocked HTTP transports, mid-game swaps, table talk, final reviews, previous-match memory, live reasoning-effort changes, anti-cheat/security, game modes, and REST/WebSocket APIs. Browser smoke tests with headless Chrome verify the single-file app offline demo, live AI matches, thinking stream, swap flow, chat, live reasoning changes, match memory, final reviews, clocks and win/loss/draw animations; a full-app smoke test drives the Python-backed UI against a mock provider.

**Real Token Harbor test** (opt-in; uses `TOKENHARBOR_API_KEY` or read-only `~/.claude/settings.json`, never printed):

```bash
CHESS_ARENA_REAL_TEST=1 .venv/bin/python -m pytest tests/test_real_tokenharbor.py -s
```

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
│   ├── game.py                 # GameController (turns, AI, undo, swap, chat, reviews, memory)
│   ├── server.py               # FastAPI REST + WebSocket + static
│   └── providers/              # base, openai_compat, colab, ollama, lmstudio, registry
├── web/
│   ├── index.html
│   ├── css/style.css
│   └── js/{api,pieces,board,app}.js
├── tests/                      # pytest suite (161 passed, 2 opt-in skipped)
└── .github/workflows/pages.yml # GitHub Pages deployment
```

</details>

<details>
<summary><b>Known limitations</b></summary>

- Human vs Human is not supported; claimable draws are auto-claimed; no tournament/bracket runner or built-in Stockfish analysis.
- Reasoning detection is best-effort and honestly labelled: LM Studio `gpt-oss` levels are a family heuristic, OpenRouter levels are standard values inferred from parameter support, anything undiscovered is Auto-only unless a manual override is set.
- Unlimited move time has no chess deadline, but transport watchdogs (first token 600 s, idle 300 s by default, configurable) recover from stalled streams; after bounded retries the game enters an actionable error state rather than fabricating a move or forfeiting.
- A running match is not automatically resumed after a server restart; state/session/audit/match-history files are persisted for inspection.
- Match memory sends up to the last 100 summaries to each AI (each move list truncated to 360 characters); reviews are capped at 1200 characters. Very long histories are therefore bounded.
- Browser direct calls require provider CORS; local HTTP providers may need `OLLAMA_ORIGINS=*` locally or the Python backend.
- GitHub Pages legacy builds can be slow on new repositories; the repo includes an Actions workflow fallback.

</details>

---

<div align="center">

**[Play the static app](https://boss-defender.github.io/Chess_For_Agent/)** · **[boss-defender/Chess_For_Agent](https://github.com/boss-defender/Chess_For_Agent)** · **[asrafulshaheed-oss/Chess_For_Agent](https://github.com/asrafulshaheed-oss/Chess_For_Agent)**

<sub>Chess Arena — strict rules, real models, honest evaluation.</sub>

</div>
