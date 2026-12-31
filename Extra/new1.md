# `TIME_BUDGET_AND_WARNINGS.md` — Time Budget, Deadline Enforcement & Spaced Warnings

> **File Purpose:** Fix the time-handling bug where mid-generation warnings disrupt the AI and cause it to produce no move at all. Replace the broken "warning spam to the AI" model with a three-layer architecture: **budget in the prompt, deadline enforced by the harness, warnings shown only to the human.** Read completely before touching code. After implementing, re-run `FINAL_VERIFICATION.md` and only then re-ask for upload permission.

---

## PART 1 — THE BUG (as reported by user)

> *AI agent can't see time like a human does. When the clock is ticking down, the system fires constant warnings — 1 minute left, 30 seconds left, 10 seconds left, 5 seconds left, etc. These warnings disrupt the AI's generation so badly that it produces **no move at all** — it receives warning after warning and can do absolutely nothing. Also, too many warnings (50 seconds, then 5 seconds later again, then again) are the problem.*

**Observed symptoms:**
- AI receives repeated time warnings mid-turn
- AI ends up producing **no move** (or an empty/invalid response)
- Turn times out even though the model was actively working
- Warnings are injected as new messages → they **restart or lengthen** the generation

**Root cause (must be understood before fixing):**
An LLM is stateless — it has no persistent awareness of time passing. Injecting a warning mid-generation either:
1. Cancels the current generation and re-prompts with the warning → **all prior reasoning tokens are discarded**, the AI starts over
2. Appends the warning to the context → prompt grows, model re-reads a longer context, generation slows
3. Fires a separate warning call → burns latency for zero output

In all three cases, **the warning eats the budget it was warning about.** The AI has no mechanism to "hurry up" mid-generation. Warnings to the AI are useless and actively harmful.

---

## PART 2 — THE CORE PRINCIPLE

> **Time is a budget, not a feeling.**

The AI does not need to *feel* time. It needs to:
1. **Know the budget** at the moment it starts generating (one number, in the prompt)
2. **Commit to a move** within that budget (its job — may submit early)
3. **Be cut off** by the system when the budget is exhausted (the harness's job)

The human needs:
1. **Visual milestone warnings** on the clock (so *they* can feel the urgency)

These are **two separate audiences**. Mixing them — sending human-facing warnings to the AI — is the exact bug being fixed.

---

## PART 3 — THREE-LAYER ARCHITECTURE

### Layer 1 — AI-facing: "budget at prompt time, NOTHING mid-generation"

The AI receives its time budget **once**, in the prompt when its turn starts:

```
═══════════════════════════════════════════════════════════════
YOUR TIME BUDGET FOR THIS MOVE
═══════════════════════════════════════════════════════════════

Total budget: 60 seconds (hard deadline, starts NOW)
Recommended plan: spend up to ~45s thinking, commit to a move by ~50s
EARLY SUBMISSION IS ALLOWED AND ENCOURAGED — the moment you have a
valid move, submit it. Do not wait for the deadline.

If you do not submit a legal move before the deadline, your
generation will be CUT OFF and your turn will be SKIPPED.
You will receive a fresh timer on your next turn.

There will be NO further time messages during your thinking.
You are responsible for your own pace.
═══════════════════════════════════════════════════════════════
```

**Hard rules for Layer 1:**
- **ONE budget block per turn.** Sent once, at turn start, in the prompt.
- **NO mid-generation messages.** Ever. No warning injection, no re-prompt, no context append, no separate warning call.
- **NO repeated budget messages.** The AI has the number. It does not need it again.
- **The prompt context is FROZEN** from the moment the turn starts until the AI produces a move or the harness cuts it off.
- **Early submission is explicitly permitted** — the AI may return a move at any time before the deadline. First valid move wins (see Part 5.1).

---

### Layer 2 — System-facing: "hard deadline, enforced by the harness"

The harness enforces the deadline, not the AI:

```python
async def request_move_with_deadline(adapter, context, move_time_seconds):
    try:
        response = await asyncio.wait_for(
            adapter.get_move(context),
            timeout=move_time_seconds
        )
        return response  # may arrive before the deadline — that's fine
    except asyncio.TimeoutError:
        # Deadline hit → cut off generation, skip turn, log MOVE_TIMEOUT
        await log_event("MOVE_TIMEOUT", {
            "side": current_side,
            "move_number": board.fullmove_number,
            "elapsed_ms": move_time_seconds * 1000,
            "limit_ms": move_time_seconds * 1000,
            "action": "TURN_SKIPPED"
        })
        return TimeoutResult(skipped=True)
```

**Hard rules for Layer 2:**
- **`asyncio.wait_for()` on every AI call** — no exceptions.
- **On timeout:** cancel the request, close any stream, skip the turn (per the previous timeout fix — a move-time timeout is a **turn skip**, never a win).
- **No retry after timeout.** The turn is over. The next turn gets a fresh budget.
- **No new warning message sent to the AI on timeout.** The AI is simply cut off. It will learn what happened on its next turn (via the timeout notice from `FULL_BOARD_AND_TIMEOUT_CONTEXT.md`).
- **Early completion is normal** — if the response arrives at 20s, accept it immediately. Do not wait for the full budget.

---

### Layer 3 — Human-facing: "few, spaced, milestone warnings — UI only"

The warnings go to the **spectator UI**, never into the AI's context. They exist so the human watching can feel the tension. They are **WebSocket display events**, not prompt injections.

#### 3.1 Warning schedule (exact — do not deviate)

Warnings are derived from the **move time**, not the total time. Compute thresholds once at turn start:

| Move time | Warnings at (one-time, in order) |
|---|---|
| ≥ 20 min | 5 min, 3 min, 1 min, 30 sec |
| 5 min – < 20 min | 3 min, 1 min, 30 sec |
| 1 min – < 5 min | 1 min, 30 sec |
| 30 sec – < 1 min | 30 sec only |
| < 30 sec | none |

**Reference implementation:**

```python
def get_warning_thresholds(move_time_seconds: int) -> list[int]:
    """Return the seconds-remaining thresholds where a warning fires.
    Each fires ONCE. Nothing fires after the 30-second mark."""
    m = move_time_seconds
    if m >= 1200:        # ≥ 20 min
        return [300, 180, 60, 30]
    elif m >= 300:       # 5–20 min
        return [180, 60, 30]
    elif m >= 60:        # 1–5 min
        return [60, 30]
    elif m >= 30:        # 30s–1min
        return [30]
    else:                # < 30s
        return []
```

**When move time is unlimited** (Mode 1 and Mode 3): Layer 3 is silent. No move-time warnings. (Total-time warnings, if the mode has a limited total time, are a separate concern — see Part 5.6.)

#### 3.2 Rules for Layer 3

- **One warning per threshold, ever.** The 30-second warning fires **once**. It does not fire again at 25, 20, 15, 10, 5.
- **Nothing after the 30-second mark.** Once the 30s warning has fired, the next event is either the move or the timeout skip — never another warning.
- **Track fired thresholds in a set** so a tick loop can't re-fire one.
- **Thresholds are per-turn** — reset on each new turn.
- **Warnings are WebSocket events to the UI only** — they NEVER touch the AI's context, the prompt, the model call, or the adapter.

#### 3.3 Warning event shape (WebSocket payload)

```json
{
  "event": "TIME_WARNING",
  "side": "black",
  "move_number": 14,
  "remaining_seconds": 30,
  "limit_seconds": 60,
  "message": "Black: 30 seconds remaining",
  "timestamp": "2026-…"
}
```

The UI displays this as a toast/banner + optional color change on the player's timer (green → yellow → red as thresholds pass). The event is **display-only**.

#### 3.4 Deduplication (critical)

```python
class TimeWarningScheduler:
    def __init__(self, move_time_seconds: int):
        self.thresholds = get_warning_thresholds(move_time_seconds)
        self.fired: set[int] = set()

    def tick(self, remaining_seconds: float) -> list[int]:
        """Return thresholds that should fire at this tick. Each fires once."""
        due = [t for t in self.thresholds
               if remaining_seconds <= t and t not in self.fired]
        for t in due:
            self.fired.add(t)
        return due
```

**The `fired` set is mandatory.** Without it, a 1-second tick loop fires the same warning repeatedly. This is the exact mechanism that broke the previous run.

---

## PART 4 — WHAT MUST BE REMOVED

Find and **delete** every code path that injects time warnings into the AI's context. Search the codebase for any of these patterns and remove them:

- Any `send_time_warning(adapter, …)` or equivalent
- Any mid-generation `adapter.inject_message("time remaining: X")`
- Any `on_time_warning` handler that calls `adapter.get_move()` again
- Any retry logic triggered by a time warning
- Any context append of "30 seconds left" / "you have X seconds" during an active generation
- Any separate API call whose purpose is to deliver a warning to the AI
- Any prompt re-build triggered by a tick event

**After removal, verify:** the AI's context is byte-for-byte identical from turn start until the move is produced or the deadline cuts it off. Grep the logs (`logs/model_calls/`) to confirm no turn contains more than one time-budget block.

If any such path is still reachable → the bug is not fixed.

---

## PART 5 — EDGE CASES (design for each)

### 5.1 Early submission (required behavior)
- **First valid move wins.** If the AI produces a legal move at 20s of a 60s budget, accept it immediately.
- Do not wait for the deadline. Do not "hold" the response.
- Cancel any remaining thinking / stream.
- The move is logged in Chess History with its actual `duration_ms`.
- This makes games snappier and gives the AI a reason to be decisive.

### 5.2 Multi-turn / agentic AI (tool calls, reflections)
If the AI is allowed multiple round trips within one move:
- **Pull, not push.** The AI may **query** "time remaining" at a turn boundary (a tool/endpoint it chooses to call).
- The system returns the current remaining seconds. **The AI decides** what to do with the number.
- **No unsolicited warnings.** The system never injects a warning the AI didn't ask for.
- **Hard deadline still enforced** by the harness — `asyncio.wait_for()` wraps the entire multi-turn sequence, not each sub-call.

### 5.3 Streaming responses
- The deadline is enforced by **closing the stream** at the cutoff.
- No mid-stream warning injection (the stream doesn't work that way).
- The AI already has its budget from prompt time.

### 5.4 The "hurry up" illusion
- The AI **cannot** "hurry up" mid-generation — it produces tokens at a fixed rate.
- The only pre-generation levers are **reasoning effort** and **model choice**.
- If the AI is consistently too slow, lower reasoning effort or pick a faster model **before** the move — not mid-move.
- The existing mid-game reasoning-effort change feature is the **correct** "hurry up" mechanism (it's a pre-generation control). Do not add a second, broken one.

### 5.5 Timeout = turn skip (connects to previous fix)
- When the deadline hits → **turn skipped** (not a win — per `BUGFIX_AND_ANTICHEAT.md` Part 1).
- The AI is cut off; no new warning is sent.
- On its next turn, the AI receives the self-timeout notice from `FULL_BOARD_AND_TIMEOUT_CONTEXT.md` Part 5.3 (with its most recent actual move, the board, and a fresh timer).
- The opponent receives the opponent-timeout notice (Part 5.2).

### 5.6 Total-time mode (Mode 3 / Mode 4)
- Layer 3's move-time warnings apply **only** when move time is limited.
- When **total time** is limited, a **separate** total-time warning schedule applies — and it also goes to the UI only, never to the AI:
  - Total ≥ 20 min → warn at 5 min, 3 min, 1 min, 30 sec
  - Same scaling as move-time warnings
  - Total-time expiry produces the `TOTAL_TIME_EXPIRED` game-over notice (per `FULL_BOARD_AND_TIMEOUT_CONTEXT.md` Part 5.6), never a move-timeout
- The AI receives its total-time budget **once** at game start, in the initial context. It does not receive mid-game total-time warnings in its prompt.

### 5.7 Mode 1 (unlimited move time)
- Layer 1: the budget block tells the AI the move time is **unlimited** ("There is no move-time deadline. Take the time you need, but do not stall indefinitely.").
- Layer 2: no `wait_for` timeout on move time. (The stall detector from Rule.md §"Stall Detection" still applies — 5 min idle → nudge, per the existing design.)
- Layer 3: silent (no move-time warnings).

### 5.8 Both players' clocks
- Only the **active player's** move timer runs.
- Warnings fire only for the active player.
- The inactive player's clock is paused and fires nothing.

---

## PART 6 — PROMPT ASSEMBLY (add to `build_turn_context`)

Insert the **time budget block** into the turn context in this position (extends the assembly order from `FULL_BOARD_AND_TIMEOUT_CONTEXT.md` Part 6):

```
1. [IF total-time expired] → Game-over notice
2. [IF move-time timeout occurred] → Opponent-timeout / self-timeout notice
3. [ALWAYS] Full board snapshot (FEN + ASCII + piece mapping + legal moves)
4. [ALWAYS] TIME BUDGET BLOCK (Part 3.1) ← NEW, one block, one time
5. [IF mid-game changes] → reasoning effort / backend swap / rule change
6. [IF comments] → opponent's last comment
7. [IF first turn of a new game] → previous-matches summary
8. Instruction: respond with JSON {"move": "<uci>", "comment": "<optional>"}
```

**Rules:**
- The time budget block appears **exactly once** per turn.
- It is **never** re-sent, appended, or duplicated mid-generation.
- For unlimited move time, the block states the deadline is unlimited (Part 5.7).

---

## PART 7 — VALIDATION (add to `FINAL_VERIFICATION.md`)

### 7.1 Removal checks
- [ ] Grep the codebase for any mid-generation time-warning injection → **zero** matches
- [ ] Grep the codebase for any `send_time_warning` / `inject_time` / `on_time_warning` → **zero** matches (or all removed)
- [ ] Inspect `logs/model_calls/` for 20 turns → every turn has **exactly one** time-budget block, never a second
- [ ] No AI call is retried or re-invoked because of a time warning

### 7.2 Deadline enforcement checks
- [ ] Every AI call is wrapped in `asyncio.wait_for(..., timeout=move_time_seconds)`
- [ ] On timeout → generation cancelled, turn skipped, `MOVE_TIMEOUT` event logged (no win)
- [ ] On early submission (before deadline) → move accepted immediately, `duration_ms` logged
- [ ] No retry after a timeout

### 7.3 Warning schedule checks
- [ ] Warning thresholds match the table in Part 3.1 exactly for each move-time bracket
- [ ] Each threshold fires **once** — the `fired` set prevents re-firing
- [ ] Nothing fires after the 30-second mark
- [ ] Warnings are sent **only** to the UI (WebSocket), never to the AI adapter
- [ ] Warnings are display-only — they do not modify game state, clocks, or the AI's context
- [ ] Mode 1 and Mode 3 (unlimited move time) produce **no** move-time warnings

### 7.4 End-to-end simulation (manual)
- [ ] Set move time to 60s. Play a game. Confirm: AI receives one budget block; warnings fire at 60s→30s only (per the 1–5 min bracket → actually 30s only for 30s–1min; for 60s the bracket is 1–5 min → 60s and 30s — confirm the exact bracket applies); AI produces a move without being disrupted
- [ ] Force a slow model with move time 30s → confirm the AI is cut off at 30s, turn skipped, no warnings injected, no retry
- [ ] Force a slow model with move time 20 min → confirm warnings fire at 5 min, 3 min, 1 min, 30 sec — each once — and the AI produces a move (or is cut off) without ever seeing a warning in its prompt
- [ ] Confirm a human watching sees toasts at the expected milestones
- [ ] Confirm the AI's prompt log for every turn contains exactly one time-budget block
- [ ] Mode 3 (limited total time, unlimited move time) → move-time warnings silent; total-time warnings fire on the UI only

### 7.5 Regression checks (must not break previous fixes)
- [ ] Move-time timeout still **skips the turn** (not a win) — per `BUGFIX_AND_ANTICHEAT.md`
- [ ] Timeout notices to both players still appear on their next turns — per `FULL_BOARD_AND_TIMEOUT_CONTEXT.md`
- [ ] Full board snapshot still present on every turn
- [ ] Dual histories still separate (timeout → event, not chess move)
- [ ] Mid-game reasoning-effort change still works (it's the *correct* "hurry up" control)

---

## PART 8 — IMPLEMENTATION CHECKLIST FOR THE AGENT

1. [ ] Search the codebase and **remove** every path that injects time warnings into the AI's context (Part 4)
2. [ ] Add the **time budget block** to `build_turn_context` (Part 3.1, Part 6)
3. [ ] Ensure every AI call is wrapped in `asyncio.wait_for(..., timeout=move_time_seconds)` (Part 3.2)
4. [ ] Implement `TimeWarningScheduler` with the `fired` dedup set and the exact thresholds table (Part 3.1, 3.4)
5. [ ] Wire `TimeWarningScheduler` to the **UI WebSocket only** — verify it never touches the adapter (Part 3.2, 3.3)
6. [ ] Implement early-submission acceptance (Part 5.1)
7. [ ] Handle Mode 1 unlimited move time (Part 5.7)
8. [ ] Handle Mode 3 / 4 total-time warnings separately (Part 5.6)
9. [ ] Add unit tests for `get_warning_thresholds` (all brackets) and `TimeWarningScheduler.tick` (each threshold fires once)
10. [ ] Add a test asserting the AI prompt contains exactly one time-budget block per turn
11. [ ] Add a test asserting no code path sends a time warning to an adapter
12. [ ] Re-run `FINAL_VERIFICATION.md` including Part 7 above
13. [ ] Only then re-ask for GitHub upload permission (per the Upload Permission Protocol in `double check everything before final and then ask.txt`)

---

## PART 9 — THE ONE-SENTENCE SUMMARY

> **Kill mid-generation warnings entirely. Give the AI one time-budget block at prompt time (budget + deadline + early-submit permission), enforce the deadline with `asyncio.wait_for()` in the harness (timeout = turn skip, no retry, no warning), and show the human a few spaced milestone warnings on the UI only — 5min/3min/1min/30s scaled to the move time, each firing once, nothing after 30s, never injected into the AI's context.**

Summary in one table

Audience	What they get   	When	      How
AI =	Time budget + deadline + early-submit permission	Once, at turn start	Prompt block

System	= Hard timeout → cancel → skip	At deadline	asyncio.wait_for()

Human = Milestone warnings	5m/3m/1m/30s (scaled)	WebSocket UI event

No mid-generation warnings. No repeated warnings. No warnings injected into the AI's context. No warnings after the 30-second mark.

