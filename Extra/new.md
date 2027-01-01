# CHESS ARENA — TIME-AWARE AI GENERATION, NON-INTERRUPTIVE CLOCK MANAGEMENT & HARD DEADLINE ENFORCEMENT

## ROLE

Act as a Principal Software Architect, Senior AI Infrastructure Engineer, Python Asyncio Specialist, Distributed Systems Engineer, LLM Integration Engineer, and Reliability Engineer.

Your task is to inspect, debug, and upgrade the existing Chess Arena application's clock-awareness and AI inference lifecycle.

The current implementation has a serious architectural problem: time warnings are repeatedly sent to AI models while they are generating responses. These messages disrupt inference, create competing requests, and can prevent an AI from submitting a legal chess move before its deadline.

Replace this behavior with a properly separated, non-interruptive architecture.

**The AI receives its time budget once. The system monitors and enforces the deadline independently. The human receives milestone notifications. Never interrupt an active AI generation merely to communicate a clock warning.**

This is an engineering task. Implement and test the actual system, not just its prompts or UI.

---

# 1. FIRST: INSPECT THE EXISTING APPLICATION

Before modifying anything:

1. Read the complete `Rule.md`.
2. Inspect the existing project architecture.
3. Identify the authoritative clock manager.
4. Inspect total-match-time implementation.
5. Inspect individual move-time implementation.
6. Inspect AI inference and streaming implementations.
7. Inspect provider adapters.
8. Inspect timeout and cancellation handlers.
9. Inspect WebSocket or equivalent frontend event delivery.
10. Inspect the existing AI prompt-generation system.
11. Inspect the current retry and recovery mechanisms.
12. Inspect existing automated tests.

Identify exactly where repeated warnings are currently generated and how they reach AI providers.

Determine whether the application uses Python asyncio, another asynchronous runtime, or a hybrid architecture.

If Python asyncio is used, prefer its appropriate timeout and cancellation mechanisms, including `asyncio.wait_for()` where suitable.

If another runtime is used, implement equivalent functionality using its native asynchronous primitives.

Do not rewrite the entire application unnecessarily.

Preserve existing chess functionality, provider integrations, timeout-skip rules, full-board awareness, and anti-cheat architecture.

---

# 2. CORE ARCHITECTURE — THREE INDEPENDENT RESPONSIBILITIES

Strictly separate three responsibilities.

## A. AI: TIME-AWARE MOVE GENERATION

The AI receives one initial time-budget instruction when its turn begins.

It receives:

- Total match time remaining.
- Individual move-time allowance.
- Effective generation deadline.
- Current player.
- Complete authoritative chessboard.
- Current legal moves.
- Latest chess history.
- Relevant timeout and application events.
- Reasoning-effort configuration.
- Instruction to submit a legal move immediately when ready.

The AI must be instructed to prioritize a valid legal move over explanations, commentary, or unnecessary output.

It must be allowed to submit a move before its allocated time expires.

The AI must not wait until the deadline.

## B. SYSTEM: INDEPENDENT DEADLINE SUPERVISION

The application independently monitors actual elapsed time.

It must:

- Track turn start time.
- Calculate remaining time.
- Enforce the configured deadline.
- Detect valid move submission.
- Cancel inference when its effective deadline expires.
- Reject stale responses.
- Apply the appropriate timeout rule.

The clock manager must operate independently of AI generation.

## C. HUMAN: MILESTONE NOTIFICATIONS

Only human-facing UI notifications receive the time-warning events.

Use WebSocket events or the existing equivalent real-time communication mechanism.

The AI inference pipeline must not receive these warning notifications.

---

# 3. AI RECEIVES TIME INFORMATION EXACTLY ONCE PER TURN

At the beginning of every AI turn, construct a complete initial time-budget instruction.

Do not send subsequent clock warnings into the active inference request.

Example:

```text
CHESS ARENA — TURN TIME BUDGET

Player: Black

Total match time remaining: 04:30
Individual move-time allowance: 01:00

Your effective move deadline is governed by the
application's authoritative clock manager.

You have up to 60 seconds for this turn, subject
to the remaining overall match deadline.

You are permitted and encouraged to submit your
legal move immediately when you have selected it.

Do not wait until your time is nearly exhausted.

PRIORITY:
1. Analyze the complete current chessboard.
2. Select a genuinely legal chess move.
3. Submit the move as soon as you are ready.
4. Do not delay the move for explanations,
   commentary, or additional optional output.

The application will enforce the deadline independently.
```

This is an illustrative prompt block.

Generate actual timing values dynamically from the authoritative clock.

### Mandatory behavior

- Send this information once at turn initialization.
- Never append repeated time warnings during generation.
- Never inject clock-warning messages into the model's conversation.
- Never cancel a valid inference simply because a warning threshold was crossed.
- Never start duplicate generations because a warning event occurred.
- Never reset the clock merely because an inference request was retried for a genuine provider failure.

When a new AI turn begins, generate a fresh time-budget instruction.

---

# 4. HUMAN WARNING SYSTEM — EXACTLY FOUR MILESTONES

Implement the following warning schedule for a 20-minute total match:

| Remaining total time | Notification |
|---|---|
| 5 minutes | First warning |
| 3 minutes | Second warning |
| 1 minute | Third warning |
| 30 seconds | Final warning |

No other warning thresholds must be generated.

Specifically, do not generate additional warnings at:

- 50 seconds.
- 20 seconds.
- 15 seconds.
- 10 seconds.
- 5 seconds.
- 1 second.
- Any continuously repeated interval.

**There must be exactly four warning milestones for a 20-minute match.**

## A. Warning delivery

Send warnings only to the human-facing application interface.

Use the existing WebSocket infrastructure or implement an appropriate real-time channel.

Suggested event structure:

```json
{
  "type": "MATCH_TIME_WARNING",
  "threshold_seconds": 300,
  "remaining_seconds": 300,
  "message": "5 minutes remaining.",
  "match_id": "match_id",
  "event_id": "unique_event_id"
}
```

Generate actual values at runtime.

Do not send this event to the AI model.

Do not append it to an active AI conversation.

Do not use it to trigger inference cancellation or resubmission.

## B. Exactly-once notification behavior

Each warning milestone must be delivered only once per match.

Implement:

- Unique warning IDs.
- Per-match fired-threshold tracking.
- Idempotent event delivery.
- Persistent or recoverable warning state where appropriate.

A WebSocket reconnection must not generate the same warning again.

A frontend refresh must not cause old warnings to be replayed as new events.

A timer update must not repeatedly emit a warning just because the remaining time is below its threshold.

## C. Scaled schedules for different total-time configurations

The 20-minute schedule is the baseline.

For other total-match durations, adapt the schedule sensibly:

- Do not generate warnings for thresholds that were already passed when the match started.
- Preserve the intended warning order.
- Keep the 30-second milestone as the final warning when applicable.
- Do not invent additional final countdown warnings below 30 seconds.
- For very short matches, show only meaningful milestones that fit their duration.
- Avoid duplicate or simultaneous thresholds after scaling.

Examples:

| Total match duration | Warning milestones |
|---|---|
| 20 minutes | 5m, 3m, 1m, 30s |
| 10 minutes | 5m, 3m, 1m, 30s |
| 5 minutes | 3m, 1m, 30s |
| 3 minutes | 1m, 30s |
| 1 minute | 30s |

Allow this schedule to be configured internally without introducing excessive warnings.

If a match starts with less time remaining than an earlier milestone, do not fire all missed warnings immediately.

Only future threshold crossings should generate notifications.

---

# 5. ZERO MID-GENERATION WARNINGS

This requirement is absolute.

Once AI inference starts:

- Do not send another clock message.
- Do not update its prompt.
- Do not append new system messages.
- Do not inject new user messages.
- Do not send another inference request merely to communicate remaining time.
- Do not cancel the request when a human warning threshold is reached.
- Do not restart the model because the clock crossed 5 minutes, 3 minutes, 1 minute, or 30 seconds.

The AI's initial time budget remains the time information supplied for that generation.

The application independently tracks how much time has elapsed.

A warning event is a frontend notification, not a model instruction.

Do not mistake actual timeout cancellation for warning delivery.

---

# 6. AUTHORITATIVE DEADLINE CALCULATION

Use one authoritative clock manager.

Use a monotonic clock for elapsed time and deadline calculations.

Do not rely on:

- Browser countdown values.
- Frontend intervals.
- Client-side timestamps.
- Model estimates of elapsed time.
- Wall-clock changes.

At the beginning of each turn, calculate:

- Turn start timestamp.
- Move deadline, when move time is limited.
- Overall match deadline, when total time is limited.
- Effective inference deadline.

The effective inference deadline must respect all active limitations.

Conceptually:

`effective_deadline = min(move_deadline, match_deadline)`

Only include deadlines that are enabled.

If both time limits are unlimited, there is no chess deadline.

If only total time is limited, the match deadline governs.

If only move time is limited, the move deadline governs.

If both are limited, whichever deadline arrives first governs the active inference.

Recalculate the effective remaining budget immediately before submitting the AI request.

Do not grant the model more time than the actual remaining match permits.

---

# 7. HARD TIMEOUT — INDEPENDENT OF AI GENERATION

The clock manager must enforce timeouts independently.

Do not rely on the model voluntarily stopping when its time is up.

For a Python asyncio backend, use an appropriate pattern such as:

```python
async def generate_move_with_deadline(
    generate_task,
    deadline,
):
    remaining = deadline - time.monotonic()

    if remaining <= 0:
        raise asyncio.TimeoutError()

    return await asyncio.wait_for(
        generate_task,
        timeout=remaining,
    )
```

This is illustrative pseudocode. Adapt it to the existing task lifecycle and state-management architecture.

The authoritative controller must coordinate the timeout with move acceptance so that only one event can win the race.

### When the effective move deadline expires

1. Mark the active inference as expired.
2. Request cancellation of the AI task.
3. Abort the active HTTP request or streaming connection.
4. Close the response stream.
5. Release local resources.
6. Invalidate the request ID.
7. Reject late responses.
8. Commit exactly one timeout event.
9. Apply the existing timeout-skip rule.
10. Activate the opponent.
11. Give the opponent a fresh move-time allowance.
12. Continue the match normally.

**Individual move-time expiration must skip the current turn, not automatically terminate the match.**

An overall match deadline is a separate mechanism and must end the match according to the existing match-result rules.

If both deadlines coincide, the overall match deadline takes precedence.

### Important cancellation limitation

Cancelling an asyncio task does not guarantee that remote GPU inference immediately stops.

Use the provider's actual request-abort or stream-cancellation mechanism where available.

Invalidate all old request IDs regardless of whether remote cancellation succeeds.

A response from an expired request must never commit a chess move.

---

# 8. MOVE-FIRST GENERATION — PRIORITIZE LEGAL MOVE SUBMISSION

The model should not have to finish a long explanation before the application can accept its move.

Separate chess move generation from optional output.

### Primary response

The primary inference task should return only the proposed chess move.

For example:

```text
MOVE: e2e4
```

Use the appropriate structured output or constrained-response mechanism supported by each provider.

The response must be easy to parse.

Where streaming is supported, detect a complete, independently parseable move response and immediately pass it to the authoritative move validator.

Once a valid move is received and committed:

- Stop the active move clock.
- Cancel any remaining optional generation associated with that turn.
- Do not wait for commentary.
- Update the board.
- Start the opponent's turn.

Optional explanations and comments may be generated separately, but must never block the move.

Do not assume that the first token is a complete move.

Do not parse incomplete JSON fragments as valid moves.

Do not accept a move until its complete representation has been received and validated.

### Move validation

Every proposed move must pass:

- Request-ID validation.
- Turn-ID validation.
- Active-player validation.
- Board-version validation.
- Legal-move validation.
- Deadline validation.
- Atomic state commitment.

A strategically poor but legal move must still be accepted.

---

# 9. PROVIDER AND STREAMING RELIABILITY

Apply this architecture across every supported provider:

- Ollama.
- LM Studio.
- OpenRouter.
- Token Harbor.
- Custom OpenAI-compatible endpoints.
- Google Colab.
- Remote GPU servers.
- Other existing adapters.

Support:

- Streaming and non-streaming responses.
- Connection failures.
- Provider errors.
- Delayed first tokens.
- Partial network chunks.
- Incomplete responses.
- Request cancellation.
- Stale-response rejection.
- Resource cleanup.

Do not assume every provider supports identical streaming or cancellation behavior.

Implement provider-specific cancellation adapters where necessary.

Do not fabricate successful completion if a request times out.

If a provider cannot reliably abort remote generation, document that limitation while ensuring its output can no longer affect the game.

---

# 10. TOTAL-TIME AND MOVE-TIME RULE SEPARATION

Preserve the application's four existing clock modes.

### Mode A: Unlimited total time + unlimited move time

- No chess deadline.
- No move-time timeout.
- AI gets an unlimited chess time budget.
- Operational reliability monitoring remains available.
- Human warning milestones are disabled.

### Mode B: Unlimited total time + limited move time

- AI receives the current move-time budget once.
- System enforces the individual move deadline.
- Timeout skips the current turn.
- Opponent receives a fresh move allowance.
- No overall-time warnings.

### Mode C: Limited total time + unlimited move time

- AI receives remaining total match time once.
- The overall deadline is enforced independently.
- Four human warnings are generated according to the configured schedule.
- At total-time expiration, terminate the match and apply existing captured-piece result rules.

### Mode D: Limited total time + limited move time

- AI receives both remaining budgets once.
- Effective inference deadline respects whichever deadline arrives first.
- Individual move-time expiration skips only the current turn.
- Overall match-time expiration ends the match.
- Human receives only the one-time milestone warnings.

Do not combine all timeout types into one generic handler.

---

# 11. TIMING MUST NOT DEPEND ON UI OR GENERATION LATENCY

The frontend may display a continuously updating countdown.

However, the displayed value is informational.

The backend or authoritative game controller decides when a deadline is reached.

The countdown should not be driven by AI streaming events.

The clock must continue running even when:

- The thinking panel is closed.
- The browser UI is rendering animations.
- The AI streams slowly.
- A provider is temporarily disconnected.
- The human switches application tabs.
- The WebSocket reconnects.

The clock manager must never stop simply because a frontend component unmounts.

---

# 12. OPTIONAL AI TIME-BUDGET ADAPTATION

Support an optional, transparent adaptive reasoning feature if the existing architecture allows it.

The application may use historical provider latency and remaining time to recommend different reasoning settings for future requests.

For example:

- Plenty of time: use the selected reasoning effort.
- Limited time: recommend a faster setting.
- Very little time: prioritize quick legal move generation.

However:

- Never silently change the user's selected reasoning effort.
- Never claim a reasoning setting changed unless it was actually applied.
- Never cancel an active generation solely to change reasoning effort because a warning threshold was crossed.
- Apply approved configuration changes to a future request or an explicitly user-requested cancellation.

This is optional. Correct deadline enforcement has higher priority.

---

# 13. REQUIRED TESTING

Do not consider the implementation complete until the following tests have actually been executed.

## A. Warning-system tests

For a 20-minute match:

- Exactly one warning at 5 minutes.
- Exactly one warning at 3 minutes.
- Exactly one warning at 1 minute.
- Exactly one warning at 30 seconds.
- No warning at 50 seconds.
- No warning at 20 seconds.
- No warning at 10 seconds.
- No warning at 5 seconds.
- No repeated warnings.
- No warnings after the final 30-second milestone.

Test short and long match configurations.

Test WebSocket disconnect and reconnect.

Test browser refresh.

Verify warnings are not duplicated.

## B. AI non-interruption tests

Simulate an AI generation lasting longer than five minutes.

Verify:

- No clock warning is injected.
- No additional prompt is submitted.
- No duplicate generation begins.
- No inference cancellation occurs when a milestone is crossed.
- The original request remains active.
- The AI can submit a legal move normally.

Test at every warning threshold.

## C. Deadline tests

Test:

- Valid move just before deadline.
- Move submitted at the deadline boundary.
- No move before deadline.
- Slow streaming response.
- No first token.
- Stuck generation.
- Cancellation.
- Late response after cancellation.
- Total deadline before move deadline.
- Move deadline before total deadline.
- Both deadlines coinciding.
- Unlimited move time.
- Unlimited total time.

Use a fake/controllable monotonic clock rather than waiting real minutes.

## D. Move-first tests

Test:

- Valid structured move.
- Valid streamed move.
- Partial move output.
- Malformed move.
- Illegal move.
- Extra commentary before move.
- Optional commentary delayed after move.
- Move accepted without waiting for explanation.

## E. Provider cancellation tests

Test cancellation for each provider adapter.

Verify:

- Local request cancellation.
- HTTP stream abortion.
- Remote cancellation where supported.
- Resource cleanup.
- Stale-response rejection.
- No duplicate move commitment.

## F. Chess regression tests

Verify:

- Correct timeout skipping.
- No timeout victory from an individual move deadline.
- Opponent receives a fresh move-time allowance.
- Overall match time remains continuous.
- Complete board state remains correct.
- AI receives fresh position context on its next turn.
- No illegal moves are accepted.

---

# 14. PERFORMANCE AND RELIABILITY

The clock manager must remain independent of inference generation.

Use:

- Monotonic deadlines.
- Asynchronous execution.
- Controlled concurrency.
- Atomic move commitment.
- Cancellation tokens.
- Request-ID validation.
- Bounded resource usage.
- Idempotent warning events.
- Reliable WebSocket event delivery.

Avoid:

- Continuous warning-message generation.
- Repeated prompt reconstruction.
- Excessive polling.
- Duplicate AI requests.
- Infinite retry loops.
- Unnecessary cancellation.
- Blocking network calls.
- Holding locks during inference.
- Frontend-dependent timeout enforcement.

Do not let optional explanations, commentary, or thinking-panel rendering delay a legal move.

---

# 15. FINAL VERIFICATION

After implementation:

1. Inspect the complete clock lifecycle.
2. Inspect every warning-generation path.
3. Verify that no warning reaches an AI request.
4. Verify that only four human milestones are used for a 20-minute match.
5. Verify scaled schedules for other durations.
6. Verify independent hard deadline enforcement.
7. Verify cancellation and stale-response protection.
8. Verify move-first acceptance.
9. Verify total-time versus move-time behavior.
10. Run all relevant automated tests.
11. Run actual AI-vs-AI matches where provider access is available.
12. Inspect backend logs and browser console.
13. Verify that all existing Chess Arena features still work.

Update the existing progress documentation.

Provide a final report covering:

- Root cause of repeated AI warnings.
- Warning-system changes.
- AI turn-start time-budget implementation.
- Hard deadline implementation.
- Cancellation behavior.
- Move-first implementation.
- Provider limitations.
- Test results.
- Remaining issues.

Do not claim success without actual verification.

Do not rewrite unrelated application modules unnecessarily.

Do not publish to GitHub without separate explicit user permission.

---

# FINAL NON-NEGOTIABLE RULES

1. AI receives its time budget and deadline instructions once at turn start.
2. AI receives permission and encouragement to submit a move immediately when ready.
3. No mid-generation clock warnings.
4. No repeated warnings.
5. No warnings injected into AI context.
6. No warning-triggered inference cancellation.
7. Human receives the 5m, 3m, 1m, and 30s milestones for a 20-minute match.
8. The human warning system generates no additional countdown warnings after 30 seconds.
9. The system independently enforces the actual hard deadline.
10. Expired AI requests are cancelled and invalidated.
11. A move-time timeout skips the current turn without ending the match.
12. An overall match timeout ends the match according to existing rules.
13. A legal move is committed immediately when received and validated, without waiting for optional explanations.
14. The authoritative clock, not the AI or frontend, determines timeout events.

## THE ENGINEERING PRINCIPLE

Do not make the AI repeatedly react to a clock it cannot continuously observe.

Give it a clear time budget once.

Let it think and generate without interruption.

Let the system monitor the deadline independently.

Let the human interface provide the appropriate warnings.

**AI thinks. System supervises. Human observes. No unnecessary interference.**

Implement this architecture in the actual Chess Arena project, execute the tests, fix the discovered bugs, and verify the final behavior.






Summary in one table

Audience	What they get   	When	      How
AI =	Time budget + deadline + early-submit permission	Once, at turn start	Prompt block

System	= Hard timeout → cancel → skip	At deadline	asyncio.wait_for()

Human = Milestone warnings	5m/3m/1m/30s (scaled)	WebSocket UI event

No mid-generation warnings. No repeated warnings. No warnings injected into the AI's context. No warnings after the 30-second mark.




