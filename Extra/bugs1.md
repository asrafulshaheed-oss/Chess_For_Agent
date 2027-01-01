# CHESS ARENA — CRITICAL BUG FIXES, TURN-TIMEOUT REENGINEERING, ANTI-CHEAT HARDENING & LIVE REASONING CONTROL

## ROLE

Act as a Principal Software Architect, Senior Chess Engine Developer, AI Systems Engineer, Concurrency Specialist, Cybersecurity Engineer, and Professional Software Debugging Engineer.

The Chess Arena project has been implemented, but several important bugs and behavioral problems have been discovered.

Your responsibility is to inspect the actual existing implementation, identify the root causes, fix the bugs, strengthen security, and verify that the application behaves correctly.

This is a debugging and engineering task, not a request to rebuild the entire application.

**Preserve all existing working features. Do not unnecessarily rewrite the project.**

The three primary objectives are:

1. Correct the move-timeout behavior.
2. Implement a reliable anti-cheat system that prevents AI manipulation while allowing every genuinely legal chess move.
3. Make reasoning-effort changes possible during an active match.

---

# 1. FIRST ACTION — INSPECT THE EXISTING PROJECT

Before modifying anything:

1. Read the complete `Rule.md`.
2. Read the original Chess Arena specification.
3. Inspect the existing project architecture.
4. Inspect the chess engine implementation.
5. Inspect the game-state controller.
6. Inspect the clock manager.
7. Inspect AI provider adapters.
8. Inspect model configuration and reasoning-effort handling.
9. Inspect asynchronous request handling.
10. Inspect the existing anti-cheat and move-validation mechanisms.
11. Inspect existing tests and progress reports.

Identify the actual causes of the reported bugs.

Do not assume that the frontend is responsible for a problem that might originate in the backend, chess engine, or clock manager.

Do not assume that the backend is responsible for a problem that might originate in frontend state synchronization.

Follow the actual execution path.

All development must respect the existing `Rule.md`, especially its project-directory restrictions, reliability requirements, progress reporting, and final verification requirements.

---

# 2. CRITICAL BUG: MOVE-TIMEOUT MUST NOT END THE MATCH

## Current incorrect behavior

The application currently displays messages similar to:

`White wins — opponent ran out of move time.`

This behavior is incorrect for the requested Chess Arena rules.

The application is incorrectly treating an individual move-time expiration as an entire match loss.

**Fix this at the authoritative game-controller and clock-manager level, not merely by changing the displayed message.**

## Required new behavior: AUTOMATIC TURN SKIPPING

When an individual player exceeds their configured move-time limit, that player must lose only their current opportunity to move.

The match must continue.

### Example scenario

Suppose:

- White is playing.
- Black is the AI opponent.
- Each move has a 60-second limit.

Black receives its turn.

Black thinks for 60 seconds but fails to submit a valid legal move.

Expected behavior:

1. The move timer expires.
2. The current Black inference/request is cancelled safely.
3. Any unfinished streaming response is closed.
4. Black's current turn is marked as skipped due to timeout.
5. No chess piece is moved.
6. No opponent piece is captured.
7. No winner or loser is declared.
8. The board position remains unchanged.
9. The active turn switches to White.
10. White receives a fresh 60-second move-time allowance.
11. White can make a legal move normally.
12. After White makes a legal move, Black becomes the active player again.
13. Black receives a completely fresh 60-second move-time allowance.
14. The match continues normally.

This behavior must repeat for the entire game.

### Another example

Black times out.

White times out.

Black makes a legal move.

White makes a legal move.

Black times out again.

White plays.

Black receives another fresh move timer.

No move-time timeout should independently terminate the match.

### Core rule

**Move-time expiration = skip current turn, not lose match.**

This applies consistently to AI and human players.

Do not make one timeout rule for AI and another for humans.

---

# 3. SEPARATE MOVE-TIMEOUT FROM TOTAL-MATCH TIMEOUT

The application has four existing clock configurations.

Preserve their behavior, but correct their interaction.

## Configuration A: Unlimited total time + Unlimited move time

No move deadline.

No automatic timeout skipping should occur.

The match continues normally until a genuine terminal condition.

## Configuration B: Unlimited total time + Limited move time

Individual turn expiration skips the active player's turn.

The opponent receives the next turn.

No timeout victory or timeout defeat is declared.

The game continues.

## Configuration C: Limited total time + Unlimited move time

No individual turn expiration.

When the overall match deadline expires, preserve the existing overall-time result calculation:

- Player who captured more pieces wins.
- Equal captured-piece counts result in a draw.

## Configuration D: Limited total time + Limited move time

Two independent mechanisms operate:

**Individual move-time expiration:**

- Skip only the current turn.
- Do not end the match.
- Give the opponent a fresh move-time allowance.

**Overall match-time expiration:**

- End the match.
- Calculate the result according to the existing captured-piece rule.

The total-time clock must continue running during skipped turns.

A skipped turn must never reset the overall match timer.

### Critical separation

Never use a single timeout handler for both move-time expiration and overall-match expiration.

Create distinct, clearly defined event handlers and result-processing logic.

A move timeout is a turn-management event.

An overall timeout is a match-termination event.

---

# 4. IMPLEMENT TURN SKIPPING WITHOUT CORRUPTING CHESS STATE

The timeout mechanism requires special care.

A skipped turn is not an AI-generated chess move.

It is an application-level game event.

Implement a separate trusted event such as:

`MOVE_TIMEOUT_SKIP`

When this event occurs:

- Preserve all piece locations.
- Preserve all captured-piece counts.
- Preserve castling rights.
- Preserve the existing board position.
- Switch the active side.
- Clear en passant rights because the entitled turn has expired.
- Preserve the integrity of move history.
- Preserve actual chess-move counters.
- Record the skipped turn separately.
- Start the opponent's fresh move timer.

Do not invent a UCI move.

Do not submit an illegal null move as if it were a normal player move.

Do not add fake moves to PGN.

Maintain two distinct histories:

1. Actual accepted chess moves.
2. Application events, including skipped turns, provider changes, clock changes, and cancellations.

Maintain a reliable turn sequence independent of the standard chess move number.

The system must correctly track whose turn it is even when several consecutive turn-skipping events occur.

### Chess engine integration

The authoritative chess engine must remain responsible for generating and validating real chess moves.

Implement the timeout skip as a controlled, explicit state transition supported by the game controller.

Ensure the engine is synchronized with the new active player.

If the engine represents side-to-move in FEN, update it through the correct supported mechanism.

Do not manually alter unrelated internal engine fields.

Document the custom timeout-skipping rule because it differs from standard competitive chess.

### Terminal-state handling

After a skipped turn, reevaluate the active game position.

Handle:

- Check.
- Checkmate.
- Stalemate.
- Repetition.
- Insufficient material.
- Applicable draw conditions.

The active player must still be allowed to make valid legal moves.

A skipped turn must not itself create a fake checkmate or automatic winner.

If the new active position is genuinely terminal according to the implemented game rules, handle it correctly.

---

# 5. PREVENT TIMEOUT RACE CONDITIONS

This issue is especially important for AI-vs-AI games.

Suppose:

- An AI request is still generating.
- Its timer expires.
- The game switches sides.
- The old AI response arrives one second later.

The old response must never modify the board.

Implement:

- Unique request IDs.
- Unique turn IDs.
- State-version checks.
- Cancellation tokens.
- Atomic move commitment.
- Timeout ownership.
- Stale-response rejection.

Before accepting an AI response, verify:

1. Its request ID is still active.
2. Its turn ID is still current.
3. Its provider configuration is still valid for that request.
4. Its state version matches the authoritative game state.
5. The correct player still owns the active turn.
6. The current time has not exceeded the authoritative deadline.
7. The proposed move remains legal.

Use an atomic operation to resolve the race between an accepted move and a timeout.

Only one can win:

- Either a valid move is accepted before the deadline.
- Or the timeout event is committed and the turn is skipped.

Never allow both to happen.

Use monotonic time for deadline calculations.

Do not depend on frontend countdown values to determine whether an AI move arrived in time.

---

# 6. ANTI-CHEAT SYSTEM — TRUSTED CHESS ENGINE, UNTRUSTED AI

Build a strict security boundary between AI models and the Chess Arena application.

AI models are players, not application administrators.

They are allowed to propose legal chess moves.

They are not allowed to modify the game itself.

## 6.1 What an AI agent may do

An AI may:

- Receive the current position.
- Receive relevant legal move information.
- Analyze the position.
- Choose a legal move.
- Submit a move proposal.
- Provide an optional explanation.
- Provide an optional short comment.
- Receive opponent comments.
- Receive historical match summaries.

That is the permitted interaction.

## 6.2 What an AI agent must NEVER be allowed to do

AI models must never be allowed to:

- Modify application source code.
- Rewrite chess-engine logic.
- Change the board directly.
- Move pieces through DOM manipulation.
- Change piece positions through CSS or frontend scripting.
- Generate ghost pieces.
- Create pieces.
- Duplicate pieces.
- Delete pieces.
- Capture pieces without a legal move.
- Modify captured-piece counts.
- Change whose turn it is.
- Reset clocks.
- Extend their own clock.
- Skip an opponent's turn arbitrarily.
- Undo accepted moves.
- Rewrite historical moves.
- Alter the game result.
- Modify the authoritative database.
- Change application settings without user authorization.
- Access the host filesystem.
- Execute shell commands.
- Read private application source through an attached tool.
- Obtain unrestricted administrative APIs.
- Access API keys or other secrets.

The AI must not receive tools that provide unrestricted filesystem, shell, code-execution, or database access.

Its only game-state-changing capability must be the trusted move-submission interface.

## 6.3 Trusted move-submission interface

Every AI move must pass through one authoritative interface.

Example:

`submit_move(request_id, turn_id, move_uci)`

The exact implementation can differ, but the design must enforce:

1. Request authentication.
2. Active-turn ownership.
3. Request-ID verification.
4. Turn-ID verification.
5. State-version verification.
6. UCI parsing.
7. Active-player verification.
8. Legal move validation.
9. Atomic commitment.
10. Immutable audit logging.

The model must never communicate directly with the underlying chessboard state.

It must not be able to submit arbitrary state transitions.

## 6.4 Legal move validation — NEVER OVERBLOCK

This is critical.

Anti-cheat must not become an excuse to reject legitimate chess moves.

**Every genuinely legal move must remain available to the active player.**

Generate legal moves from the actual authoritative position.

Accept a proposed move whenever all the following conditions hold:

- It is the active player's turn.
- It is a valid move representation.
- It belongs to the legal-move set.
- It is submitted through the authorized active request or player interface.
- It passes the current state-version checks.

Do not reject a move merely because:

- It is unusual.
- It is aggressive.
- It sacrifices a queen.
- It is considered strategically bad.
- A different move has a higher engine evaluation.
- The model has previously played differently.
- An AI detection heuristic considers it suspicious.

Anti-cheat must protect rules and application integrity, not control the player's chess strategy.

Allow all legal moves, including:

- Castling.
- En passant.
- Underpromotion.
- Sacrifices.
- Unexpected tactical moves.
- Unusual legal openings.

Do not use Stockfish evaluation or arbitrary heuristics as a move-acceptance filter.

The chess engine decides legality, not strategic quality.

## 6.5 Prevent ghost moves and visual manipulation

The UI must be derived from the authoritative chess position.

CSS animations may visually move pieces, but they must never alter the underlying board.

The application must not accept piece positions directly from model-generated HTML, JavaScript, CSS, or screenshots.

Use the trusted engine state as the single source of truth.

When an animation completes, the rendered board must still match the authoritative state.

If a UI mismatch occurs:

1. Detect it.
2. Re-render from authoritative state.
3. Log the inconsistency.
4. Do not commit a move based on the incorrect visual position.

No AI-generated script should ever be executed in the application.

## 6.6 Independent anti-cheat audit log

Record:

- Accepted moves.
- Rejected illegal moves.
- Unauthorized requests.
- Stale requests.
- Invalid player ownership.
- Timeout skips.
- Provider changes.
- Clock changes.
- Undo events.
- Administrative actions.

The AI must not be able to modify or delete these records.

Verify that rejected moves leave the authoritative state unchanged.

### Important security limitation

Do not falsely claim that source code inside a browser-based `index.html` can be hidden from everyone. Browser-delivered JavaScript is inspectable.

For genuine protection against a malicious client or external user manipulating the application, place authoritative game state, move validation, clock decisions, and audit-log authority on the trusted backend.

For local-only static operation, implement the strongest possible application-level separation and clearly document that it does not provide the same tamper resistance as a trusted server.

---

# 7. REASONING EFFORT MUST BE CHANGEABLE DURING AN ACTIVE GAME

This is a required feature.

The user must be able to change an AI player's reasoning effort without restarting the game.

For example:

- Low to Medium.
- Medium to High.
- High to Extra High.
- Auto to a supported explicit level.
- One provider-specific level to another.

The feature must work independently for White and Black.

## 7.1 UI requirements

During an active match:

1. Open the relevant AI player's settings.
2. Show the currently selected model and provider.
3. Display supported reasoning-effort options.
4. Allow the user to select another supported level.
5. Provide an Apply button or clearly defined immediate-application behavior.
6. Show the effective reasoning configuration.

The user must not need to restart the game.

## 7.2 Apply reasoning changes during generation

Support reasoning changes even while the selected AI is thinking.

Implement two possible behaviors:

**Option A — Apply to next turn**

Preserve the current inference and use the new effort setting for the next request.

**Option B — Apply immediately**

1. Cancel the current inference.
2. Close the old stream.
3. Preserve the current chess position.
4. Preserve the current active player.
5. Preserve the actual remaining move time.
6. Update the reasoning configuration.
7. Invalidate the old request ID.
8. Submit a new inference request with the updated reasoning setting.
9. Reject any response from the previous request.
10. Accept only one legal move.

Never reset the move clock simply because reasoning effort changed.

Never reset the total match timer.

Never accidentally make two moves during the same turn.

If the new reasoning level is unsupported, explain that it cannot be applied.

## 7.3 Provider-specific reasoning mapping

Different providers expose different reasoning interfaces.

Do not assume every model supports the same parameter.

Implement capability-aware mapping.

For every active model:

- Determine supported reasoning options.
- Map the selected option to the provider's correct request parameter.
- Validate that the provider actually accepts it.
- Record the effective setting.
- Show the actual active setting to the user.

Do not claim that the model switched to High reasoning if the request was never configured accordingly.

Do not silently ignore unsupported reasoning parameters.

## 7.4 Reasoning configuration persistence

Preserve the reasoning configuration for:

- The current match.
- The selected player profile.
- Future games when the user has chosen to save it.

Changing White's reasoning must not accidentally change Black's configuration.

Changing a model or provider must trigger fresh capability detection.

---

# 8. THINKING AND MOVE-TIMEOUT INTEGRATION

The existing live thinking/activity interface must work correctly with the corrected timeout mechanism.

During AI inference, show:

- Current request status.
- Elapsed thinking time.
- Remaining move time, when enabled.
- Streaming state.
- Retry state.
- Cancellation state.
- Current reasoning setting.
- Last verifiable model output.

When the deadline expires:

- Mark the request as timed out.
- Cancel the request.
- Stop accepting its future output.
- Display a clear timeout notification.
- Record the skipped turn.
- Activate the opponent.

Do not leave the UI displaying "Thinking..." after the turn has been skipped.

Do not allow a cancelled AI model to submit an old move.

Do not let the thinking panel block the game.

Never fabricate hidden chain-of-thought.

Only show reasoning or progress actually exposed by the provider, alongside clearly identified request lifecycle information.

---

# 9. COMMENTARY AND OTHER EXISTING FEATURES MUST REMAIN OPERATIONAL

Preserve the optional commentary system.

Ensure:

- Comments remain optional.
- The ten-word maximum is enforced.
- Invalid comments cannot invalidate a legal move.
- Opponent comments reach the next AI context.
- Timeout notifications do not become fake AI comments.
- Commentary generation does not block move generation.
- Commentary tasks cannot modify board state.

Preserve post-match reviews and persistent historical match memory.

A skipped turn must also be included in match event history so future reviews understand why a player missed an opportunity.

Do not count a skipped turn as a captured piece or an actual chess move.

---

# 10. AUTOMATED TESTING — REQUIRED

Do not declare the bugs fixed without executing tests.

## A. Move-timeout tests

Test the following cases using a controllable clock:

1. Black times out: White becomes active.
2. White times out: Black becomes active.
3. Black times out twice in different turns.
4. White times out twice in different turns.
5. Both players time out consecutively.
6. A player makes a valid move after the opponent times out.
7. A player times out while the opponent is thinking.
8. An AI request is cancelled on timeout.
9. A delayed response arrives after timeout.
10. The delayed response is rejected.
11. Board positions remain unchanged during skips.
12. Captured-piece counts remain unchanged during skips.
13. No winner is declared solely because of move-time expiration.
14. Total match time continues during skipped turns.
15. Overall match-time expiration still ends the game correctly.
16. Unlimited-move-time configuration never triggers move-time skips.
17. Human and AI players follow the same move-time rules.

## B. Chess correctness tests

Verify:

- All legal moves are accepted.
- All illegal moves are rejected.
- Castling remains correct.
- En passant behaves correctly, including when its opportunity expires through a skipped turn.
- Promotion works.
- Check and checkmate work.
- Stalemate works.
- Draw handling remains correct.
- FEN reflects the authoritative current position.
- PGN does not contain invented chess moves.
- Actual move history remains accurate.

Test the documented behavior of repetition and move counters under the custom turn-skipping rule.

## C. Anti-cheat tests

Attempt:

- Illegal UCI move.
- Move from the wrong color.
- Move during the opponent's turn.
- Duplicate move submission.
- Old request submission.
- Stale state-version submission.
- Direct board mutation.
- Attempted clock modification.
- Attempted undo by AI.
- Attempted source-code modification.
- Script injection through model commentary.
- Arbitrary application commands.
- Manipulation of captured-piece counts.
- Unauthorized timeout-skip events.

Verify every illegal or unauthorized action is rejected.

Then test unusual but genuinely legal moves to ensure that the anti-cheat system does not overblock legitimate chess.

## D. Reasoning-effort tests

Test:

- Change reasoning before a match.
- Change reasoning during human-vs-AI.
- Change reasoning during AI-vs-AI.
- Change reasoning while the model is generating.
- Immediate cancellation and resubmission.
- Apply-to-next-turn behavior.
- Unsupported reasoning level.
- Provider-specific parameter mapping.
- Model switching followed by capability redetection.
- White reasoning change without changing Black.
- Move-clock preservation.
- Total-clock preservation.
- Rejection of stale old-generation responses.

## E. Reliability tests

Test:

- Provider disconnection.
- No response.
- Delayed first token.
- Streaming interruption.
- Cancellation failure.
- Reconnection.
- Duplicate inference requests.
- Worker failure.
- UI responsiveness.
- Rapid repeated timeout events.

No failure should corrupt the authoritative game state.

Use mocks and deterministic testing where real provider credentials are unavailable.

---

# 11. PERFORMANCE AND CONCURRENCY

The fix must not introduce new hangs.

Ensure:

- Non-blocking inference requests.
- Asynchronous cancellation.
- Bounded retries.
- Proper cleanup.
- Controlled concurrency.
- Atomic state transitions.
- No deadlocks.
- No resource leaks.
- No duplicated requests.
- No excessive polling.

Use a central authoritative clock manager.

Do not create separate competing timers in the UI and backend.

The frontend may render countdowns, but the trusted game controller determines when a timeout occurs.

Animations, commentary, model thinking panels, and reasoning changes must never block the chess engine.

---

# 12. FINAL VERIFICATION AND REPORT

After implementation:

1. Run all relevant tests.
2. Inspect the entire modified code.
3. Review the timeout implementation independently.
4. Review the anti-cheat boundaries.
5. Review reasoning configuration changes.
6. Check for race conditions.
7. Check for regressions in existing chess functionality.
8. Check browser console errors.
9. Verify both Human-vs-AI and AI-vs-AI.
10. Verify actual game completion.

Do not merely change the text of the timeout result and claim success.

The underlying state transitions must be correct.

Do not rebuild the entire application unless the existing architecture absolutely requires it. Explain the evidence before making major architectural changes.

Update the existing progress documentation.

Provide a final report with:

- Root cause of the original timeout bug.
- How turn skipping was implemented.
- How chess state remains consistent.
- Anti-cheat mechanisms implemented.
- How reasoning-effort changes work.
- Tests passed.
- Tests failed.
- Remaining limitations.
- Files modified.
- Confirmation that existing functionality was preserved.

Do not claim untested behavior works.

Do not upload or push anything to GitHub without separate explicit user permission.

---

# FINAL ENGINEERING DIRECTIVE

The most important rules are:

1. A move-timeout skips the current turn; it does not declare a match winner.
2. The opponent receives a fresh move-time allocation.
3. After the opponent plays, the timed-out player receives another fresh allocation.
4. This continues until an actual game-ending condition occurs.
5. Total-match timeout remains a separate mechanism.
6. AI can propose any genuinely legal move, including unusual moves.
7. AI cannot modify source code, clocks, chess state, game history, or game rules.
8. No illegal move is ever committed.
9. Reasoning effort can be changed during an active match.
10. Changing reasoning must not reset clocks or corrupt an ongoing turn.
11. Stale AI responses must never modify the game.
12. The trusted chess engine and game controller remain the ultimate authorities.

**Fix the actual bugs, preserve the existing application, execute the tests, and verify the result. Do not settle for cosmetic fixes.**