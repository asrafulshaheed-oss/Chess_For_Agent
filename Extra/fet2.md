# `FULL_BOARD_AND_TIMEOUT_CONTEXT.md` — Board Visibility & Timeout Context Upgrade

> **File Purpose:** Update the AI prompt/context layer so every AI agent receives a **complete, explicit board snapshot** on every turn, and receives **clear, unambiguous timeout notifications** (for both itself and its opponent). No AI should ever be left guessing what the board looks like or why the opponent's last turn produced no move.

---

## PART 1 — THE PROBLEM (as reported by user)

> *When watching AI vs AI, the agents seem to only know "my moves" and "opponent's moves." They don't clearly see the whole chessboard — every piece's position, both colors. Even if they don't see like a human, they should be given the full board in coded form. Also, when the opponent times out and produces no move, the other agent must be told exactly why (timeout) and what the opponent's latest actual move was. And the timed-out agent must be told: "You ran out of time so your last move was skipped. Your previous latest move was X. Here is the full board. Now give your move."*

---

## PART 2 — MANDATORY: FULL BOARD SNAPSHOT ON EVERY TURN

### 2.1 Rule

**Every single AI turn** (white or black, human-opponent or AI-opponent) MUST include a complete board snapshot in the prompt/context. The AI must **never** be asked for a move without seeing:

1. **FEN string** — the canonical machine-readable full board state
2. **ASCII board diagram** — human-readable, all 64 squares
3. **Explicit piece list** — every piece, both colors, with square
4. **Side to move**
5. **Castling rights, en passant, half-move clock, move number**
6. **The opponent's most recent actual move** (UCI + SAN)
7. **The player's own most recent actual move** (UCI + SAN)
8. **Legal moves list** (UCI format, complete)
9. **Check status** (is the mover in check? is the opponent in check?)
10. **Last-move highlight** (which squares the opponent just moved from/to)

### 2.2 Exact Context Block (inject into every turn prompt)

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

WHITE PIECES (you = WHITE):
  King e1 | Queen d1 | Rooks a1,h1 | Bishops c1,f1 | Knights b1,g1
  Pawns: a2,b2,c2,d2,f2,g2,h2,e4

BLACK PIECES (opponent = BLACK):
  King e8 | Queen d8 | Rooks a8,h8 | Bishops c8,f8 | Knights b8,g8
  Pawns: a7,b7,c7,d7,f7,g7,h7,e5

SIDE TO MOVE: WHITE (you)
IN CHECK: NO (you) · NO (opponent)
CASTLING RIGHTS: White K+Q · Black K+Q
EN PASSANT TARGET: none
HALF-MOVE CLOCK: 0
FULL MOVE NUMBER: 2

YOUR LAST MOVE:      e2e4  (SAN: e4)
OPPONENT LAST MOVE:  e7e5  (SAN: e5)
LAST-MOVE SQUARES:   e7 → e5   (opponent's move; highlight these on your mental board)

YOUR LEGAL MOVES (UCI — choose EXACTLY ONE, nothing else is allowed):
  a2a3, a2a4, b1a3, b1c3, c2c3, c2c4, d2d3, d2d4,
  d1e2, d1f3, d1g4, d1h5, e1e2, e1f1, e1g1, ...
  [complete list, no omissions]

YOUR MOVE TIMER: 60 seconds (started at the moment this prompt was sent)
TIMEOUTS THIS GAME — You: 0 · Opponent: 0

═══════════════════════════════════════════════════════════════
```

### 2.3 Rules for the Context Builder

| Rule | Requirement |
|---|---|
| **Completeness** | FEN, ASCII board, piece list, legal moves — all four must be present. If any one is missing → bug, block the turn, log `CONTEXT_INCOMPLETE`. |
| **Freshness** | Board snapshot is generated **at prompt-build time** from the live `board` object — never cached, never stale. |
| **Consistency** | FEN, ASCII, piece list, and legal moves are all derived from the **same** `board` object in one atomic read. |
| **No hidden state** | Do NOT include source paths, file names, function names, API keys, or internal variable names. Only chess-visible state. |
| **Both colors always shown** | The AI sees its own pieces AND the opponent's pieces AND empty squares. It must see the whole board, not just "my side." |
| **Legal moves are exhaustive** | Generate from `board.legal_moves` — every legal move, no filtering, no truncation. If list is very long (rare), still include all. |
| **Last-move highlight** | Show opponent's from→to squares explicitly, plus the UCI and SAN. |
| **Check state** | Show both: is the mover in check, is the opponent in check. |
| **Timer value** | Show the exact remaining move-time at prompt send (e.g., `60 seconds`). The AI knows what it's working against. |
| **Timeout counters** | Show both players' timeout counts so far. |

### 2.4 Piece List Format (exact structure)

For **each** side, list:
- King square
- Queen square
- Rook squares (comma-separated)
- Bishop squares
- Knight squares
- Pawn squares
- If a piece type is absent (e.g., queen captured) → write `Queen: none`

This guarantees the AI can verify the board without parsing ASCII manually.

### 2.5 Human-Side Note

When the human is the opponent, the AI still receives the **same** full context block. The human's move is already on the board by the time the AI's prompt is built — no special-casing.

---

## PART 3 — TIMEOUT NOTIFICATIONS (Both Sides)

### 3.1 Core Principle

A timeout is a **turn skip**, not a result (per the previous fix). But the AI must be told **explicitly** what happened so it never hallucinates a missing move or assumes the opponent resigned/passed illegally.

### 3.2 Notification to the NON-TIMED-OUT Player (the one who now moves)

Inject this **before** the standard board snapshot:

```
═══════════════════════════════════════════════════════════════
OPPONENT TIMEOUT NOTICE — READ THIS FIRST
═══════════════════════════════════════════════════════════════

Your opponent (BLACK) ran out of move time on their last turn.
Their turn was SKIPPED. They did NOT make a move.
The board is UNCHANGED from before their turn.

Opponent's most recent ACTUAL move (from an earlier turn): e7e5 (SAN: e5)
That move is still on the board — it is not replayed or undone.

Opponent's timeout count this game: 3

You now have a fresh move timer. The board you see below is current.
Choose your legal move as normal.
═══════════════════════════════════════════════════════════════

[Standard full board snapshot follows — Part 2]
```

### 3.3 Notification to the TIMED-OUT Player (whose turn comes back to them)

When the timed-out player's next turn arrives (after the opponent has moved), inject:

```
═══════════════════════════════════════════════════════════════
YOUR TIMEOUT NOTICE — READ THIS FIRST
═══════════════════════════════════════════════════════════════

You ran out of move time on your previous turn.
Your turn was SKIPPED. You did NOT make a move.
You have not been penalized with a loss — you simply lost that turn.

Your most recent ACTUAL move (from an earlier turn): e7e5 (SAN: e5)
Your opponent's most recent ACTUAL move: e2e4 → [opponent's latest move]
That is now on the board.

Your timeout count this game: 3
Opponent's timeout count this game: 0

You now have a FRESH move timer. The board you see below is current.
Choose a legal move in UCI format. Do not repeat the missed turn's
intended move unless it is still legal — the board has changed.
═══════════════════════════════════════════════════════════════

[Standard full board snapshot follows — Part 2]
```

### 3.4 Notification to BOTH Players (spectator/audit log)

Log to `logs/timeout_events.jsonl` (append-only) and show in the spectator UI:

```json
{
  "event": "OPPONENT_TIMEOUT_NOTICE",
  "notified_player": "white",
  "timed_out_player": "black",
  "move_number": 14,
  "black_last_actual_move": "e7e5",
  "black_last_actual_move_san": "e5",
  "black_timeout_count": 3,
  "board_fen_at_notice": "rnbqkbnr/...",
  "timestamp": "..."
}
```

### 3.5 Timeout Chain (repeated timeouts)

If Black times out 3 times in a row:

- **Turn 14:** Black times out → White gets notice #1, moves. Black gets timeout notice #1.
- **Turn 15:** Black times out again → White gets notice #2 (now says "Opponent's timeout count: 1 → now 2"), moves. Black gets timeout notice #2 ("You timed out again. This is your 2nd timeout this game.").
- **Turn 16:** Black times out again → same pattern, counter = 3.

The counters must be **live** in every notice. The AI must always see the current count.

### 3.6 Timeout + Illegal Move Interaction

If the timed-out player's last response was **illegal** before the timer expired:

- The timeout notice to the **timed-out player** additionally says:
  `Your last response ("e2e5") was ILLEGAL and was rejected. The timer then expired. Your turn was skipped. Do not repeat illegal moves.`
- Log both `ILLEGAL_MOVE` and `MOVE_TIMEOUT` events.

### 3.7 Mode 3 / Mode 4 (Limited Total Time) — Total-Time Expiry Notice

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

Move-time timeout and total-time expiry produce **different** notices and **different** outcomes. The AI must be told which one occurred.

---

## PART 4 — PROMPT TEMPLATE ORDER (assembled per turn)

Assemble every AI turn prompt in this exact order:

```
1. [IF timeout occurred] → Opponent-timeout or self-timeout notice (Part 3.2 / 3.3)
2. [IF total-time expiry] → Game-over notice (Part 3.7) — replaces everything else
3. [ALWAYS] Full board snapshot (Part 2.2):
     - FEN
     - ASCII board
     - Piece list (both colors)
     - Side to move, check state, castling, en passant, clocks, move number
     - Own last move, opponent last move, last-move squares
     - Legal moves (complete, UCI)
     - Move timer value, timeout counters
4. [IF mid-game changes] → "Your reasoning effort is now X" / "Your backend was swapped"
5. [IF comments] → "Opponent's last comment: 'nice move' (optional ≤10 words reply)"
6. [IF history] → Previous-matches summary (first turn of a new game only)
7. Instruction: "Respond with JSON: {"move":"<uci>","comment":"<optional ≤10 words>"}"
```

---

## PART 5 — VALIDATION (add to `FINAL_VERIFICATION.md`)

### 5.1 Board Snapshot Checks
- [ ] Every AI turn prompt contains FEN + ASCII + piece list + legal moves
- [ ] FEN, ASCII, piece list, legal moves all derive from the same atomic board read
- [ ] Piece list explicitly names both White and Black pieces with squares
- [ ] Absent pieces (e.g., captured queen) show as `none`
- [ ] Side-to-move, check state, castling, en passant, clocks, move number all present
- [ ] Own last move + opponent last move + last-move squares (from→to) all shown
- [ ] Legal moves list is exhaustive (matches `board.legal_moves` exactly)
- [ ] Timer value at prompt send is shown
- [ ] Timeout counters for both sides are shown
- [ ] No file paths / env vars / API keys / internal names leak into the prompt

### 5.2 Timeout Notice Checks
- [ ] When Black times out → White's next prompt has opponent-timeout notice with Black's last actual move
- [ ] When Black times out → Black's next prompt has self-timeout notice with Black's last actual move
- [ ] Timeout notice explicitly states "turn was skipped" and "board unchanged"
- [ ] Timeout notice includes the player's last ACTUAL move (not the skipped turn)
- [ ] Timeout notice includes current timeout counters for both sides
- [ ] Repeated timeouts increment the counter live in each notice
- [ ] Illegal-move + timeout combo shows both notices
- [ ] Total-time expiry shows the game-over notice, NOT a move-timeout notice
- [ ] `logs/timeout_events.jsonl` records every notice with the board FEN at notice time

### 5.3 End-to-End Simulation (manual)
- [ ] Play 20 moves — verify every prompt has full board (inspect `logs/model_calls/`)
- [ ] Force Black timeout once — verify White sees "opponent timed out, their last move was X, here's the board"
- [ ] Force Black timeout 3× in a row — verify counters increment and notices stay accurate
- [ ] Force timeout after an illegal move — verify both notices appear
- [ ] Verify a human vs AI game shows the same full board to the AI on every turn
- [ ] Verify no prompt ever contains a board that differs from the live board

---

## PART 6 — IMPLEMENTATION NOTES (for the agent)

### 6.1 Where to build the context

Create a single function `build_turn_context(...)` in `core/context_builder.py` (or equivalent). All AI calls go through it. **No** AI prompt is assembled anywhere else. If another code path calls an AI without `build_turn_context`, that is a bug.

### 6.2 Single source of truth

`build_turn_context` takes the live `board` (or a `GameState` snapshot) and produces the full string. It must not accept partial arguments. If the caller needs to omit something, that's a design failure — fix the caller.

### 6.3 Test vector

Unit test: given a known FEN, assert the generated context contains the exact FEN, exact ASCII (byte-for-byte), exact piece list, and a legal-moves line that matches `[str(m) for m in board.legal_moves]` sorted. Any mismatch fails the test.

### 6.4 Performance

Context building is O(1) relative to board size (64 squares, ≤ 16 pieces per side, ≤ ~40 legal moves). No timeout needed for the builder itself. However, the AI call that consumes it still obeys Rule.md §3.2 timeouts.

---

## One-Line Summary

> **Every AI turn gets the full board (FEN + ASCII + piece list + legal moves + last moves + clocks + check + timeout counters). Timed-out players and their opponents both get explicit, unambiguous notices stating: turn was skipped, board unchanged, here is the relevant last actual move, here is the current full board, now move. Total-time expiry is a separate notice from move-time timeout. Verify every prompt in `logs/model_calls/` contains all of this — no AI ever moves blind.**