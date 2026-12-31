# `FULL_BOARD_AND_TIMEOUT_CONTEXT.md` — Board Visibility, Timeout Context & Dual-History Architecture

> **File Purpose:** Upgrade the AI context layer so every AI agent receives a **complete, authoritative board snapshot** on every turn, **unambiguous timeout notices**, and **two cleanly separated histories** — one for actual chess moves, one for game events. This prevents the AI from ever confusing a timeout/skip/swap with a chess move, and guarantees the board can never go stale or ambiguous.

---

## PART 1 — THE PROBLEM (as reported by user)

> *When watching AI vs AI, the agents only seem to know "my moves" and "opponent's moves." They don't clearly see the whole board — every piece's position, both colors. Even if they don't see like a human, they should be given the full board in coded form. Also, when the opponent times out and produces no move, the other agent must be told exactly why (timeout) and what the opponent's latest actual move was. And the timed-out agent must be told: "You ran out of time so your last move was skipped. Your previous latest move was X. Here is the full board. Now give your move."*

---

## PART 2 — FOUNDATIONAL ARCHITECTURE: TWO SEPARATE HISTORIES

> **Non-negotiable engineering requirement.** This is the backbone of the whole fix. Without it, timeouts and moves blur together, and the AI will hallucinate "moves" that never happened or miss that a turn was skipped.

### 2.1 The Two Histories

| History | Contains | Does NOT contain |
|---|---|---|
| **Chess History** (`history.chess`) | **Only** actual accepted legal moves, in order, each with: move number, side, UCI, SAN, FEN-before, FEN-after, timestamp, move-duration | Timeouts, skips, provider swaps, reasoning changes, comments, cancellations, retries |
| **Event History** (`history.events`) | Timeouts, skipped turns, illegal-move rejections, provider swaps, model swaps, reasoning-effort changes, API-key rotations, cancellations, resignations, game-start, game-end, total-time expiry, comments (separate stream), mid-game rule changes | Accepted chess moves (those live in Chess History) |

### 2.2 Data Shapes (authoritative)

**Chess History entry** (`logs/chess_history.jsonl` — append-only):
```json
{
  "seq": 14,
  "move_number": 8,
  "side": "white",
  "uci": "e2e4",
  "san": "e4",
  "fen_before": "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1",
  "fen_after":  "rnbqkbnr/pppppppp/8/8/4P3/8/PPPP1PPP/RNBQKBNR b KQkq e3 0 1",
  "duration_ms": 3421,
  "timestamp": "2026-…",
  "chain_hash": "sha256:…"
}
```

**Event History entry** (`logs/event_history.jsonl` — append-only):
```json
{
  "seq": 27,
  "event_type": "MOVE_TIMEOUT",
  "side": "black",
  "move_number": 8,
  "details": {
    "elapsed_ms": 60020,
    "limit_ms": 60000,
    "timeout_count_for_side": 3,
    "action": "TURN_SKIPPED",
    "board_fen_at_event": "rnbqkbnr/pppp1ppp/8/4p3/4P3/8/PPPP1PPP/RNBQKBNR w KQkq - 0 2"
  },
  "timestamp": "2026-…",
  "chain_hash": "sha256:…"
}
```

### 2.3 Event Types (enumerated — use these exact strings)

| `event_type` | When |
|---|---|
| `GAME_START` | New game begins |
| `MOVE_TIMEOUT` | Active player's move timer expires → turn skipped |
| `ILLEGAL_MOVE_REJECTED` | AI returned an illegal move; retry prompt sent |
| `TURN_SKIPPED` | Turn passed without a move (reason inside `details`) |
| `PROVIDER_SWAP` | Backend changed mid-game (API ↔ local ↔ Colab) |
| `MODEL_SWAP` | Model name changed mid-game |
| `API_KEY_ROTATED` | API key changed mid-game (key value redacted) |
| `REASONING_CHANGE` | Reasoning effort changed mid-game |
| `RULE_CHANGE` | Time control / other rule changed mid-game |
| `CANCELLATION` | A pending AI call was cancelled (timeout, user cancel, etc.) |
| `TOTAL_TIME_EXPIRED` | Mode 3 / Mode 4 total-time expiry (game ends) |
| `GAME_END` | Any terminal result (checkmate, stalemate, draw, total-time, resignation) |
| `COMMENT` | A player posted a comment (also shown in the comment strip) |
| `REVIEW_POSTED` | Post-game review submitted |
| `TAMPER_ALERT` | Audit chain mismatch (should never fire in normal play) |

### 2.4 Hard Rules for the Histories

- **Chess History is the ONLY source of truth for "what happened on the board."** The board object, FEN, ASCII, piece list, legal moves — all derive from this history (or equivalently, from the live board that this history produces). Never from Event History.
- **Event History is the ONLY source of truth for "what happened around the board."** Timeouts, skips, swaps, rule changes — all live here.
- **An event can NEVER insert a chess move.** A `MOVE_TIMEOUT` does not add an entry to Chess History. A `TURN_SKIPPED` does not change the board FEN.
- **A chess move can NEVER create an event** unless the event is about the move itself (e.g., `ILLEGAL_MOVE_REJECTED` before acceptance; after acceptance, the move is in Chess History only).
- **Both histories are append-only and hash-chained.** Any gap or mismatch → `TAMPER_ALERT` → halt (per the anti-cheat spec).
- **Move numbering:** Chess History's `move_number` and `seq` increment only on accepted moves. Event History has its own independent `seq`. A timeout does NOT consume a chess move number — the next accepted move keeps the same `move_number` the timed-out player would have had, now played by the other side? **No — see 2.5.**

### 2.5 Move-Number Semantics (be exact)

A chess `move_number` counts **full moves** (White + Black). If Black times out on move 8, the move number does **not** advance as "Black played." Instead:

- Chess History: Black's move 8 is **absent**. White's move 9 follows White's move 8. (Standard chess move numbering: `8. WhiteMove` is present, `8... BlackMove` is absent, then `9. WhiteMove`.)
- Event History records `MOVE_TIMEOUT` at `move_number: 8`, side `black`.
- The AI is told explicitly: *"Move 8 Black was skipped due to timeout. Move 9 White is now to move."* — so it never assumes a missing move exists.

**Alternative (only if the engine cannot represent missing half-moves):** assign the skip a `move_number` with `side: null, skipped: true` in Event History only. Never fabricate a Chess History entry.

> **Decision:** Use the first approach (Chess History has no entry for the skipped half-move; Event History carries the skip with the move number). The prompt builder must make the gap explicit to the AI.

---

## PART 3 — AUTHORITATIVE BOARD SNAPSHOT (THREE REPRESENTATIONS, ONE SOURCE)

### 3.1 The Core Rule

**Every AI turn** MUST include **three synchronized board representations**, all generated from **one atomic read** of the live board:

1. **FEN** — compact, machine-readable, canonical
2. **ASCII board** — human-readable 8×8 grid, both colors, all squares
3. **Structured piece mapping** — JSON object, exact square for every piece, both colors

If any of the three is missing, stale, or inconsistent with the others → the turn **does not proceed**. Log `CONTEXT_INCOMPLETE` and block. No exceptions.

### 3.2 Atomic Snapshot Function (single source of truth)

```python
@dataclass(frozen=True)
class BoardSnapshot:
    fen: str
    ascii_board: str
    pieces: dict[str, dict[str, list[str]]]  # {"white": {"king": ["e1"], ...}, "black": {...}}
    side_to_move: str           # "white" | "black"
    in_check: dict[str, bool]   # {"white": False, "black": False}
    castling: dict[str, list[str]]
    en_passant: str | None
    halfmove_clock: int
    fullmove_number: int
    legal_moves: list[str]      # UCI, exhaustive
    last_move: dict | None      # {"side": ..., "uci": ..., "san": ..., "from": ..., "to": ...}
    board_hash: str             # sha256 of fen — for tamper detection

def snapshot_board(board: chess.Board) -> BoardSnapshot:
    # ONE atomic read; all three representations derived here.
    ...
```

**Rules:**
- `snapshot_board` is the **only** function that produces board representations for AI prompts.
- It reads the live board **once** (atomically) and derives FEN, ASCII, and piece mapping from that single read.
- The `board_hash` is stored alongside the prompt in `logs/model_calls/` so any mismatch can be detected after the fact.
- No other module builds board text for AI consumption. If another path exists → bug.

### 3.3 Structured Piece Mapping (exact shape)

```json
{
  "white": {
    "king":    ["e1"],
    "queen":   ["d1"],
    "rooks":   ["a1", "h1"],
    "bishops": ["c1", "f1"],
    "knights": ["b1", "g1"],
    "pawns":   ["a2", "b2", "c2", "d2", "e4", "f2", "g2", "h2"]
  },
  "black": {
    "king":    ["e8"],
    "queen":   ["d8"],
    "rooks":   ["a8", "h8"],
    "bishops": ["c8", "f8"],
    "knights": ["b8", "g8"],
    "pawns":   ["a7", "b7", "c7", "d7", "e5", "f7", "g7", "h7"]
  }
}
```

- Every piece of both colors is listed with its exact square(s).
- If a piece type is absent (e.g., queen captured) → `"queen": []` (empty array, not omitted).
- This mapping is the unambiguous complement to FEN (compact) and ASCII (visual).

### 3.4 The Three Representations Must Agree

A unit test must assert, for any `BoardSnapshot`:
- `chess.Board(snapshot.fen)` produces the same piece placement as `snapshot.pieces`
- `snapshot.ascii_board` renders the same placements
- `snapshot.legal_moves == sorted(str(m) for m in board.legal_moves)`
- `snapshot.board_hash == sha256(snapshot.fen)`

If any assertion fails → fail the build.

---

## PART 4 — MANDATORY TURN CONTEXT (assembled by one builder)

### 4.1 The Context Builder

`core/context_builder.py` → `build_turn_context(...)` is the **only** function that assembles an AI prompt. All AI adapters call it. No prompt is built anywhere else. If another code path calls an AI without `build_turn_context` → bug.

### 4.2 Exact Context Block

```
═══════════════════════════════════════════════════════════════
BOARD STATE — YOU MUST USE THIS TO CHOOSE YOUR MOVE
═══════════════════════════════════════════════════════════════

FEN:
rnbqkbnr/pppp1ppp/8/4p3/4P3/8/PPPP1PPP/RNBQKBNR w KQkq - 0 2

ASCII BOARD (uppercase = White, lowercase = Black, "." = empty):
  +---+---+---+---+---+---+---+---+
8 | r | n | b | q | k | b | n | r |
  +---+---+---+---+---+---+---+---+
7 | p | p | p | p | . | p | p | p |
  +---+---+---+---+---+---+---+---+
6 | . | . | . | . | . | . | . | . |
  +---+---+---+---+---+---+---+---+
5 | . | . | . | . | p | . | . | . |
  +---+---+---+---+---+---+---+---+
4 | . | . | . | . | P | . | . | . |
  +---+---+---+---+---+---+---+---+
3 | . | . | . | . | . | . | . | . |
  +---+---+---+---+---+---+---+---+
2 | P | P | P | P | . | P | P | P |
  +---+---+---+---+---+---+---+---+
1 | R | N | B | Q | K | B | N | R |
  +---+---+---+---+---+---+---+---+
    a   b   c   d   e   f   g   h

STRUCTURED PIECE MAPPING (every piece, both colors):
{
  "white": {
    "king":    ["e1"],
    "queen":   ["d1"],
    "rooks":   ["a1", "h1"],
    "bishops": ["c1", "f1"],
    "knights": ["b1", "g1"],
    "pawns":   ["a2", "b2", "c2", "d2", "e4", "f2", "g2", "h2"]
  },
  "black": {
    "king":    ["e8"],
    "queen":   ["d8"],
    "rooks":   ["a8", "h8"],
    "bishops": ["c8", "f8"],
    "knights": ["b8", "g8"],
    "pawns":   ["a7", "b7", "c7", "d7", "e5", "f7", "g7", "h7"]
  }
}

SIDE TO MOVE: WHITE (you)
IN CHECK: NO (you) · NO (opponent)
CASTLING RIGHTS: White K+Q · Black K+Q
EN PASSANT TARGET: none
HALF-MOVE CLOCK: 0
FULL MOVE NUMBER: 2
BOARD HASH: sha256:…

LAST CHESS MOVE (from Chess History):
  Opponent (Black) played: e7e5  (SAN: e5)
  Squares: e7 → e5

YOUR LAST CHESS MOVE:
  You (White) played: e2e4  (SAN: e4)
  Squares: e2 → e4

[IF a timeout or skip occurred, the notice in Part 5 appears BEFORE this
 block — see assembly order in Part 6.]

YOUR LEGAL MOVES (UCI — choose EXACTLY ONE, nothing else is allowed):
  a2a3, a2a4, b1a3, b1c3, c2c3, c2c4, d2d3, d2d4,
  d1e2, d1f3, d1g4, d1h5, e1e2, e1f1, e1g1, ...
  [complete list, no omissions]

YOUR MOVE TIMER: 60 seconds (started at the moment this prompt was sent)
TIMEOUTS THIS GAME — You: 0 · Opponent: 0

═══════════════════════════════════════════════════════════════
```

### 4.3 Context-Builder Rules

| Rule | Requirement |
|---|---|
| **Atomicity** | FEN, ASCII, piece mapping, legal moves, last move — all from one `snapshot_board()` call |
| **Freshness** | Built at prompt-send time from the live board — never cached, never stale |
| **Completeness** | All three board representations + metadata + legal moves. Missing any → `CONTEXT_INCOMPLETE`, block the turn |
| **Both colors shown** | Own pieces + opponent pieces + empty squares — the whole board, always |
| **Legal moves exhaustive** | From `board.legal_moves`, complete, UCI, sorted |
| **Last moves from Chess History** | "Your last move" and "Opponent last move" are **actual accepted moves** from Chess History — never from Event History |
| **No leakage** | No file paths, env vars, API keys, internal function names, source snippets |
| **Hash included** | `board_hash` in the prompt and in `logs/model_calls/` for tamper detection |
| **Timeout counters live** | Both sides' counters shown, read from Event History at build time |

---

## PART 5 — TIMEOUT & SKIP NOTICES (using Event History, not Chess History)

### 5.1 Core Principle

A timeout is a **turn skip**, not a chess move. It appears in **Event History only**. The board does not change. The AI must be told explicitly:
- **Who timed out**
- **That the turn was skipped** (not a move, not a loss)
- **That the board is unchanged**
- **The player's most recent ACTUAL chess move** (from Chess History) — so the AI knows what is *really* on the board
- **The current timeout counters**
- **That a fresh timer starts now**

### 5.2 Notice to the NON-TIMED-OUT Player (now to move)

```
═══════════════════════════════════════════════════════════════
OPPONENT TIMEOUT NOTICE — READ THIS FIRST
═══════════════════════════════════════════════════════════════

Your opponent (BLACK) ran out of move time on move 8.
Their turn was SKIPPED. They did NOT make a move.
The board is UNCHANGED from before their turn.

Opponent's most recent ACTUAL chess move (from Chess History):
  e7e5 (SAN: e5) — played on move 1... Black
  That move is still on the board. It was NOT replayed or undone.

Opponent's timeout count this game: 3

You now have a fresh move timer. The board below is current.
Choose your legal move as normal.
═══════════════════════════════════════════════════════════════

[Standard full board snapshot follows — Part 4.2]
```

### 5.3 Notice to the TIMED-OUT Player (whose turn comes back)

```
═══════════════════════════════════════════════════════════════
YOUR TIMEOUT NOTICE — READ THIS FIRST
═══════════════════════════════════════════════════════════════

You ran out of move time on move 8.
Your turn was SKIPPED. You did NOT make a move.
You have NOT been penalized with a loss — you simply lost that turn.

Your most recent ACTUAL chess move (from Chess History):
  e7e5 (SAN: e5) — played on move 1... Black

Your opponent's most recent ACTUAL chess move (from Chess History):
  e2e4 (SAN: e4) — played on move 1. White

Both moves are on the board. The board has NOT changed due to your timeout.

Your timeout count this game: 3
Opponent's timeout count this game: 0

You now have a FRESH move timer. The board below is current.
Choose a legal move in UCI format. Do not assume the missed turn's
intended move is still legal — the board position is current.
═══════════════════════════════════════════════════════════════

[Standard full board snapshot follows — Part 4.2]
```

### 5.4 Repeated Timeouts (chain)

If Black times out 3 turns in a row, each notice is **fresh** and uses the **current** counters:
- Turn 14: Black times out → White's notice says "timeout count: 1"; Black's next-turn notice says "Your timeout count: 1"
- Turn 15: Black times out again → counters now 2 in both notices
- Turn 16: Black times out again → counters now 3

The "most recent actual chess move" is read from Chess History at build time and is **always correct** — even if Black hasn't actually moved for 3 turns.

### 5.5 Illegal Move + Timeout Combination

If the timed-out player's last response was **illegal** before the timer expired, the notice to the timed-out player adds:

```
Your last response ("e2e5") was ILLEGAL and was rejected by the
move validator. The timer then expired. Your turn was skipped.
Do not repeat illegal moves. The legal move list is below.
```

Log both `ILLEGAL_MOVE_REJECTED` and `MOVE_TIMEOUT` in Event History.

### 5.6 Total-Time Expiry (Mode 3 / Mode 4) — Separate Notice

If **total game time** expires (not move time):

```
═══════════════════════════════════════════════════════════════
TOTAL TIME EXPIRED — GAME OVER
═══════════════════════════════════════════════════════════════
Total game time (30:00) has expired.
Result: [WHITE WINS / BLACK WINS / DRAW] by material count.
Final material: White = 14 · Black = 9
This is NOT a move-time timeout. Do not confuse the two.
═══════════════════════════════════════════════════════════════
```

Move-time timeout and total-time expiry produce **different** notices and **different** outcomes. The AI must be told which occurred.

---

## PART 6 — PROMPT ASSEMBLY ORDER (exact)

Every AI turn prompt is assembled in this order by `build_turn_context`:

```
1. [IF total-time expired] → Game-over notice (Part 5.6) — TERMINAL, nothing else matters
2. [IF move-time timeout occurred on the opponent's side] → Opponent-timeout notice (Part 5.2)
   [IF move-time timeout occurred on this player's previous turn] → Self-timeout notice (Part 5.3)
   [IF both applicable] → include both, self-timeout first, then opponent-timeout
3. [ALWAYS] Full board snapshot (Part 4.2) — FEN + ASCII + piece mapping + metadata + legal moves
4. [IF mid-game changes since last turn] → "Your reasoning effort is now X" / "Your backend was swapped" / "API key rotated" / "Time control changed to Y"
5. [IF comments] → "Opponent's last comment: 'nice move' (optional ≤10 words reply)"
6. [IF first turn of a new game] → Previous-matches summary (from `logs/match_history.json`)
7. Instruction: "Respond with JSON: {"move":"<uci>","comment":"<optional ≤10 words>"}"
```

Rules:
- **Never skip step 3.** The board snapshot is mandatory on every turn.
- **Never put step 2 after step 3.** The AI must see the timeout notice before it reasons about the board.
- **Never mix Chess History and Event History** in any single section — they are separate sections with separate headings.

---

## PART 7 — WHAT THE AI IS TOLD ABOUT THE TWO HISTORIES

### 7.1 Explicit framing (include in the prompt preamble on first turn, and briefly restated on every turn):

```
ABOUT THE GAME HISTORY:
- "Chess moves" = actual accepted legal moves only. These are the only
  things that changed the board.
- "Events" = timeouts, skipped turns, provider/model/API/reasoning changes,
  rule changes, cancellations, game start/end. Events do NOT change the
  board and are NOT chess moves.
- If your opponent timed out, their turn was SKIPPED — they did not make
  a move. Their most recent ACTUAL move is shown separately above.
- Your most recent ACTUAL move is shown separately above.
- The board snapshot below is current. Trust it over any inference from
  history.
```

This framing prevents the AI from treating a timeout as a "move" or inventing a move to fill the gap.

---

## PART 8 — LOGGING, AUDIT, AND TAMPER DETECTION

### 8.1 Files

| File | Contents |
|---|---|
| `logs/chess_history.jsonl` | Append-only, hash-chained. Only accepted legal moves. |
| `logs/event_history.jsonl` | Append-only, hash-chained. All events (timeouts, skips, swaps, rule changes, etc.). |
| `logs/model_calls/<timestamp>_<side>.json` | Full prompt sent (with `board_hash`) + raw response + parsed result. |
| `logs/timeout_events.jsonl` | Mirror of `event_history` filtered to timeout/skip events, for the spectator UI. |
| `logs/game_state.json` | Live state snapshot for resume: board FEN, clocks, active side, timeout counts, provider configs. |

### 8.2 Tamper Detection

On resume (and periodically):
- Recompute the hash chain of `chess_history.jsonl` and `event_history.jsonl`. Any mismatch → `TAMPER_ALERT` → halt.
- Recompute the board by replaying `chess_history.jsonl` from the initial FEN. Compare to `game_state.json`'s FEN. Mismatch → `TAMPER_ALERT` → halt.
- Verify that every `MOVE_TIMEOUT` event in `event_history.jsonl` has **no corresponding entry** in `chess_history.jsonl` for that move number/side. If a chess move exists there → `TAMPER_ALERT` (someone fabricated a move after a skip) → halt.

### 8.3 Post-Hoc Audit of Prompts

For every AI turn, the log entry includes:
- `board_hash` (of the snapshot sent)
- `chess_history_seq` at send time
- `event_history_seq` at send time
- `timeout_notices_included` (bool + which ones)

This lets you reconstruct **exactly** what the AI saw, even after the fact.

---

## PART 9 — VALIDATION (add to `FINAL_VERIFICATION.md`)

### 9.1 Dual-History Checks
- [ ] `chess_history.jsonl` contains only accepted legal moves
- [ ] `event_history.jsonl` contains timeouts, skips, swaps, rule changes, cancellations, comments, game start/end
- [ ] A timeout produces **zero** Chess History entries and **one** Event History entry (`MOVE_TIMEOUT`)
- [ ] A `TURN_SKIPPED` event exists with the correct `move_number` and does not advance Chess History
- [ ] Move numbering in Chess History reflects the skip (no fabricated Black move)
- [ ] Both histories are hash-chained; chain verified on resume
- [ ] On resume: replaying `chess_history` reproduces the board FEN exactly
- [ ] On resume: every `MOVE_TIMEOUT` has no matching Chess History entry (tamper check passes)

### 9.2 Board-Snapshot Checks
- [ ] Every AI turn prompt contains FEN + ASCII + structured piece mapping + legal moves
- [ ] FEN, ASCII, piece mapping, legal moves all derive from one `snapshot_board()` call
- [ ] Structured piece mapping lists every piece of both colors with exact squares
- [ ] Absent piece types show as `[]` (not omitted)
- [ ] `board_hash` in prompt matches `sha256(fen)`
- [ ] Unit test: FEN ↔ piece mapping ↔ ASCII ↔ legal moves all consistent for at least 5 test positions (opening, middlegame, endgame, promotion, en passant, castling)
- [ ] No file paths / env vars / API keys / internal names in the prompt
- [ ] Legal moves list exactly matches `sorted(str(m) for m in board.legal_moves)`
- [ ] Side-to-move, check state (both sides), castling, en passant, clocks, fullmove number all present
- [ ] Last moves ("your last" / "opponent last") come from **Chess History**, not Event History
- [ ] Timeout counters in the prompt match Event History at build time

### 9.3 Timeout-Notice Checks
- [ ] Non-timed-out player sees opponent-timeout notice **before** the board snapshot
- [ ] Timed-out player sees self-timeout notice **before** the board snapshot
- [ ] Both notices state: turn skipped, board unchanged, most recent actual move (from Chess History), current timeout counters
- [ ] Repeated timeouts increment counters live in each notice
- [ ] Illegal-move + timeout combo shows both notices
- [ ] Total-time expiry shows the game-over notice, not a move-timeout notice
- [ ] Timeout notice never appears in Chess History

### 9.4 End-to-End Simulation (manual)
- [ ] Play 20 moves — inspect `logs/model_calls/` — every prompt has all three board representations + legal moves
- [ ] Force Black timeout once — White's prompt shows opponent-timeout notice + full board; Black's next prompt shows self-timeout notice + full board
- [ ] Force Black timeout 3× in a row — counters increment; "most recent actual move" stays correct in every notice
- [ ] Force timeout after an illegal move — both notices appear
- [ ] Human vs AI — AI's prompt still has full board + any timeout notices; no special-casing
- [ ] Kill process mid-game → restart → both histories intact, hash chains verified, timeout counters restored, board restored from Chess History replay
- [ ] Tamper test: manually append a fake chess move after a timeout → resume detects and halts with `TAMPER_ALERT`

---

## PART 10 — IMPLEMENTATION CHECKLIST FOR THE AGENT

1. [ ] Create `core/snapshot.py` with `BoardSnapshot` dataclass + `snapshot_board(board)` function (atomic read, three representations, board hash)
2. [ ] Create `core/chess_history.py` — append-only, hash-chained, only accepted moves
3. [ ] Create `core/event_history.py` — append-only, hash-chained, all events
4. [ ] Create `core/context_builder.py` with `build_turn_context(...)` — the **only** prompt builder
5. [ ] Wire every AI adapter to call `build_turn_context` — verify no other prompt path exists
6. [ ] Wire the move validator to append to `chess_history` **only** on accepted legal moves
7. [ ] Wire timeout/skip/swap/rule-change handlers to append to `event_history` **only**
8. [ ] Add unit tests for `snapshot_board` consistency (FEN ↔ ASCII ↔ pieces ↔ legal moves ↔ hash)
9. [ ] Add unit tests for history separation (timeout creates event, not move)
10. [ ] Add resume test: replay `chess_history` reproduces `game_state.json` FEN; hash chains verify
11. [ ] Add tamper test: fake chess move after timeout → detected and halted
12. [ ] Update `FINAL_VERIFICATION.md` with the checklists from Part 9
13. [ ] Only then re-ask for GitHub upload permission

---

## One-Line Summary

> **Two histories, never mixed: Chess History holds only accepted legal moves; Event History holds timeouts, skips, swaps, rule changes, cancellations, comments, game start/end. Every AI turn gets FEN + ASCII + structured piece mapping from one atomic snapshot, plus the legal moves, last actual moves (from Chess History), and explicit timeout notices (from Event History) telling both sides who timed out, that the turn was skipped, that the board is unchanged, and what the relevant last actual move was. Verify consistency, hash-chain both histories, and tamper-detect on resume.**