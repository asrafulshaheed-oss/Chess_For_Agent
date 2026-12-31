# `double check everything before final and then ask.txt` — Final Delivery & Extended Features Specification

> **File Purpose:** This file defines the **final delivery checklist** and the **extended feature set** that must be implemented before the project is considered complete. No task is "done" until every requirement here is verified, and no upload happens without explicit user permission.

---

## PART 1 — FINAL VERIFICATION GATE (Do This First, Before Anything Else)

Before declaring the project final, the agent MUST run a complete verification pass and produce `progress/FINAL_VERIFICATION.md` containing the results of every check below. **Do not proceed to upload until every box is checked.**

### 1.1 Code Quality Audit
- [ ] No `await` without `asyncio.wait_for()` (per Rule.md §3.2)
- [ ] No bare `except:` clauses
- [ ] No silent failures (every error logged)
- [ ] No hardcoded paths outside the project directory
- [ ] No infinite retry loops (circuit breaker in place — Rule.md §3.4)
- [ ] Every external call (HTTP, model, subprocess) has a timeout + log + retry
- [ ] Locks are not held across `await` or slow I/O
- [ ] All background tasks have a cancel path and `try/finally` cleanup
- [ ] Type hints on all public functions; docstrings present
- [ ] `ruff`/`flake8` clean (or documented exceptions)

### 1.2 Functional Audit
- [ ] All 4 time control modes work end-to-end
- [ ] Time warnings fire at correct thresholds
- [ ] Mid-game time changes notify both AI + human
- [ ] Illegal moves rejected + retry prompt sent
- [ ] Forfeit after max retries (3)
- [ ] Human undo works in Human vs AI; AI undo never works
- [ ] All AI backends connect: Ollama, LM Studio, Colab, OpenRouter, TokenHarbor
- [ ] Reasoning effort auto-detected + selectable
- [ ] Browser opens automatically on launch

### 1.3 Anti-Cheat Audit
- [ ] AI cannot read/modify game code
- [ ] AI cannot alter board state directly
- [ ] AI cannot change rules
- [ ] Sandbox blocks file-system and code-execution access
- [ ] Every move validated before acceptance

### 1.4 Failure-Path Audit (simulate each)
- [ ] Kill AI server mid-move → graceful forfeit, logged
- [ ] Disconnect WebSocket → reconnect or forfeit, logged
- [ ] Feed illegal move → rejected, retry, logged
- [ ] Feed malformed JSON → rejected, logged
- [ ] Kill main process → restart → resumes from `logs/game_state.json`
- [ ] Model hangs silently → timeout fires, logged, retried

### 1.5 Resume Audit
- [ ] Fresh agent with only the project directory can:
  - [ ] Read newest `progress/` file → understand state
  - [ ] Restore game from `logs/game_state.json`
  - [ ] Restore adapters/settings from `logs/session.json`
  - [ ] Continue from the exact next step

### 1.6 Cross-Platform Audit
- [ ] Works on Kali Linux (primary target)
- [ ] No distro-specific hardcoding (no `/usr/bin/python3`, no systemd assumption)
- [ ] Headless fallback prints URL if browser cannot open
- [ ] `pathlib.Path` used everywhere

### 1.7 Final Bug Sweep
- [ ] Re-read every source file once more
- [ ] Check for off-by-one errors, race conditions, resource leaks
- [ ] Run full test suite → all green
- [ ] Manually play one complete AI vs AI game and one Human vs AI game

**If any box is unchecked → fix, re-verify, update `FINAL_VERIFICATION.md`.**

---

## PART 2 — GITHUB UPLOAD PERMISSION PROTOCOL

**NEVER upload or update a GitHub repo without explicit user permission.**

### Before asking, prepare:
1. `progress/FINAL_VERIFICATION.md` — all checks green
2. `progress/UPLOAD_PLAN.md` containing:
   - Target repos: `asrafulshaheed-oss/Chess_For_Agent` and `boss-defender/Chess_For_Agent` (or exact existing repo names)
   - Action per repo: **create** (if new) or **update** (if exists) — state which
   - Files that will be uploaded (full tree)
   - Files that will NOT be uploaded (e.g., `Help_Source/`, `tmp/`, `cache/`, `logs/`, `progress/`) — with `.gitignore` contents shown
   - Commit message draft
   - Any secrets/API keys being excluded (confirm none are uploaded)
   - `index.html` present at repo root (required — see Part 3)

### Then ask the user, in this exact format:
```
────────────────────────────────────────────────────
UPLOAD PERMISSION REQUIRED

Repos to update:
  1. asrafulshaheed-oss/<repo>  →  [create / update]
  2. boss-defender/<repo>       →  [create / update]

Branch: main
Commit message: <draft>
Files changed: <count> (see progress/UPLOAD_PLAN.md)

Secrets check: ✅ no API keys in upload
index.html at root: ✅
.gitignore covers Help_Source/, tmp/, cache/, logs/, progress/: ✅

Reply "yes" to upload, "no" to hold, or "edit" to adjust.
────────────────────────────────────────────────────
```

**Wait for explicit "yes". Do not auto-upload. Do not push to any other repo.**

### After upload:
- [ ] Confirm both repos updated (log commit SHA of each)
- [ ] Verify `index.html` renders on GitHub Pages / raw view
- [ ] Write `progress/UPLOAD_COMPLETE.md` with commit SHAs + timestamps

---

## PART 3 — `index.html` AT PROJECT ROOT (Required Deliverable)

**`index.html` MUST live at:**
```
~/Shared/All-Projects/Github_Projects/Series-C/Chess_For_Agent/index.html
```

### Requirements:
- **Clickable to open** — double-click opens the app in browser (either standalone with embedded JS, or launches local server via a small bootstrap, or redirects to localhost if server running)
- **Hostable on GitHub Pages** — must work as a static entry point (relative paths only, no absolute `file://` or `/home/...` paths)
- **Works as the game's web view** — contains the full UI shell
- **Self-contained where possible** — inline critical CSS/JS or use relative `./web/static/...` paths; no CDN dependency for core functionality (CDN allowed for optional enhancements with graceful fallback)

### Input Boxes Required in the Web View:

| Input | Type | Notes |
|---|---|---|
| **Reasoning effort** | Dropdown / select | Auto-populated per model; user can override |
| **API key** | Password field | Masked, never logged |
| **Base URL** | Text field | e.g., `http://localhost:11434`, `https://openrouter.ai/api/v1` |
| **Local model** | Text field / dropdown | e.g., `llama3`, `mistral` |
| **Google Colab link** | Text field | Paste ngrok/Cloudflare URL from Colab-Crush |
| **Options / features** | Checkboxes / toggles | See table below — all selectable |

### Selectable Options / Features:
- [ ] Enable AI comments
- [ ] Enable thinking view (real-time reasoning)
- [ ] Enable post-game review
- [ ] Enable previous-match context
- [ ] Enable undo (human only — auto-disabled in AI vs AI)
- [ ] Enable time warnings
- [ ] Enable animations
- [ ] Sound on/off (if implemented)

### UI Layout Sketch:
```
┌──────────────────────────────────────────────────────────────┐
│  CHESSAGENT — Agentic AI Chess Arena                         │
├──────────────────────────────────────────────────────────────┤
│  ┌─── WHITE PLAYER ─────────────┐  ┌─── BLACK PLAYER ──────┐ │
│  │ Backend: [API/Local/Colab ▼] │  │ Backend: [API/Local…▼]│ │
│  │ API key: [••••••••]          │  │ API key: [••••••••]    │ │
│  │ Base URL: [http://…]         │  │ Base URL: [http://…]   │ │
│  │ Local model: [llama3 ▼]      │  │ Local model: [mistral▼]│ │
│  │ Colab link: [https://…]      │  │ Colab link: [https://…]│ │
│  │ Reasoning: [Auto ▼]          │  │ Reasoning: [Auto ▼]    │ │
│  └──────────────────────────────┘  └────────────────────────┘ │
│                                                              │
│  TIME:  ○ Unl/Unl ○ Unl/Ltd ○ Ltd/Unl ○ Ltd/Ltd              │
│  Total: [__] min  Move: [__] sec                             │
│                                                              │
│  OPTIONS: ☑ AI comments ☑ Thinking view ☑ Post-game review   │
│           ☑ Prev-match context ☑ Undo (human) ☑ Warnings     │
│                                                              │
│                        [ START GAME ]                        │
└──────────────────────────────────────────────────────────────┘
```

---

## PART 4 — ANIMATIONS

### 4.1 Win / Loss / Draw Animations
Triggered on game end. Must be **smooth, premium, non-jarring**:

- **Win:** Confetti burst or celebratory shimmer + "WHITE WINS" / "BLACK WINS" banner with subtle scale-in
- **Loss:** Muted fade-in banner "WHITE WINS — YOU LOST" (for human perspective)
- **Draw:** Neutral banner "DRAW — [reason: stalemate / insufficient material / 50-move / agreement / total-time-tiebreak]" with soft pulse
- Duration: 2–3 seconds, then settle into a persistent result panel (no flicker, no re-trigger)
- Must not block the UI — user can still click "Review" / "Rematch"

### 4.2 Comment Animations
- Comment bubbles fade in near the commenting player's info box
- Smooth slide-up + opacity transition (200–300 ms)
- Auto-dismiss after 8–10 s OR keep last 3 visible in a comment strip
- Never overlap the chessboard or block the board

### 4.3 Thinking Indicator Animation
- Subtle pulsing dot / shimmer next to the thinking player's name
- "Open Think" button toggles a side panel showing real-time streamed reasoning

---

## PART 5 — TIME TRACKING (ALL Modes)

Even in **Unlimited / Unlimited** mode, track and display elapsed time.

### Requirements:
- **Total elapsed time** shown in the header, ticking every second: `Elapsed: 00:14:32`
- **Per-move elapsed time** shown for the active player: `White thinking… 00:42`
- In **limited** modes, also show **remaining** time (counts down, color-coded: green → yellow → red)
- In **unlimited** modes, show **elapsed** only (counts up)
- Time keeps ticking through the entire game including think time and comment time
- Persisted to `logs/game_state.json` so resume restores the clock

### Display format:
```
Mode: Unlimited/Unlimited  →  Total elapsed: 00:14:32 | White move: 00:42
Mode: Unlimited/Limited(60s) → Total elapsed: 00:14:32 | White remaining: 00:18 ⚠️
```

---

## PART 6 — "OPEN THINK" — Real-Time Reasoning Viewer

When a model is thinking, show a button:

```
[ 👁 Open Think ]   ← enabled only while model is generating
```

### Behavior:
- Clicking opens a **side panel** (right side, collapsible)
- Panel streams the model's raw reasoning tokens in real time (via streaming API response)
- Shows: model name, reasoning effort level, tokens received so far, elapsed time
- If backend does not support streaming → show "Thinking… (streaming not supported by this backend)" + spinner
- Panel does **not** pause the game timer — thinking time still counts
- Panel is read-only — human cannot edit or send content from it
- Close button collapses it; re-open resumes live view
- Reasoning is also **persisted** to `logs/model_calls/` for post-game review

**Security note:** The thinking panel shows *what the model outputs* — it does NOT expose internal game code or let the model see anything it shouldn't. Per Rule.md §3.5, raw request/response is logged for forensics.

---

## PART 7 — MID-GAME SWAP (API Key / Model / Backend)

**The user MUST be able to change any of the following mid-game, for either player:**

- API key (rotate to a new key)
- Model name (swap `llama3` → `mistral`, or GPT-4o → Claude, etc.)
- Backend type (API ↔ Local ↔ Colab — **any direction**)
- Base URL
- Reasoning effort level
- Colab link

### Behavior:
- UI: a "Swap" button on each player's info box (available at any time during game)
- Opening it shows the same input fields as setup for that player
- On confirm:
  1. Validate the new config (health-check the new endpoint — Rule.md §3.5)
  2. If valid → switch adapter for that player, log `PLAYER_SWAP` event with old+new config (API key redacted)
  3. Notify both players via prompt: "Your opponent's backend has changed" / "Your backend has been updated"
  4. If invalid → show error, keep old adapter, do not disrupt game
- **Current game state is preserved** — swap does not reset board, clocks, or move history
- Swap takes effect on the **next move** of that player
- Swap is logged in `logs/session.json` and in `progress/` file

### Reasoning effort mid-game change:
- Separate control (or part of swap panel): `Reasoning effort: [Auto ▼]` — changeable anytime
- On change → `adapter.set_reasoning_effort(new_level)` → log → notify player
- If new level unsupported → warn user, revert

---

## PART 8 — AI COMMENTS SYSTEM

### Rules:
- **Max 10 words per comment** — hard limit
- **Recommended: 2–4 words** (e.g., "nice move", "good game", "my bad", "you noob", "fool", "what you thinking babe", "longer time", "please give a quick move")
- **Optional** — AI or human may comment or stay silent; no obligation to comment or reply
- **AI is told** about the comment feature, the word limit, and that it's optional
- **AI sees opponent's comments** — every comment is injected into the opponent's next prompt context
- **Human sees AI comments** in a comment strip with the commenting player's name
- **Spectators (AI vs AI)** see all comments live
- Comments are **never** used to alter game state or rules — display-only

### UI:
- A **comment box** for the human player (if human is playing): `[ Say something (max 10 words)… ]` + Send
- A **comment strip** showing last 3 comments (name + text + timestamp)
- Smooth fade/slide animation on new comment (Part 4.2)
- Comments persisted to `logs/comments.json`

### Prompt injection for AI:
```
OPPONENT'S LAST COMMENT: "nice move" (3 words)

You MAY optionally add a short comment (max 10 words, 2–4 recommended)
after your move. It is completely optional. Examples: "nice move",
"good game", "my bad", "longer time". Do NOT exceed 10 words.

Respond with JSON:
{
  "move": "e2e4",
  "comment": "nice move"   // optional, ≤10 words, or null
}
```

### Validation:
- If comment > 10 words → truncate + log warning, or reject and ask for ≤10 words (agent's choice; must be consistent)
- Comment is stored, displayed, and injected into opponent context

---

## PART 9 — POST-GAME REVIEW

After the game ends (win/loss/draw), **each AI agent gives a final review**.

### Rules:
- **No word limit** — but **recommended 2–3 lines** (instruct the model accordingly)
- Both AI agents can acknowledge each other's review
- If AI vs Human → human sees the AI's review
- If AI vs AI → spectator sees both reviews, and each AI sees the other's
- Reviews are **not** used for scoring — narrative only
- Persisted to `logs/reviews/` and included in the **previous-match summary** (Part 10)

### Prompt injection for review:
```
The game is over. Result: [WHITE WINS / BLACK WINS / DRAW — reason].
You played as [WHITE/BLACK].

Give a final review (2–3 lines recommended, no hard word limit):
- What went well
- What went wrong
- One key lesson for next time

Your opponent's review (if available): "<opponent review>"
```

### Display:
- Reviews appear in the result panel
- AI vs AI: both reviews shown side by side; each AI's next-game prompt includes the opponent's review

---

## PART 10 — PREVIOUS-MATCH CONTEXT (Context-Aware AI)

Every new game begins with **full context of all previous matches** in this session/project.

### What is stored per match (in `logs/match_history.json`):
```json
{
  "match_id": "uuid",
  "timestamp": "...",
  "white": { "backend": "...", "model": "...", "reasoning": "..." },
  "black": { "backend": "...", "model": "...", "reasoning": "..." },
  "result": "WHITE_WINS | BLACK_WINS | DRAW",
  "reason": "checkmate | stalemate | timeout | resignation | ...",
  "moves": ["e2e4", "e7e5", "..."],
  "pgn": "[Event ...]...",
  "reviews": { "white": "...", "black": "..." },
  "comments": [ { "player": "white", "text": "nice move", "move": 3 }, ... ],
  "key_mistakes": [ { "player": "white", "move": 12, "note": "blunder: hung queen" } ],
  "duration_seconds": 1234
}
```

### Injection into every new game's first prompt:
```
PREVIOUS MATCHES SUMMARY (you MUST study this before playing):

Match 1: White (llama3) vs Black (mistral) — BLACK WINS (checkmate, 34 moves)
  White's review: "..."
  Black's review: "..."
  Key mistakes: White blundered knight on move 12; Black left king exposed on move 28

Match 2: ...

LESSONS: Learn from your past mistakes. Do not repeat them.
```

### Rules:
- Even after **100 rematches**, the full summary is visible to the AI
- The summary is **compact** — if history is huge, summarize oldest matches into 1-line entries (keep detail for recent 5 matches)
- Both AI agents see the same history (including their own past play)
- Human players also see a "Match History" panel
- AI is explicitly told: "You have seen these before. Improve on your previous mistakes."

---

## PART 11 — MODERN, PREMIUM VISUAL DESIGN

### 11.1 Chess Pieces
- **Modern, polished, beautiful** — vector SVG pieces (not pixelated bitmaps)
- Consider: Merida, Cburnett, or custom clean-line SVG set
- Smooth hover state, subtle drop shadow on active piece
- Consistent stroke weight, rounded terminals (modern feel)
- High contrast on both light and dark squares

### 11.2 Chessboard
- **Modern, polished, elegant**
- Use `Extra/ChessBoardImage.png` as the visual reference
- Subtle square borders, soft inner shadow on board frame
- Last-move highlight (soft accent glow), legal-move dots (small translucent circles), check indicator (red ring on king)
- Coordinates (a–h, 1–8) in a muted, clean font
- Board centered, responsive (scales on smaller screens)
- Animation: pieces slide smoothly between squares (150–250 ms ease-out); no teleporting

### 11.3 Overall UI
- Premium aesthetic — balanced (neither too dark nor too light)
- Consistent spacing, aligned panels, clear typography hierarchy
- No visual clutter; disabled states clearly distinguishable
- Consistent spacing, aligned panels, clear typography hierarchy
- No visual clutter; disabled states clearly distinguishable

---

## PART 12 — README.md (Beautiful, Professional, Premium)

### Requirements:
- **Use `<details>` heavily** to reduce visible text and let users jump to sections
- **Do NOT overuse `<details>`** — only where it genuinely helps (e.g., long setup instructions, API config tables, FAQ). Short sections stay visible.
- Structure:
  1. Hero: project name, one-line tagline, badges (Python version, license, status)
  2. Short intro (3–5 lines) — what it is, why it exists
  3. **Quick Start** (visible, not collapsed — this is what users need first)
  4. `<details>` Features (full list)
  5. `<details>` Installation (per-OS, per-backend)
  6. `<details>` AI Backends (Ollama, LM Studio, Colab, OpenRouter, TokenHarbor, custom)
  7. `<details>` Time Control Modes (table)
  8. `<details>` Anti-Cheat & Sandbox
  9. `<details>` AI Comments & Post-Game Review
  10. `<details>` Previous-Match Context
  11. `<details>` Mid-Game Swap
  12. `<details>` Architecture (diagram)
  13. `<details>` FAQ / Troubleshooting
  14. `<details>` Contributing
  15. License

- Include screenshots or the `ChessBoardImage.png` reference
- Clean markdown, consistent heading levels, no dead links
- Reflect **all** features in this file (comments, review, context, swap, thinking view, animations, etc.)

---

## PART 13 — UPLOAD PLAN CHECKLIST

Before asking permission (Part 2), confirm:

- [ ] `index.html` exists at project root
- [ ] `index.html` has all required input boxes (Part 3 table)
- [ ] `index.html` has all selectable options (Part 3 table)
- [ ] Win/loss/draw animations implemented (Part 4.1)
- [ ] Comment animations implemented (Part 4.2)
- [ ] Time tracking in all modes (Part 5)
- [ ] "Open Think" real-time reasoning viewer works (Part 6)
- [ ] Mid-game swap works — API/local/Colab, any direction (Part 7)
- [ ] Mid-game reasoning effort change works (Part 7)
- [ ] AI comments system implemented + word limit enforced (Part 8)
- [ ] Post-game review implemented (Part 9)
- [ ] Previous-match context implemented (Part 10)
- [ ] Modern polished pieces + board (Part 11)
- [ ] README.md premium with `<details>` (Part 12)
- [ ] `FINAL_VERIFICATION.md` all green (Part 1)
- [ ] `.gitignore` excludes `Help_Source/`, `tmp/`, `cache/`, `logs/`, `progress/`, secrets
- [ ] No API keys in any file being uploaded
- [ ] `UPLOAD_PLAN.md` written

**Only when every item is checked → ask user for upload permission (Part 2).**

---

*This file is binding. No upload without explicit user "yes". No feature listed here is optional unless explicitly marked as such.*