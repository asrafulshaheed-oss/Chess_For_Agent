# `PROVIDER_ERROR_FIX_AND_PREMIUM_SHELL.md` — Fix Mid-Game "Model Provider Error" & Redesign the Whole Website Shell to Premium

> **File Purpose:** This file has **two independent workstreams**. Part A fixes the bug where the UI shows "model provider error" mid-game even though the connection test passes, forcing the user to click Retry. Part B redesigns the **entire website shell** (every screen, panel, control, modal, toast) to a genuinely premium feel modeled on chess.com/play — *not* the board itself (the board and pieces stay exactly as they are). Read both parts completely before touching any file. After implementing, run the verification checklists in Part A.6 and Part B.11 and only then re-ask for upload permission.

---

# PART A — BUG FIX: "Model Provider Error" Mid-Game Despite Passing Connection Test

## A.1 The Bug (as reported by user)

> *The connection test passes. But for some reason the game shows "model provider error" and gets stuck — I have to click Retry. When I click Retry, it comes back, then errors again in the middle of the game. Some models work fine in other contexts, but in the game they randomly show "model provider error" or hang.*

**Key clue:** *The connection test succeeds, but the in-game call fails.* This is not an auth problem. It is a **transient transport-layer failure** that the connection test doesn't exercise (the test is a short, fresh, non-streaming call; the game call is long-lived, streaming, and reuses pooled connections).

## A.2 Root Causes (the bug is one of these — fix all of them)

The search results point to **five distinct failure modes** that all manifest as "provider error" or a hang in exactly this pattern:

| # | Root cause | What happens | Fix |
|---|---|---|---|
| 1 | **Stale pooled HTTP/2 connection** | The client reuses an idle connection that the server silently reset. The next turn fails on stream connect with `PROTOCOL_ERROR`. The connection test uses a *fresh* connection and passes.  | Evict idle pooled connections on a timer (e.g., 30 s) and/or force a fresh connection per turn. |
| 2 | **Transient transport error after HTTP 200** | The server sends `200 OK` first, then drops the connection (ECONNRESET / "Invalid response body") before the body finishes. The SDK's `maxRetries` only covers connection errors, **not body-read errors**.  | Retry the **entire request** (not just the socket) on transient transport errors. |
| 3 | **Error delivered inside a 200 body** | OpenRouter sends `200 OK` with an error object and **no `choices`**. The client sees "no choices in response" with status 0 and gives up immediately.  | Parse the body: an `error` object at top level or on the first choice → treat as an API error with the reported code. A body with no choices and no error → retryable. |
| 4 | **Stream timeout too aggressive** | Some providers go silent for long stretches (thinking models). The client's inter-chunk timeout closes the stream prematurely. The connection test (short) never hits this.  | Raise the idle-stream timeout dramatically (e.g., 300 s), and/or keep-alive while waiting for the first token. |
| 5 | **Abandoned streams fill the connection pool** | A cancelled/timed-out stream is not closed. Connections pile up in `CLOSE_WAIT`; the pool fills; every later call times out.  | Give the provider its **own per-call HTTP client** and **explicitly close** cancelled streams in a `finally` block. |

**All five must be fixed.** Fixing only one leaves the bug reproducible.

## A.3 Required Fix Architecture

### A.3.1 Per-call isolated HTTP client (fixes #5)

- Do **not** share a module-level HTTP client across turns.
- Create a per-call client (or per-provider isolated client) with a bounded pool size.
- In a `try/finally`, **always** close the stream and the client — even on timeout or user cancel.

```python
async def call_provider(adapter, context, move_time_seconds):
    client = make_isolated_client()          # fresh, bounded pool
    try:
        return await asyncio.wait_for(
            adapter.get_move(context, client=client),
            timeout=move_time_seconds
        )
    finally:
        await client.aclose()                # always close, even on timeout
```

### A.3.2 Idle-connection eviction (fixes #1)

- Evict idle pooled connections on a **30-second** timer (or use a fresh connection per turn if the provider allows it).
- This bounds the stale-connection window while preserving reuse across fast turns. 

### A.3.3 Retry with backoff on transient errors (fixes #2, #3)

Wrap the **entire request** (not just the socket) in a retry loop:

```python
TRANSIENT = {
    "econnreset", "invalid response body", "remote protocol error",
    "eof while parsing", "connection reset", "no choices in response",
    "server disconnected without sending a response",
}

def is_transient(exc) -> bool:
    msg = str(exc).lower()
    return any(k in msg for k in TRANSIENT) or getattr(exc, "status", 0) >= 500

MAX_ATTEMPTS = 3
BACKOFF = [0.5, 1.0]  # seconds between attempts

async def with_transient_retry(fn):
    for attempt in range(MAX_ATTEMPTS):
        try:
            return await fn()
        except Exception as exc:
            if not is_transient(exc) or attempt == MAX_ATTEMPTS - 1:
                raise
            await asyncio.sleep(BACKOFF[attempt])
```

**Rules:**
- **Retry the whole HTTP request** — a retry on a 200-with-error-body must re-issue the request, not re-read the same broken body. 
- **Do NOT retry 4xx** (auth 401/403, moderation 403, context-length 400/422) — fail fast. 
- **The SDK's own retries are capped.** OpenRouter's SDK can retry 5xx for up to an hour by default — cap it (e.g., 15 s) and let the harness's retry take over. 
- **Honor `Retry-After`** if present on 402/429. 
- **Re-route on retry:** OpenRouter re-routes a re-issued request to another upstream endpoint, so the retry usually succeeds. 

### A.3.4 Streaming: long idle timeout + first-token handling (fixes #4)

- **Idle-stream timeout:** raise to **300 s** (from whatever it is now). Some thinking models go silent for minutes between chunks. 
- **Keep-alive:** OpenRouter sends `: OPENROUTER PROCESSING` keepalives — treat them as liveness, not as a stalled stream. 
- **First-token timeout:** apply the **move-time deadline** to the whole call (per the time-budget spec), but not a shorter idle timeout before the first token arrives.
- **Mid-stream error chunk:** if a chunk contains a top-level `error` object or `finish_reason: "error"`, treat the stream as **incomplete** and surface a retryable error — never as a success. 

### A.3.5 Fix the "stuck" symptom specifically

The user says *"it gets stuck at that time — I have to click Retry."* That means:

- The call is **not** being cancelled at the deadline (the `asyncio.wait_for` from the time-budget spec is missing or the timeout is too long).
- The UI shows "model provider error" but the adapter never emits a retry.
- **Fix:** every provider call MUST be wrapped in `asyncio.wait_for(..., timeout=move_time_seconds)` **and** the transient-retry loop must run **before** the deadline check. If the deadline is hit, the turn is skipped (per `TIME_BUDGET_AND_WARNINGS.md`) — not stuck on "provider error".

### A.3.6 Diagnostic logging (so this is never "unknown" again)

For every provider call, log to `logs/provider_calls.jsonl`:
- `provider`, `model`, `attempt`, `http_status`, `error_code`, `error_message` (verbatim), `elapsed_ms`, `stream_chunks_received`, `retry_delay_ms`, `outcome` (`success` / `retried` / `failed`)
- `connection_pool_size_at_start`, `connection_pool_size_at_end`
- `isolation_client_id` (so you can prove per-call clients are used)

**Rule:** if the next bug report says "provider error" and the log doesn't show the exact error code + attempt number, the logging is insufficient — add more before closing.

## A.4 What Must NOT Change

- The connection-test endpoint stays as-is (it is correct — it tests auth + reachability).
- The retry must **not** consume the move timer in a way that violates `TIME_BUDGET_AND_WARNINGS.md` — retries happen inside the move budget, and if the budget expires, the turn is skipped.
- A retry must **not** re-inject a warning into the AI's prompt (per `TIME_BUDGET_AND_WARNINGS.md` Part 4 — context is frozen).

## A.5 Interaction with Existing Fixes

- **Turn skip on timeout** still applies — a provider error that exhausts the move budget → turn skipped, not a win.
- **Dual histories:** a provider error is an **event** (`PROVIDER_ERROR`, `PROVIDER_RETRY`), never a chess move. Add these event types to `event_history.jsonl`.
- **Timeout notices:** the timed-out player's next prompt still includes the self-timeout notice (per `FULL_BOARD_AND_TIMEOUT_CONTEXT.md`).

## A.6 Verification Checklist (add to `FINAL_VERIFICATION.md` → "Provider Reliability")

- [ ] Every provider call uses a **per-call isolated HTTP client** (verify `isolation_client_id` in logs)
- [ ] Cancelled/timed-out streams are closed in a `finally` block (no `CLOSE_WAIT` pile-up)
- [ ] Idle connections are evicted on a 30 s timer
- [ ] Transient errors (`econnreset`, `invalid response body`, `remote protocol error`, `no choices`, `5xx`) are retried up to 3 attempts with 0.5 s → 1 s backoff
- [ ] 4xx errors (401/403/400/422) are **not** retried — fail fast
- [ ] A 200-with-error-body is parsed as an API error, not as "no choices"
- [ ] A 200-with-no-choices-no-error is retryable
- [ ] Stream idle timeout is ≥ 300 s; `: OPENROUTER PROCESSING` keepalives count as liveness
- [ ] Mid-stream error chunk ends the stream as a retryable error, never as success
- [ ] `Retry-After` header is honored on 402/429
- [ ] Every provider call is wrapped in `asyncio.wait_for(timeout=move_time_seconds)` — a hung call is cut off at the move deadline, never stuck on "provider error"
- [ ] `logs/provider_calls.jsonl` records attempt number, HTTP status, error code, error message, elapsed ms, retry delay, outcome
- [ ] **Reproduce the bug:** start a game with a model that previously errored. Play 30 moves. Confirm: no "model provider error" toast, no stuck state, no manual Retry required
- [ ] **Simulate each of the 5 root causes** (inject a stale connection, a 200-with-error, a mid-stream error chunk, an abandoned stream, an idle stream) → each recovers automatically

## A.7 Implementation Checklist — Part A

1. [ ] Add per-call isolated HTTP client (A.3.1)
2. [ ] Add 30 s idle-connection eviction (A.3.2)
3. [ ] Add `with_transient_retry` wrapper around the full request (A.3.3)
4. [ ] Parse 200-with-error-body and 200-with-no-choices (A.3.3)
5. [ ] Cap SDK retries; honor `Retry-After` (A.3.3)
6. [ ] Raise stream idle timeout to 300 s; treat keepalives as liveness (A.3.4)
7. [ ] Handle mid-stream error chunks (A.3.4)
8. [ ] Ensure every provider call has `asyncio.wait_for(timeout=move_time_seconds)` (A.3.5)
9. [ ] Add `logs/provider_calls.jsonl` diagnostic logging (A.3.6)
10. [ ] Add `PROVIDER_ERROR` / `PROVIDER_RETRY` event types to `event_history.jsonl` (A.5)
11. [ ] Run the Part A.6 verification checklist
12. [ ] Write `progress/PROVIDER_FIX.md` with before/after evidence

---

# PART B — REDESIGN THE WHOLE WEBSITE SHELL TO PREMIUM (Modeled on chess.com/play)

## B.1 The Brief (as clarified by user)

> *The website still looks "whitish, green, something like that" — it doesn't feel premium. I'm giving you chess.com/play as the reference — that looks premium to me. Redesign the **whole website**: every screen, panel, control, modal, toast. **Do NOT change the chessboard** — the board and pieces look good; keep them. Maybe lightly refine the board frame, but the board itself stays.*

**Constraints:**
- **Redesign the entire shell** — Setup, Game view chrome, Spectate, History/Review, modals, toasts, top nav, every component
- **Do NOT change the chessboard** — squares `#F0D9B5` / `#B58863`, pieces, board rendering stay exactly as they are
- **No more "whitish green"** — the current warm-stone/sage direction failed the user's premium test
- **Must feel premium** — intentional, layered, high-craft, like chess.com/play
- **Not pure white, not pure black, not dark-mode-only** — balanced, refined
- **Must remain a static `index.html`** — clickable to open, hostable on GitHub Pages, no build step
- **Must remain fast** — CSS-only backgrounds, no heavy images
- **Must remain accessible** — WCAG AA, keyboard navigable, visible focus rings

## B.2 What "Premium" Means (the design principles — read these, don't skip)

Premium is **not** one color. It is the **sum of many small decisions**. Every one of these must be true:

1. **Depth through layering, not flatness.** Every surface sits on another surface — background → card → nested card → input. Each layer has a subtle shadow and a hairline border. Nothing is one flat rectangle on one flat background.
2. **Restrained palette.** 2–3 neutrals + 1 accent + 1 secondary accent. No rainbow. No neon. No "green because chess." The accent is used **sparingly** — primary CTA, active tab, focus ring, selected state. Everything else is neutral.
3. **Typography does the heavy lifting.** One geometric sans for UI, one mono for moves/timers/FEN. Clear hierarchy (display / h1 / h2 / body / caption). Generous line-height. Tabular numerals for clocks.
4. **Generous whitespace.** Cards breathe. Sections are separated by 40–64 px. No cramped forms.
5. **Micro-interactions.** Hover lifts 2 px + shadow deepens. Press scales 0.98. Focus ring is a soft accent glow, never `outline: none`. Transitions 120–200 ms, ease-out.
6. **One hero per screen.** The chessboard on the Game screen; the Hero on Setup; the game grid on Spectate. Everything else recedes.
7. **Consistent radii.** Cards 16–20 px, inputs 10 px, buttons 10 px, badges full-pill. No mixed 4 px / 12 px / 24 px chaos.
8. **No default browser UI.** Every input, select, radio, checkbox, scrollbar is custom-styled.
9. **Motion is confident, not bouncy.** Ease-out, no spring overshoot, no wobbly animations.
10. **The board is the only saturated thing.** The shell is neutral; the board carries the color.

> **Reference vibe:** chess.com/play's **structure and polish** — the dark/navy game surface, the crisp player bars with large clocks, the right-hand move-list panel, the clear visual hierarchy — **but** the user does not want a straight clone and does not want a dark-only app. Use chess.com as the *craft benchmark*, not the *palette*.

## B.3 Design Direction — "Midnight Slate + Warm Brass" (recommended)

This is the direction that reads as **premium, chess-native, and not white/green**. It uses a **deep cool-neutral game surface** with **warm brass accents** — the pairing is classic (think a private club: dark wood + brass fittings) and pairs beautifully with the wooden board.

### B.3.1 Color tokens (define in `web/static/css/tokens.css`)

```css
:root {
  /* Canvas — deep cool slate, NOT pure black */
  --canvas-0:   #12151C;      /* deepest, page background */
  --canvas-1:   #171B24;      /* raised page areas */
  --canvas-2:   #1D2230;      /* nested surfaces */

  /* Surfaces — layered, each slightly lighter */
  --surface-1:  #1F2433;      /* cards */
  --surface-2:  #262C3E;      /* raised cards, modals */
  --surface-3:  #2E3549;      /* inputs (brighter than panels) */
  --surface-4:  #3A4258;      /* hover states */

  /* Borders — hairlines, barely visible */
  --border-subtle:   rgba(255, 255, 255, 0.06);
  --border-default:  rgba(255, 255, 255, 0.12);
  --border-strong:   rgba(255, 255, 255, 0.22);

  /* Text — soft white, never pure white */
  --text-primary:    #F0F2F7;
  --text-secondary:  #A8B0C2;
  --text-muted:      #6E768A;
  --text-inverse:    #12151C;

  /* Accent — warm brass, used sparingly */
  --accent:          #C9A45C;   /* primary CTA, active tab */
  --accent-hover:    #D9B56C;
  --accent-subtle:   rgba(201, 164, 92, 0.14);
  --accent-border:   rgba(201, 164, 92, 0.45);

  /* Secondary accent — cool blue for info/links */
  --info:            #6B9BD1;
  --info-subtle:     rgba(107, 155, 209, 0.14);

  /* Status */
  --success:         #4CAF7A;
  --warning:         #D9A441;
  --danger:          #E05C5C;
  --danger-subtle:   rgba(224, 92, 92, 0.14);

  /* Board — UNCHANGED, do not touch */
  --board-light:     #F0D9B5;
  --board-dark:      #B58863;

  /* Focus */
  --focus-ring:      rgba(201, 164, 92, 0.55);

  /* Elevation — soft, layered, dark-appropriate */
  --elevation-1:  0 1px 2px rgba(0,0,0,0.35), 0 2px 6px rgba(0,0,0,0.25);
  --elevation-2:  0 2px 4px rgba(0,0,0,0.40), 0 6px 16px rgba(0,0,0,0.30);
  --elevation-3:  0 4px 8px rgba(0,0,0,0.45), 0 12px 32px rgba(0,0,0,0.35);
  --elevation-4:  0 8px 16px rgba(0,0,0,0.50), 0 20px 48px rgba(0,0,0,0.40);
}
```

**Why this direction:**
- **Deep cool slate** reads as "premium tool" (think Linear, Arc, Raycast) — not white, not black, not green
- **Warm brass** accent is chess-native (wood + brass) and used sparingly so it feels like a *jewel*, not a theme
- **Layered surfaces** (`surface-1` → `surface-2` → `surface-3`) create depth without heavy imagery
- **The wooden board** (`#F0D9B5` / `#B58863`) sits in this dark shell as the **only warm/saturated element** — it becomes the hero instantly
- **Status colors** are muted, not neon — warnings feel serious, not arcade

### B.3.2 Global background recipe (CSS-only, 3 layers)

```css
html, body {
  background-color: var(--canvas-0);
  background-image:
    /* 1. Top-center cool glow — subtle, like a ceiling light */
    radial-gradient(1200px 600px at 50% -10%, rgba(107, 155, 209, 0.10), transparent 60%),
    /* 2. Fine dot-grid texture — felt, not seen */
    radial-gradient(rgba(255, 255, 255, 0.025) 1px, transparent 1px),
    /* 3. Base vertical gradient */
    linear-gradient(180deg, var(--canvas-0) 0%, var(--canvas-1) 100%);
  background-size: 100% 100%, 22px 22px, 100% 100%;
  background-repeat: no-repeat, repeat, no-repeat;
  background-attachment: fixed;
  color: var(--text-primary);
  font-family: var(--font-sans);
  min-height: 100vh;
}
```

### B.3.3 Typography tokens

```css
--font-sans: 'Inter', 'SF Pro Text', system-ui, -apple-system, 'Segoe UI', sans-serif;
--font-mono: 'JetBrains Mono', 'SF Mono', 'Consolas', monospace;

--text-display:  32px / 40px / 700;   /* page hero */
--text-h1:       24px / 32px / 600;   /* screen titles */
--text-h2:       18px / 26px / 600;   /* section headings */
--text-h3:       15px / 22px / 600;   /* card titles */
--text-body:     14px / 22px / 400;   /* default */
--text-small:    13px / 20px / 400;   /* secondary */
--text-caption:  12px / 16px / 500;   /* labels, badges */
--text-mono:     13px / 20px / 400;   /* FEN, moves, codes */
```

`font-variant-numeric: tabular-nums` on every timer, move number, and material count.

## B.4 Screen-by-Screen Redesign

### B.4.1 Top navigation (sticky, 56 px)

- `rgba(18, 21, 28, 0.85)` background + `backdrop-filter: blur(16px)` + `border-bottom: 1px solid var(--border-subtle)`
- Left: brass logo mark + wordmark "ChessAgent"
- Center: nav links — **Play · Spectate · History · Settings** — active state = `--accent` text + 2 px underline
- Right: status pill ("Idle" / "AI thinking…") with a pulsing dot when active

### B.4.2 Setup / Home screen (the first thing the user sees)

**Layout (desktop, 2-column grid, max-width 1360 px):**

- **Hero** (full-width, centered, `--space-16` vertical padding):
  - `--text-display` title "ChessAgent"
  - `--text-secondary` subtitle: *"Pit AI models against each other. Evaluate. Spectate."*
  - Two buttons: **Start a Game** (brass fill, `--text-inverse` text) + **Spectate** (ghost, `--border-default` border)
- **Left column — Game Mode card**:
  - Three **radio cards** (custom, not browser radios): AI vs AI · Human vs AI · Human vs Human
  - Each card: `--surface-1`, `--radius-lg`, `--space-4` padding, selected = `--accent-subtle` fill + `--accent-border` border + filled brass dot
- **Left column — Time Control card**:
  - Four radio cards (Unlimited/Unlimited · Unlimited/Limited · Limited/Unlimited · Limited/Limited)
  - Inline inputs for total minutes + move seconds (only shown when relevant)
- **Right column — two Player cards** (White + Black):
  - Identity bar at top (brass for White, muted blue for Black)
  - Fields: Backend select · API key (masked) · Base URL · Model select · Reasoning effort select · Colab link
  - Each field: `--surface-3` input, `--border-default`, `--radius-md`, `--focus-ring` on focus
- **Right column — Options card**:
  - Custom **toggles** (not checkboxes): AI comments · Thinking view · Post-game review · Previous-match context · Undo (human) · Time warnings
- **Primary CTA**: full-width on mobile, right-aligned on desktop — brass fill, `--elevation-2`, hover → `--accent-hover`, active → `scale(0.98)`

**Do NOT:** leave it as a boring single-column form. The two-column grid with radio cards + player cards is what makes it feel like a real product.

### B.4.3 Game view chrome (the board is unchanged — only the chrome)

**Layout (desktop, 3-zone):**

```
┌─ Top nav ────────────────────────────────────────────────┐
│                                                          │
│  ┌─ Black player bar ─────┐   ┌─ Move history panel ──┐ │
│  │ ● mistral · Reasoning: High│  │ 1. e4 e5             │ │
│  │ ⏱ 01:23   ⏳ 3 timeouts   │  │ 2. Nf3 Nc6           │ │
│  │ [Swap] [Open Think]       │  │ ... (scrollable)     │ │
│  └───────────────────────────┘  └──────────────────────┘ │
│                                                          │
│  ┌────────────────────────────────────────────────────┐  │
│  │                                                    │  │
│  │              CHESSBOARD (unchanged)                │  │
│  │                                                    │  │
│  └────────────────────────────────────────────────────┘  │
│                                                          │
│  ┌─ White player bar ─────┐   ┌─ Comment strip ───────┐ │
│  │ ● mimo-v2.6 · Reasoning: Auto│ │ ● White: "nice move" │ │
│  │ ⏱ 00:58   ⏳ 0 timeouts   │  │ ● Black: "my bad"    │ │
│  │ [Swap] [Open Think]       │  └──────────────────────┘ │
│  └───────────────────────────┘                           │
└──────────────────────────────────────────────────────────┘
```

**Key redesign rules:**
- **Player bars** are horizontal cards (`--surface-1`, `--elevation-2`, `--radius-lg`) — not just text. Name in sans, clock in **large mono tabular-nums**, timeout count as a muted chip. Action buttons are ghost.
- **Active player bar** gets `--elevation-3` + a 2 px `--accent-border` ring; inactive is `--elevation-1` + `--text-muted`.
- **Clock states:** normal → `--text-primary`; `< 30s` → `--warning`; `< 10s` → `--danger` + subtle pulse. Large (28–32 px) — it's the most-watched element.
- **Move history panel**: `--surface-1`, mono moves, zebra rows at 2% contrast, last move highlighted with `--accent-subtle` background.
- **Comment strip**: bubbles with `--surface-2` background, hairline border, fade-in on new comment.
- **Comment box (human only)**: `--surface-3` input + brass send button + "3/10 words" counter.
- **"Open Think" drawer**: slides in from the right, `--surface-2`, mono streaming text, brass "live" dot.
- **Swap modal**: `--surface-2`, `--elevation-4`, same field styles as setup.
- **Board frame**: lightly refine — add a `--border-strong` 1 px frame + `--elevation-3` shadow around the board container + `--radius-lg`. **Do not touch the squares or pieces.**

### B.4.4 Spectate dashboard

- 2-column grid of game cards (`--surface-1`, `--elevation-2`, `--radius-lg`)
- Each card: players (name + model), status pill, last move, optional mini-board thumbnail
- Completed games: result badge (brass for win, muted for draw) + "View review" ghost button
- Empty state: CSS-drawn illustration + "No games yet — start one from Setup"

### B.4.5 History / Review screen

- List of past matches: rows with date, players, result, duration, key-mistake count, "View" ghost button
- Detail view: final board (read-only), move list, both reviews in side-by-side `--surface-1` cards, comment timeline
- Export: "Copy PGN" / "Download JSON" ghost buttons

### B.4.6 Modals & toasts

- **Modal:** backdrop `rgba(0,0,0,0.55)` + `blur(4px)`; card `--surface-2`, `--radius-xl`, `--elevation-4`, `--space-8` padding, max-width 520 px; header title + ghost close; footer right-aligned actions.
- **Toast:** fixed bottom-right, `--surface-2`, `--elevation-3`, `--radius-md`, left 3 px accent bar by type (brass/success/warning/danger), auto-dismiss 4 s.

## B.5 Component Specs (every one uses tokens)

| Component | Spec |
|---|---|
| **Primary button** | `--accent` fill, `--text-inverse` text, `--radius-md`, `--space-2 --space-4`, weight 600. Hover `--accent-hover`; active `scale(0.98)`; focus `--focus-ring` 2 px offset. |
| **Secondary button** | `--surface-1` fill, `--border-default`, `--text-primary`. Hover `--surface-4`. |
| **Ghost button** | transparent, `--text-secondary`. Hover `--surface-1`. |
| **Danger button** | `--danger` fill, `--text-inverse`. |
| **Input / select** | 36 px height, `--surface-3`, `--border-default`, `--radius-md`, `--space-2 --space-3` padding. Focus `--accent-border` + `--focus-ring` 3 px. Placeholder `--text-muted`. Error `--danger` + caption. |
| **Toggle** | 36×20 track, `--radius-full`, off `--border-default`, on `--accent`; 16 px white thumb with `--elevation-1`. |
| **Radio card** | full-width, `--surface-1`, `--radius-md`, `--space-4` padding. Selected: `--accent-subtle` + `--accent-border` + filled dot. |
| **Card** | `--surface-1`, `--radius-lg`, `--elevation-2`, 1 px `--border-subtle`, `--space-6` padding. |
| **Badge** | `--radius-full`, `--text-caption`, `--space-1 --space-2`. Variants: neutral / accent / success / warning / danger. |
| **Tab** | underline style — active 2 px `--accent` bottom border, inactive `--text-secondary`. |
| **Tooltip** | `--surface-2`, `--elevation-3`, `--radius-sm`, `--text-caption`, 400 ms delay. |

## B.6 States (every component must define these)

Default · Hover · Focus-visible (`--focus-ring`, never `outline: none`) · Active · Disabled (opacity 0.5, `cursor: not-allowed`) · Loading (brass spinner or skeleton shimmer) · Error (`--danger` border + caption) · Empty (muted message + CSS illustration) · Selected (`--accent-subtle` + `--accent-border`).

## B.7 Motion

- Page fade 150 ms · card hover 120 ms elevation + border · button press 80 ms `scale(0.98)` · modal open backdrop 150 ms + card 200 ms fade+8 px up · toast slide-in from right 200 ms · comment bubble fade+slide-up 200 ms · timer pulse 1 s subtle when in warning state.
- `@media (prefers-reduced-motion: reduce)` disables all transitions except opacity fades.

## B.8 Accessibility & Performance

- WCAG AA: 4.5:1 body text, 3:1 large text/UI. Verify **every** text pair programmatically → `progress/CONTRAST_AUDIT.md`.
- Focus-visible ring on every interactive element. Keyboard nav for every control. ARIA labels on icon buttons; live regions on timers and toasts. Color never the only signal (pair with icon/text).
- No build step to open `index.html`. No external image requests for the background (CSS only). System font stack fallback. Total CSS ≤ 70 KB uncompressed. No JS framework required for the setup screen.

## B.9 Things to Avoid

- ❌ Pure white page background
- ❌ Pure black page background
- ❌ Dark-mode-only shell if the user wanted balanced (this direction *is* dark — but it's a **designed dark**, not a lazy `#121212` swap; it has layered surfaces, brass accents, and a warm wooden board as the hero)
- ❌ "Whitish green" / sage / warm-stone — **this direction explicitly replaces those**
- ❌ Neon / glow-heavy "gamer" aesthetics
- ❌ Default browser inputs, selects, radios, checkboxes
- ❌ Flat single-color background
- ❌ Changing the chessboard squares or pieces
- ❌ Heavy background images
- ❌ `outline: none` without a replacement focus ring

## B.10 What About a Light Variant?

The user said "not necessarily dark." The **recommended default is the Midnight Slate direction** (it reads as premium and pairs with the wooden board). **Optional:** provide a `prefers-color-scheme: light` variant using a warm parchment palette (`#F4F0E8` canvas, `#FBF8F2` surfaces, `#2A2620` text, same brass accent) — **only if it is fully polished**, not a lazy inversion. If not building the light variant, add a comment explaining that the app is intentionally a single premium theme.

## B.11 Visual QA Checklist (run after implementing)

- [ ] Page background is **not** the old "whitish green" — it is the new deep slate with 3 CSS layers
- [ ] Cards float above the canvas (`--surface-1` + `--elevation-2` + hairline border)
- [ ] Inputs are visibly brighter than panels (`--surface-3`)
- [ ] Radio cards are custom-styled, selected state uses brass
- [ ] Primary CTA is unmistakable (brass fill)
- [ ] Player bars have identity color, large mono clock, timeout chip, ghost actions
- [ ] Active player bar has elevation + brass ring; inactive is muted
- [ ] Move history is scrollable, zebra, last move highlighted
- [ ] Comment strip animates on new comment
- [ ] "Open Think" drawer slides in, streams, has live dot
- [ ] Swap modal uses `--surface-2` + `--elevation-4`
- [ ] Toasts stack bottom-right, left accent bar, auto-dismiss
- [ ] Every interactive element has a visible focus-visible ring
- [ ] All component states styled (Part B.6)
- [ ] Reduced-motion disables transitions
- [ ] WCAG AA verified → `progress/CONTRAST_AUDIT.md`
- [ ] Screenshots at 1440 / 1920 / 768 px → `progress/screenshots/`
- [ ] **Chessboard unchanged** — squares `#F0D9B5` / `#B58863`, pieces unchanged
- [ ] `index.html` opens directly in a browser with zero build step
- [ ] The overall impression is **"premium"** — compare side-by-side with chess.com/play: same level of craft, different (non-green, non-white) palette

## B.12 Implementation Checklist — Part B

1. [ ] Create `web/static/css/tokens.css` with the Midnight Slate + Warm Brass tokens (B.3)
2. [ ] Create `web/static/css/base.css` — reset, typography, background recipe, layout container
3. [ ] Create `web/static/css/components.css` — buttons, inputs, selects, toggles, radio cards, cards, badges, tabs, modals, toasts, tooltips
4. [ ] Create `web/static/css/screens.css` — Setup, Game chrome, Spectate, History layouts
5. [ ] Rebuild Setup screen markup (B.4.2) — keep existing JS bindings, restructure markup + classes
6. [ ] Restyle Game view chrome (B.4.3) — player bars, move history, comments, think drawer, swap modal — **do not touch board rendering**
7. [ ] Lightly refine board frame (B.4.3) — border + shadow + radius only
8. [ ] Rebuild Spectate (B.4.4) and History/Review (B.4.5) screens
9. [ ] Implement all component states (B.6) and motion (B.7)
10. [ ] Run contrast audit (B.8) → `progress/CONTRAST_AUDIT.md`
11. [ ] Run visual QA checklist (B.11) → `progress/VISUAL_QA.md`
12. [ ] Capture screenshots → `progress/screenshots/`
13. [ ] Verify `index.html` opens directly with no build step
14. [ ] Re-run `FINAL_VERIFICATION.md`
15. [ ] Only then re-ask for GitHub upload permission

---

## ONE-LINE SUMMARY

> **Part A:** fix the mid-game "provider error" by isolating the HTTP client per call, evicting idle connections, retrying the whole request on transient transport errors (including 200-with-error-body and 200-with-no-choices), raising the stream idle timeout to 300 s, closing abandoned streams, and wrapping every call in the move-time deadline — with full diagnostic logging. **Part B:** redesign the entire website shell (not the board) to a premium "Midnight Slate + Warm Brass" theme modeled on chess.com/play's craft — layered surfaces, large mono clocks, custom radio cards/toggles/inputs, a sliding "Open Think" drawer, subtle motion, WCAG AA contrast — and keep the chessboard (`#F0D9B5` / `#B58863`) exactly as it is as the sole warm hero.
