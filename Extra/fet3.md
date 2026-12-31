This version focuses on making Chess Arena's **game history, event history, and complete board awareness work as one synchronized intelligence system**.

I want the coding agent to do more than add information to AI prompts. It must engineer a reliable context-management architecture where both AI players always know exactly what happened and exactly where every piece currently stands.

# CHESS ARENA — ADVANCED DUAL-HISTORY ARCHITECTURE, FULL BOARD AWARENESS & INTELLIGENT CONTEXT SYNCHRONIZATION

## 1. ROLE AND OBJECTIVE

Act as a Principal Software Architect, Senior Chess Engine Engineer, AI Context Engineering Specialist, Distributed Systems Engineer, Backend Developer, and Software Reliability Engineer.

Your task is to critically inspect and upgrade the existing Chess Arena application.

The objective is to implement a robust, centralized system that guarantees:

1. Both AI players always receive the complete current chessboard.
2. Both AI players know every piece's exact position, including their own and their opponent's pieces.
3. Both AI players know the latest actual chess move.
4. Both AI players understand all relevant events, including timeouts and skipped turns.
5. Chess moves and application events are maintained in separate histories.
6. Every AI request receives a fresh, synchronized, authoritative context.
7. An AI never makes a move based on an outdated or incomplete position.
8. Every context representation agrees with the actual game state.

Do not simply improve the system prompts. Improve the underlying application architecture, data structures, event handling, and AI request-generation pipeline.

This is an upgrade to the existing project, not a request to rebuild it from scratch.

---

# 2. FIRST: INSPECT THE EXISTING IMPLEMENTATION

Before changing anything:

1. Read the complete `Rule.md`.
2. Inspect the existing project architecture.
3. Inspect the authoritative chess engine.
4. Inspect the game-state controller.
5. Inspect the move-history implementation.
6. Inspect the timeout and skipped-turn implementation.
7. Inspect the AI provider adapters.
8. Inspect the context-generation and prompt-construction logic.
9. Inspect persistent match storage.
10. Inspect existing tests and progress reports.

Identify the actual problems in the existing implementation.

Determine whether the AI currently receives:

- Only recent moves.
- Incomplete move history.
- A stale FEN.
- An incomplete board representation.
- Inconsistent information between different providers.
- Timeout events without their corresponding context.
- Previous conversation messages instead of a fresh authoritative position.

Do not assume that adding more text to the AI prompt solves these issues.

Follow the actual data flow from the chess engine to the model request.

Preserve existing working features.

Respect all project-directory restrictions and engineering requirements in `Rule.md`.

---

# 3. MOST IMPORTANT ARCHITECTURAL CHANGE: TWO INDEPENDENT HISTORIES

Implement two distinct, authoritative histories.

They must remain logically and structurally separate.

## A. CHESS MOVE HISTORY

This history contains only genuine chess moves accepted by the authoritative chess engine.

Examples:

- e4
- e5
- Nf3
- Nc6
- Bc4
- O-O
- Qxd5

Every entry must represent an actual legal chess move that was successfully committed.

A move record should contain information such as:

- Unique move ID.
- Match ID.
- Move sequence.
- Move number.
- Moving player.
- UCI notation.
- SAN notation.
- Source square.
- Destination square.
- Promotion information, if applicable.
- Capture information.
- Previous board-state version.
- Resulting board-state version.
- Timestamp.

Only accepted legal chess moves belong in the standard chess move history.

Rejected moves must not appear as accepted moves.

Timeouts must not appear as chess moves.

Provider changes must not appear as chess moves.

Cancelled inference requests must not appear as chess moves.

Never fabricate a chess move to represent a non-chess event.

The PGN exporter must use actual accepted chess moves, not the complete application event log.

## B. APPLICATION EVENT HISTORY

Create a separate event history containing every important non-chess event that affects the match.

Examples:

- MOVE_TIMEOUT_SKIP.
- PLAYER_TIMEOUT.
- AI_REQUEST_STARTED.
- AI_REQUEST_CANCELLED.
- AI_REQUEST_FAILED.
- AI_PROVIDER_CHANGED.
- AI_MODEL_CHANGED.
- REASONING_EFFORT_CHANGED.
- CLOCK_CONFIGURATION_CHANGED.
- MATCH_PAUSED.
- MATCH_RESUMED.
- HUMAN_UNDO.
- PROVIDER_RECONNECTED.
- GAME_TERMINATED.

Each event should contain:

- Unique event ID.
- Match ID.
- Event type.
- Acting player, if applicable.
- Event timestamp.
- Turn ID, where applicable.
- Previous state version.
- Resulting state version.
- Relevant event details.
- Event reason.
- Whether the board changed.
- Whether an actual chess move was executed.

Use structured events, not unstructured text alone.

### Example: Timeout event

{\
"event_type": "MOVE_TIMEOUT_SKIP",\
"player": "black",\
"turn_id": "turn_024",\
"reason": "No legal move submitted before deadline",\
"chess_move_executed": false,\
"board_changed": false\
}

### Example: Reasoning change

{\
"event_type": "REASONING_EFFORT_CHANGED",\
"player": "white",\
"previous_effort": "medium",\
"new_effort": "high"\
}

These are illustrative structures. Implement the actual schema according to the existing architecture.

## C. NON-NEGOTIABLE SEPARATION

The chess move history and event history must never be merged into one ambiguous sequence.

They may be displayed together in a unified chronological timeline, but their underlying records must remain distinct.

For example:

| Chronological sequence | Type       | Description                     |
| ---------------------- | ---------- | ------------------------------- |
| 1                      | Chess move | White: e4                       |
| 2                      | Chess move | Black: e5                       |
| 3                      | Event      | Black provider disconnected     |
| 4                      | Event      | Black inference timed out       |
| 5                      | Event      | Black turn skipped              |
| 6                      | Chess move | White: Nf3                      |
| 7                      | Event      | Black reasoning changed to High |
| 8                      | Chess move | Black: Nc6                      |

This is only a presentation example.

The application must preserve accurate chronological ordering using timestamps, sequence identifiers, and state versions.

A skipped turn must never become an artificial chess move.

---

# 4. COMPLETE BOARD AWARENESS — ALL 64 SQUARES

Every AI player must receive an exact representation of the entire current chessboard before every move.

Neither AI should be expected to reconstruct the board from conversational memory.

The board context must include:

- All White pieces.
- All Black pieces.
- Every occupied square.
- Every empty square.
- Exact square coordinates.
- Piece ownership.
- Active player.
- Current game position.

Implement at least three complementary representations.

## A. Complete FEN

Generate the current FEN from the authoritative chess engine.

Include:

- Piece placement.
- Side to move.
- Castling rights.
- En passant target.
- Halfmove clock.
- Fullmove number.

Do not construct FEN by manually reconstructing past moves.

## B. Complete ASCII chessboard

Generate a readable 8×8 representation.

Example:

```
     a   b   c   d   e   f   g   h
8  | r | n | b | q | k | b | n | r |
7  | p | p | p | p | p | p | p | p |
6  | . | . | . | . | . | . | . | . |
5  | . | . | . | . | . | . | . | . |
4  | . | . | . | . | . | . | . | . |
3  | . | . | . | . | . | . | . | . |
2  | P | P | P | P | P | P | P | P |
1  | R | N | B | Q | K | B | N | R |
     a   b   c   d   e   f   g   h

White to move.
```

Use:

- Uppercase = White pieces.
- Lowercase = Black pieces.
- `.` = Empty square.

Generate the actual board dynamically.

Never hardcode the starting position into subsequent AI requests.

## C. Complete structured piece mapping

Generate a structured inventory for both sides.

Example:

{\
"white": {\
"king": ["e1"],\
"queen": ["d1"],\
"rooks": ["a1", "h1"],\
"bishops": ["c1", "f1"],\
"knights": ["b1", "g1"],\
"pawns": ["a2", "b2", "c2", "d2", "e2", "f2", "g2", "h2"]\
},\
"black": {\
"king": ["e8"],\
"queen": ["d8"],\
"rooks": ["a8", "h8"],\
"bishops": ["c8", "f8"],\
"knights": ["b8", "g8"],\
"pawns": ["a7", "b7", "c7", "d7", "e7", "f7", "g7", "h7"]\
}\
}

This is only an example.

The real mapping must always represent the current position.

## D. Complete square mapping

Where useful, provide a 64-square key-value representation.

Every square must be present, including empty squares.

Do not omit empty squares.

Do not allow duplicate square ownership.

---

# 5. CENTRALIZED AUTHORITATIVE POSITION SNAPSHOT

Build one centralized snapshot-generation component.

For example:

`build_authoritative_position_snapshot(match_id)`

Adapt the name to the existing codebase.

All board representations must be generated from exactly the same underlying game-state version.

The snapshot must contain:

- Match ID.
- Board-state version.
- Snapshot timestamp.
- FEN.
- ASCII board.
- Structured piece inventory.
- Complete square mapping.
- Side to move.
- Current game status.
- Current castling rights.
- En passant target.
- Halfmove counter.
- Fullmove counter.
- Latest accepted chess move.
- Last accepted White move.
- Last accepted Black move.
- Relevant legal moves.
- Captured-piece information.

The snapshot must be immutable once created.

Do not generate FEN at one moment and the ASCII board at another moment while the game state is changing.

Use atomic snapshots, consistent locking, versioned state, or the appropriate mechanism for the project's architecture.

### Snapshot consistency validation

Before delivering the snapshot, verify:

1. Exactly 64 squares are represented.
2. Every piece appears on exactly one square.
3. No square contains multiple pieces.
4. Both kings are present in non-terminal positions.
5. The piece inventory matches the square mapping.
6. The ASCII board matches the square mapping.
7. The FEN describes the same position.
8. The active player matches the authoritative turn state.
9. The legal moves belong to the active player.
10. All representations share the same board-state version.

If validation fails, do not send the inconsistent position to an AI.

Rebuild it from the authoritative game state and validate again.

If integrity cannot be established, report an application-state error instead of allowing an AI to play with incorrect information.

---

# 6. CENTRALIZED AI TURN-CONTEXT GENERATOR

Implement a single context-generation pipeline.

Example:

`build_turn_context(match_id, player_color, turn_id)`

Generate the complete AI request context using the authoritative snapshot, the two separate histories, and current match configuration.

Every AI request must contain:

### Position information

- Complete FEN.
- Complete ASCII board.
- Complete structured piece mapping.
- Current side to move.
- All legal moves for the active player.
- Latest accepted actual chess move.
- Last White move.
- Last Black move.

### Chess history

- Recent actual moves.
- Relevant earlier moves.
- Current move number.
- Captures.
- Relevant tactical or positional context where available.

### Event history

- Relevant previous timeout events.
- Skipped turns.
- Provider changes.
- Model changes.
- Reasoning-effort changes.
- Relevant cancellation and recovery events.
- Human undo events.
- Other events that materially affect the current position or player instructions.

### Player information

- Current player color.
- Player identity.
- Selected model.
- Provider.
- Current reasoning effort.
- Current generation configuration.

### Clock information

- Total elapsed time.
- Total remaining time when limited.
- Current move elapsed time.
- Current move remaining time when limited.
- Current timeout rules.

### Conversation information

- Relevant opponent comments.
- Relevant previous AI comments.
- Recent match summaries where appropriate.

Do not expose API secrets or unrelated sensitive information.

The context generator must not depend on chat history as the authority.

It must construct a fresh context for every turn.

---

# 7. TIMEOUT EVENTS MUST BE EXPLICITLY EXPLAINED

This is especially important for the custom turn-skipping system.

An individual move-time timeout skips the current turn without executing a chess move or ending the match.

The next AI must receive a clear explanation.

Example:

"Your opponent's move time expired. Their turn was skipped. No chess move was made. The board position remains unchanged. Their previous accepted move was [actual move]. Your latest accepted move was [actual move]. You are now the active player."

When an AI returns after its own previous timeout, tell it:

"Your previous turn was skipped because your move time expired. Your opponent subsequently played [actual move]. The current complete board is attached below. You now have a fresh move-time allowance."

Generate these messages from actual event records.

Handle cases where a player has never made a move.

Do not invent a previous move.

Do not confuse skipped-turn events with accepted chess moves.

Keep relevant timeout information available across retries, model switches, and provider changes.

The AI must understand why it missed a turn and what happened afterward.

The human observer must also see the same event clearly.

---

# 8. PLAYER-SPECIFIC CONTEXT

White and Black receive the same authoritative board position, but their instructions must identify their individual responsibilities.

For example:

White receives:

"You are playing White. It is currently your turn. The complete board below is authoritative."

Black receives:

"You are playing Black. It is currently your turn. The complete board below is authoritative."

Both must receive every piece and the relevant current events.

Explicitly instruct every AI:

- Always inspect the entire current board.
- Never assume the previous position is still current.
- Never reconstruct the position using conversational memory alone.
- Always check the latest accepted opponent move.
- Always check its own latest accepted move.
- Always inspect the current legal move list.
- Pay attention to skipped-turn events.
- Never interpret a skipped turn as a piece movement.
- Never propose a move based on an outdated board version.

---

# 9. EVENT-AWARE AND STATE-AWARE REQUEST VERSIONING

Every AI request must carry:

- Match ID.
- Request ID.
- Turn ID.
- Board-state version.
- Position snapshot ID.
- Active player.
- Snapshot timestamp.
- Relevant event sequence number.

When a model response arrives, verify that:

- The request is still active.
- The turn is still active.
- The board version is still the expected version.
- The correct player still owns the turn.
- The request was not cancelled.
- The response is not stale.
- The proposed move is legal in the current position.

A model must never commit a move derived from an old snapshot.

Example:

1. Black receives board version 20.
2. Black's request is delayed.
3. Black times out.
4. White plays, producing board version 21.
5. Black's old response arrives.

Reject Black's old response.

Black must receive a fresh request with board version 21 when its next turn arrives.

This must work with all providers and streaming modes.

---

# 10. PERSISTENT STORAGE AND HISTORY INTEGRITY

Persist both histories independently.

Use the existing storage architecture where suitable.

Each completed match must preserve:

- Full actual chess move history.
- Complete event history.
- Final FEN.
- Relevant board snapshots.
- Final outcome.
- Model identities.
- Match configuration.
- Timeout records.
- Reasoning-effort changes.
- Provider changes.

Ensure the histories survive:

- Browser refresh.
- Application restart.
- Rematch.
- Model switching.
- Provider switching.

If undo is supported, represent it explicitly as an application event and maintain correct accepted-move history and board versioning.

Never silently erase the audit trail.

Use reliable ordering and data integrity checks.

---

# 11. AI CONTEXT VISUALIZATION FOR HUMAN OBSERVERS

Add a diagnostic interface called:

**AI CONTEXT INSPECTOR**

The user should be able to inspect exactly what White and Black received.

Provide separate tabs for White and Black.

Display:

- Complete FEN.
- Full ASCII board.
- Piece-position inventory.
- All 64 squares.
- Latest accepted move.
- Last White move.
- Last Black move.
- Recent chess history.
- Relevant event history.
- Timeout explanations.
- Active player.
- Board-state version.
- Legal move list.
- Current reasoning effort.

Allow the user to inspect previous request snapshots where practical.

This must show actual transmitted context, not a separately reconstructed demonstration.

Keep the interface optional and do not clutter the main game view.

Never expose API keys or authentication credentials.

---

# 12. TOKEN EFFICIENCY AND CONTEXT MANAGEMENT

Do not sacrifice complete board awareness to save a few tokens.

The current board has only 64 squares and should be included in every turn request.

However, manage historical context efficiently.

Use a hierarchical structure:

1. Complete current position.
2. Current legal moves.
3. Latest accepted chess move.
4. Last move by both colors.
5. Relevant recent chess history.
6. Relevant event history.
7. Recent comments.
8. Older summarized history.

Preserve full historical data in storage.

Retrieve older history selectively when useful.

Do not blindly append the entire lifetime of every match to each request.

Use relevant summaries and indexed retrieval.

Never truncate essential current-board information or relevant timeout explanations.

---

# 13. PERFORMANCE AND RELIABILITY

The new context-generation system must not introduce application freezes.

Implement appropriate:

- Efficient data structures.
- Atomic snapshots.
- Controlled asynchronous tasks.
- Bounded memory use.
- Structured logging.
- Request cancellation.
- Stale-response rejection.
- Safe concurrency.
- Efficient history retrieval.

Do not hold game-state locks while waiting for external AI inference.

Do not let a slow provider block:

- The chessboard.
- The clocks.
- Human input.
- Another independent provider.
- Event notifications.

The AI context must be prepared before the model request and must not change while that particular request is being processed.

A new turn must produce a new snapshot.

---

# 14. ANTI-CHEAT AND LEGAL-MOVE VALIDATION

Preserve the existing anti-cheat architecture.

The AI receives information about the board but receives no authority to modify it.

The trusted chess engine remains responsible for move validation and game-state updates.

All genuinely legal moves must be allowed.

Do not reject a legal move simply because it is unusual or strategically weak.

Do not allow the AI to:

- Modify the board directly.
- Change the board-state version.
- Change the event log.
- Alter previous moves.
- Execute application scripts.
- Submit a move for the wrong side.
- Commit a stale move.

The move-submission interface must verify active-turn ownership, request identity, board version, and legality.

The context generator provides information only; it never grants additional permissions.

---

# 15. REQUIRED AUTOMATED TESTS

Execute real tests.

### Board consistency

Test:

- Starting position.
- Normal midgame.
- Complex positions.
- Captures.
- Castling.
- En passant.
- Promotion.
- Check.
- Checkmate.
- Stalemate.
- Endgame positions.

Verify that FEN, ASCII, piece inventory, and square mapping agree.

### History separation

Verify:

- Accepted moves appear only in chess history.
- Timeouts appear only in event history.
- Provider changes appear only in event history.
- Reasoning changes appear only in event history.
- Rejected moves never appear as accepted moves.
- PGN exports only genuine chess moves.

### AI awareness

Verify that:

- White receives all 64 squares.
- Black receives all 64 squares.
- White sees Black's pieces.
- Black sees White's pieces.
- Both see their latest actual moves.
- Both see the opponent's latest actual move.
- Both receive fresh snapshots on every turn.

### Timeout awareness

Verify:

- Opponent timeout is communicated.
- Own previous timeout is communicated.
- Subsequent opponent moves are communicated.
- Multiple consecutive skipped turns are handled.
- No timeout creates a fake move.
- The current board remains accurate.

### Request integrity

Verify:

- Old snapshots are rejected.
- Stale responses are rejected.
- Cancelled requests cannot commit moves.
- Model changes produce new snapshots.
- Provider changes produce new snapshots.
- Reasoning changes do not create inconsistent board contexts.

### Persistence

Verify:

- Match history survives refresh.
- Application events survive restart.
- Previous snapshots remain inspectable.
- Event ordering remains correct.
- Chess history remains valid.

Run the tests and fix failures.

Do not merely generate test files and claim success.

---

# 16. FINAL REVIEW AND DELIVERABLES

Before declaring the task complete:

1. Review the complete implementation.
2. Verify the two independent history systems.
3. Verify the centralized snapshot generator.
4. Verify all board representations.
5. Inspect actual AI requests for both colors.
6. Verify timeout-aware context.
7. Verify request versioning.
8. Verify stale-response protection.
9. Run regression tests.
10. Inspect application logs and browser errors.
11. Update the project progress documentation.

Provide a final report containing:

- Existing implementation problems identified.
- Architectural changes made.
- Chess history implementation.
- Event history implementation.
- Board snapshot implementation.
- AI context-generation implementation.
- Timeout awareness implementation.
- Provider compatibility.
- Tests passed.
- Tests failed.
- Remaining limitations.
- Files modified.

Do not claim that AI full-board awareness works merely because the prompt text contains a board.

Verify the actual payload delivered to both models.

Do not upload to GitHub without separate explicit user permission.

---

# FINAL DIRECTIVE

Build a proper separation between what happened in the chess game and what happened in the application.

Chess history must contain only actual accepted legal moves.

Event history must contain timeouts, skipped turns, model changes, reasoning changes, cancellations, and other application events.

The current chessboard must be generated from one authoritative snapshot.

FEN, ASCII board, structured piece inventory, and square mapping must always agree.

Every AI request must contain the complete current board and all relevant events.

Both White and Black must understand exactly what happened, why it happened, and what position currently exists.

**Do not build an AI system that merely remembers the conversation. Build an AI system that always receives the verified current state of the game.**

Implement, test, inspect, and verify the actual system.

### **The architectural outcome I expect**

## **Chess Arena context architecture**

**Authoritative chess engine**

Current board, active player, legal moves, FEN

**Chess history**

Accepted legal moves only

**Event history**

Timeouts, skips, changes, cancellations

**Centralized context generator**

FEN + ASCII + 64-square map + both histories + current events

**White AI**

Complete context

**Black AI**

Complete context

The critical design decision is that **the two histories are separate, but the context generator brings them together with the same verified board snapshot**. This gives both AIs complete awareness without confusing a timeout or provider event with an actual chess move.