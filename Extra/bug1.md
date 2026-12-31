# `BUGFIX_AND_ANTICHEAT.md` — Bug Fix & Anti-Cheat Reinforcement Instructions

> **File Purpose:** This file tells the agent exactly what to fix and what to harden. Read completely before touching code. After fixes, re-run `FINAL_VERIFICATION.md` and only then re-ask for upload permission.

---

## PART 1 — CRITICAL BUG: Move-Time Timeout Must NOT End the Game

### 1.1 The Bug (as reported by user)

> *"White wins — opponent ran out of move time" — this is a bug. Running out of move time must NOT end the match. The opponent simply cannot give a move for that turn. That's it. Then White gets to move. After that, the opponent (Black) gets move time again to give a move. And so on.*

### 1.2 The Correct Behavior (exact state machine)

When the active player's **move time** expires:

```
┌─────────────────────────────────────────────────────────────┐
│  BLACK's turn. Black's move timer hits 00:00.               │
└─────────────────────────────────────────────────────────────┘
                          │
                          ▼
┌─────────────────────────────────────────────────────────────┐
│  1. DO NOT declare White the winner.                        │
│  2. DO NOT end the game.                                    │
│  3. Log event: MOVE_TIMEOUT { player: black, move_no: N }   │
│  4. Increment black.timeout_count += 1                      │
│  5. Show notification to human + spectator:                 │
│     "Black ran out of move time — turn skipped."            │
│  6. Black's move is SKIPPED (no move made, board unchanged) │
│  7. Pass the turn to WHITE.                                 │
│  8. WHITE's move timer starts (fresh, full move time).      │
└─────────────────────────────────────────────────────────────┘
                          │
                          ▼
┌─────────────────────────────────────────────────────────────┐
│  WHITE makes a legal move (normal flow).                    │
└─────────────────────────────────────────────────────────────┘
                          │
                          ▼
┌─────────────────────────────────────────────────────────────┐
│  9. Pass the turn to BLACK.                                 │
│ 10. BLACK gets a FRESH, FULL move time for this new turn.   │
│ 11. BLACK tries again on the new board position.            │
│ 12. If Black times out again → repeat from step 1.          │
└─────────────────────────────────────────────────────────────┘
```

**This repeats indefinitely.** The game only ends by legitimate chess rules:
- Checkmate
- Stalemate
- Threefold repetition
- Fifty-move rule
- Insufficient material
- Resignation
- **(Mode 3 & 4 only):** Total game time expires → winner = player with more captured material (existing tiebreak rule — keep it)
- **(Do NOT end on move-time expiry anymore.)**

### 1.3 What Must Change in Code

| File (or equivalent) | Change |
|---|---|
| `core/time_controller.py` | Remove the "on move-time expiry → declare opponent winner" branch. Replace with `on_move_timeout(player)` → logs, increments `timeout_count`, emits `TurnSkipped` event, returns control to the turn manager. |
| `core/game_state.py` | Add `timeout_count: dict[Color, int]` to state. Persist to `logs/game_state.json`. Add `skip_turn(reason="move_timeout")` method that flips active player **without** changing board. |
| `core/game_loop.py` (or equivalent) | On `TurnSkipped`, do not call the move generator for the timed-out player. Immediately start the next player's turn with a **fresh** `move_time` budget. |
| `web/static/js/game.js` | Remove any "opponent ran out of time → you win" modal. Add a neutral toast: *"Black timed out — turn skipped."* Show a small `⏱ Black timeouts: N` counter in the player info box. |
| Result computation | Only chess-rule endings + total-time endings (modes 3 & 4) can produce a result. Move-time expiry is **never** a result reason. |

### 1.4 Edge Cases to Handle (do not skip)

1. **Timeout on the very first move** (Black hasn't had a chance to move because White's first move just landed): still just skip — Black gets fresh time next turn.
2. **Repeated timeouts** — e.g., Black times out 20 times in a row while White keeps moving. Allowed. Game continues. Counter shows `timeouts: 20`.
3. **Timeout + checkmate in one** — if White's next move after Black's skip delivers checkmate → normal checkmate victory. That's legitimate.
4. **Timeout in Mode 3 / Mode 4 (limited total time)** — if total time expires **during** the skip window → normal total-time ending applies (piece-count tiebreak). Do not double-trigger.
5. **Timeout while opponent is thinking** — not possible; timers are per-side and only the active side's timer runs.
6. **Human player times out** — same rule: turn is skipped, AI opponent moves, human gets fresh time next turn. Show a human-facing toast: *"You ran out of time — your turn was skipped."*
7. **Both timers** — never run simultaneously. Only the active player's move timer counts down.
8. **Resume after crash** — restore `timeout_count` and active-player state from `logs/game_state.json`; do **not** replay the expired timer as an ending.

### 1.5 Timeout Event Shape (log it consistently)

```json
{
  "event": "MOVE_TIMEOUT",
  "player": "black",
  "move_number": 14,
  "move_time_limit_seconds": 60,
  "elapsed_seconds": 60.02,
  "timeout_count_for_player": 3,
  "action_taken": "TURN_SKIPPED",
  "next_player": "white",
  "next_player_fresh_move_time_seconds": 60,
  "timestamp": "2026-…"
}
```

### 1.6 UI Copy Changes (exact strings)

| Old (remove) | New (use) |
|---|---|
| `"White wins — opponent ran out of move time."` | `"Black ran out of move time — turn skipped."` |
| Win modal triggered by timeout | Neutral toast + optional subtle sound; **no win modal** |
| — | Player box shows `⏱ 3` (timeout counter) once `timeout_count > 0` |
| — | Result panel lists `Timeouts: White 0 · Black 3` |

### 1.7 Prompt-Injection Note for the AI

When a player times out, inject into **both** AIs' next context:

```
NOTICE: Black ran out of move time on move 14. Black's turn was skipped.
The board is unchanged. It is now White's turn with a fresh 60s move timer.
Black will receive a fresh 60s move timer on their next turn.
```

And into the **timed-out player's** next prompt:

```
NOTICE: You ran out of move time on your last turn. Your turn was skipped.
You now have a fresh 60s move timer. Please provide a legal move in UCI format.
```

---

## PART 2 — ANTI-CHEAT SYSTEM (Hardened)

The user explicitly requires: **no illegal moves, legal moves definitely allowed, AI cannot modify source code to "ghost-move" pieces, AI cannot cheat.** Audit and harden the following.

### 2.1 The Only Legal Channel for an AI's Move

An AI agent's **only** permitted output is a move string (UCI, e.g., `e2e4`) returned through the move-submission endpoint. That is the **single** mutation vector into game state.

**Enforce:**
- The move-submission endpoint accepts **only** `{ "move": "<uci>", "comment": "<optional ≤10 words>" }`.
- No other endpoint accepts board mutations from an AI.
- Any request from an AI to any state-mutating route other than `/api/move` → **403 + log `CHEAT_ATTEMPT`**.

### 2.2 Strict Move Validation Pipeline (must be the only path)

```
AI response → parse JSON → extract move string
   → validate UCI format regex ^[a-h][1-8][a-h][1-8][qrbn]?$
   → python-chess: Move.from_uci()
   → python-chess: move in board.legal_moves
   → snapshot: board_before_fen
   → board.push(move)  ← only inside validator
   → board_after_fen = board.fen()
   → assert board_after_fen != board_before_fen (a move must change the board)
   → append to move_history with checksum
   → broadcast state to UI
```

- **Only the validator** is allowed to call `board.push()`. No other module may mutate the board.
- The AI adapter layer **never** touches the board object. It receives a FEN string + legal move list and returns a string. Enforce this by keeping the adapter interface pure (no board reference passed).
- Any move not in `board.legal_moves` → reject, log `ILLEGAL_MOVE`, retry (max 3 → forfeit turn per existing rule — but see §2.6 for timeout interaction).

### 2.3 Ghost-Move Prevention (AI cannot change source code)

The AI has **no** filesystem, shell, or code-execution capability. Enforce:

- **No tool-calling** exposed to the AI except the move endpoint.
- **No code execution** endpoints reachable from the AI.
- **Sandbox:** run AI adapter calls in an isolated context — no `subprocess`, no `os.system`, no `exec`/`eval` on AI output, no `importlib` from AI-supplied strings.
- **Prompt guard:** AI's context contains **only** board FEN, legal moves, clocks, comments, history summaries. Never source file paths, never environment variables, never API keys, never internal function names.
- **Output guard:** AI's response is parsed as JSON only. Never `eval`'d. Never passed to a template that executes code. Strip everything except `move` and `comment`.

### 2.4 State Integrity Verification (tamper detection)

After every accepted move:

```
expected_fen = recompute_from_move_history()
actual_fen   = board.fen()
if expected_fen != actual_fen:
    log CRITICAL TAMPER_DETECTED
    halt game
    surface error to human
```

Store `board_before_fen` + `move` + `board_after_fen` + `sha256` of the triplet in `logs/move_audit.jsonl`. On resume, recompute the whole chain and verify every hash. If any chain link fails → **refuse to resume** and alert the human (`progress/ALERT_TAMPER.md`).

### 2.5 Audit Trail (every move, immutable)

Append-only JSONL at `logs/move_audit.jsonl`:

```json
{"seq": 14, "player": "black", "raw_response": "...", "parsed_move": "e7e5", "fen_before": "...", "fen_after": "...", "chain_hash": "sha256:...", "timestamp": "..."}
```

- Each entry's `chain_hash` includes the previous entry's `chain_hash` (hash chain).
- Any gap or hash mismatch → tamper → halt.

### 2.6 Interaction with the New Timeout Rule

- If the timed-out player's **first** response is an illegal move → still reject it, send a retry prompt, but the **move timer keeps running** (the timer is not paused for retries).
- If the retry also fails or the timer expires → **turn skipped** (new rule) — do **not** declare a win. The illegal-move path and the timeout path converge on the same "skip turn" outcome.
- Log both: `ILLEGAL_MOVE` (with attempt number) and then `MOVE_TIMEOUT` (skip reason).

### 2.7 Anti-Cheat Verification Checklist (add to `FINAL_VERIFICATION.md`)

- [ ] AI response is only `{move, comment}` — no other field accepted
- [ ] AI cannot reach any state-mutating route except `/api/move`
- [ ] `board.push()` is called **only** in the validator
- [ ] Adapter layer has zero references to the board object
- [ ] No `eval`/`exec`/`subprocess`/`os.system` reachable from AI output path
- [ ] AI prompt context contains no file paths, no env vars, no API keys
- [ ] `move_audit.jsonl` hash chain verified on resume
- [ ] Tamper detection halts the game + writes `progress/ALERT_TAMPER.md`
- [ ] Illegal move → rejected + retried + logged; never accepted
- [ ] Legal move → always accepted (no false rejection) — test all piece types, castling, en passant, promotion, check evasions
- [ ] Timeout → turn skipped, game continues, fresh timer next turn (new rule)

---

## PART 3 — MID-GAME REASONING EFFORT CHANGE (Verify, Do Not Regress)

Already in spec — confirm it still works after the bug fix:

- [ ] Reasoning effort dropdown available on each player box **during** the game
- [ ] Changing it calls `adapter.set_reasoning_effort(new_level)`
- [ ] If the new level is unsupported by the current model → warn user, revert, do **not** disrupt the game
- [ ] Change is logged to `logs/session.json` as `REASONING_CHANGE` with old + new level
- [ ] Both AIs are notified in their next prompt: *"Your reasoning effort is now `<level>`."*
- [ ] Change takes effect on the player's **next** move (current in-flight move not interrupted)
- [ ] Works mid-game for API, Local, and Colab backends

---

## PART 4 — RE-VERIFY BEFORE UPLOAD

After applying Parts 1–3:

1. Re-run **every** check in `FINAL_VERIFICATION.md` (from `double check everything before final and then ask.txt`).
2. Add a new section `FINAL_VERIFICATION.md → Timeout & Anti-Cheat` with the checklists from §1.4, §2.7, and Part 3 — all green.
3. Manually simulate:
   - [ ] Black times out → turn skipped → White moves → Black gets fresh timer → Black moves → game continues
   - [ ] Black times out 5× in a row → game still running, counter shows 5
   - [ ] Illegal move → rejected, retry, then timeout → turn skipped (not a win)
   - [ ] Attempt to POST a fake board FEN from an AI → 403 + `CHEAT_ATTEMPT` logged
   - [ ] Kill the process mid-game → restart → board, clocks, and `timeout_count` restored from disk; hash chain intact
4. Only then re-ask for GitHub upload permission (per the Upload Permission Protocol in `double check everything before final and then ask.txt`).

---

## One-Line Summary

> **Timeout = skip turn, never a win. Anti-cheat = one move channel, strict validation, hash-chained audit, no code execution, no ghost state. Reasoning change mid-game = verify still works. Re-verify everything, then ask permission to upload.**