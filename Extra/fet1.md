# CHESS ARENA — FULL BOARD STATE AWARENESS, COMPLETE POSITION SYNCHRONIZATION & TIMEOUT EVENT CONTEXT

## ROLE

Act as a Principal AI Systems Architect, Professional Chess Engine Developer, LLM Integration Engineer, Context Engineering Specialist, Distributed Systems Engineer, and Software Reliability Engineer.

You are working on the existing Chess Arena project.

Your task is to implement a complete, reliable, and synchronized chess-position awareness system for every AI player.

The objective is simple:

**Every AI player must know the complete current chessboard, including every White and Black piece, its exact square, the latest accepted moves, the opponent's actions, and any skipped turns caused by timeouts.**

An AI must never be expected to reconstruct the current board merely from its conversational memory or an incomplete list of previous moves.

Do not rebuild the application unnecessarily. Inspect the existing architecture and integrate this feature into the authoritative game-state and AI-context systems.

Read `Rule.md` first and follow all existing project restrictions.

---

# 1. CORE REQUIREMENT — EVERY AI MUST SEE THE ENTIRE CHESSBOARD

Currently, it appears that AI players mainly receive information about:

- The move they previously played.
- The move their opponent played.
- Some portion of the previous game history.

This is insufficient.

Every AI player must receive a complete, up-to-date representation of the chessboard before generating a move.

The AI must know:

- Every White piece.
- Every Black piece.
- Every king.
- Every queen.
- Every rook.
- Every bishop.
- Every knight.
- Every pawn.
- The exact square occupied by each piece.
- Which squares are empty.
- Which player owns each piece.
- The current side to move.
- The complete current position.

Both players must receive the same authoritative board position, although their player-specific context and instructions will differ.

For example:

- White AI receives the complete position.
- Black AI receives the complete position.
- Human players can inspect the same position through the graphical chessboard.

Neither AI should receive only its own pieces or only the opponent's pieces.

**Both AI agents must know the complete board, not merely the history of their own actions.**

---

# 2. IMPLEMENT A COMPLETE BOARD REPRESENTATION

Do not rely on a single piece of position information.

Generate multiple mutually consistent representations from the authoritative chess engine.

Every AI turn context should contain the following.

## A. Complete FEN

Include the complete current FEN:

- Piece placement.
- Side to move.
- Castling availability.
- En passant target square.
- Halfmove clock.
- Fullmove number.

Generate FEN directly from the authoritative chess engine.

Never construct it by guessing or manually remembering previous moves.

## B. Complete 8×8 ASCII chessboard

Provide a readable board representation.

Example format:

```text
     a   b   c   d   e   f   g   h
   +---+---+---+---+---+---+---+---+
8  | r | n | b | q | k | b | n | r | 8
   +---+---+---+---+---+---+---+---+
7  | p | p | p | p | p | p | p | p | 7
   +---+---+---+---+---+---+---+---+
6  | . | . | . | . | . | . | . | . | 6
   +---+---+---+---+---+---+---+---+
5  | . | . | . | . | . | . | . | . | 5
   +---+---+---+---+---+---+---+---+
4  | . | . | . | . | . | . | . | . | 4
   +---+---+---+---+---+---+---+---+
3  | . | . | . | . | . | . | . | . | 3
   +---+---+---+---+---+---+---+---+
2  | P | P | P | P | P | P | P | P | 2
   +---+---+---+---+---+---+---+---+
1  | R | N | B | Q | K | B | N | R | 1
   +---+---+---+---+---+---+---+---+
     a   b   c   d   e   f   g   h

White to move
```

This is only an example of the required representation, not a hardcoded board.

Generate the board dynamically from the actual current game position.

Use a consistent notation:

- Uppercase letters represent White pieces.
- Lowercase letters represent Black pieces.
- `.` represents an empty square.

The board must always have correct orientation and coordinates.

## C. Structured piece-position list

Include a complete piece-position inventory.

Example:

```json
{
  "white": {
    "king": ["e1"],
    "queen": ["d1"],
    "rooks": ["a1", "h1"],
    "bishops": ["c1", "f1"],
    "knights": ["b1", "g1"],
    "pawns": ["a2", "b2", "c2", "d2", "e2", "f2", "g2", "h2"]
  },
  "black": {
    "king": ["e8"],
    "queen": ["d8"],
    "rooks": ["a8", "h8"],
    "bishops": ["c8", "f8"],
    "knights": ["b8", "g8"],
    "pawns": ["a7", "b7", "c7", "d7", "e7", "f7", "g7", "h7"]
  }
}
```

Generate the actual values dynamically.

The example must never be sent as a fixed starting position after the game has started.

## D. Piece-by-square mapping

Where useful, also provide a complete 64-square mapping.

For example:

```json
{
  "a8": "black_rook",
  "b8": "black_knight",
  "c8": "black_bishop",
  "d8": "black_queen",
  "e8": "black_king",
  "f8": "black_bishop",
  "g8": "black_knight",
  "h8": "black_rook",
  "a7": "black_pawn",
  "e4": "white_pawn",
  "a1": "white_rook",
  "e1": "white_king"
}
```

Include every square, including empty squares, in the actual complete mapping.

Use consistent representations and make them easy for different LLMs to understand.

---

# 3. EVERY AI REQUEST MUST CONTAIN A FRESH POSITION SNAPSHOT

This requirement is mandatory.

Before every AI move-generation request, construct a new context from the authoritative current game state.

Do not assume that the model remembers the correct position from a previous request.

Do not assume that previous conversational messages are sufficient.

Do not send only the latest move and ask the model to reconstruct the remaining position.

Every request must include:

1. Complete current FEN.
2. Complete ASCII board.
3. Complete structured piece-position mapping.
4. Current side to move.
5. Current player identity.
6. Latest accepted chess move.
7. Last accepted move by White.
8. Last accepted move by Black.
9. Relevant recent move history.
10. Legal moves available to the active player.
11. Captured-piece information.
12. Castling rights.
13. En passant availability.
14. Current check/checkmate status.
15. Relevant timeout and skipped-turn events.
16. Remaining move time.
17. Remaining total match time.
18. Current reasoning-effort configuration.
19. Relevant opponent comments.
20. Any recent clock or configuration changes.

Do not depend on chat history as the authoritative source of board state.

The game controller must generate each snapshot from the actual current position.

This must also happen when:

- An AI provider is switched.
- An API key is changed.
- A model is changed.
- Reasoning effort is changed.
- An AI request is cancelled and retried.
- A player returns after a timeout skip.
- The application reconnects after a network interruption.
- A game is resumed.
- A human makes a move.
- The board changes through any other legitimate event.

---

# 4. LATEST MOVE AWARENESS — BOTH PLAYERS MUST KNOW WHAT HAPPENED

Each AI must understand the latest actual chess moves played by both sides.

Do not provide only a generic statement such as "Your opponent moved."

Provide precise move information.

Maintain these fields:

- `last_accepted_chess_move`
- `last_accepted_move_by_white`
- `last_accepted_move_by_black`
- `previous_move_by_current_player`
- `previous_move_by_opponent`

For each move, retain:

- Color.
- UCI notation.
- SAN notation.
- Move number.
- Source square.
- Destination square.
- Promotion piece, if applicable.
- Capture information.
- Resulting board version.

For example:

```json
{
  "latest_move": {
    "color": "white",
    "uci": "e2e4",
    "san": "e4",
    "from": "e2",
    "to": "e4",
    "move_number": 12
  },
  "last_move_by_white": "e2e4",
  "last_move_by_black": "e7e5"
}
```

These are illustrative values.

Generate actual values from the real match history.

When a side has not yet made a move, explicitly report `null` or `none`.

Never invent a move to fill a missing field.

---

# 5. SPECIAL REQUIREMENT — TIMEOUT AND SKIPPED-TURN AWARENESS

This is particularly important because Chess Arena uses a custom turn-skipping rule.

When an AI or human runs out of individual move time, the current turn is skipped.

No chess move is executed.

The board remains unchanged.

The opponent becomes active.

Every participant must understand why this happened.

Maintain a structured event history separate from actual chess moves.

An event may look like:

```json
{
  "event_type": "MOVE_TIMEOUT_SKIP",
  "player": "black",
  "player_type": "ai",
  "turn_id": "turn_024",
  "move_time_limit_seconds": 60,
  "elapsed_seconds": 60,
  "reason": "No valid legal move was submitted before the deadline.",
  "chess_move_executed": false,
  "board_changed": false,
  "next_player": "white"
}
```

Use actual event information.

Never create a fake UCI move for a skipped turn.

## A. When the opponent times out

Suppose Black is the AI and Black times out.

White becomes the active player.

White's AI must receive an explicit notification:

```text
TURN EVENT: OPPONENT TIMEOUT

Your opponent (Black) failed to submit a valid move
before the configured move-time deadline.

Black's turn was skipped.

No chess move was executed.
No piece changed position.
The board remains unchanged.

Your opponent's latest accepted chess move was: [ACTUAL MOVE]

Your latest accepted chess move was: [ACTUAL MOVE]

Here is the complete current chessboard:

[CURRENT COMPLETE BOARD]

Here is the current FEN:

[CURRENT FEN]

It is now your turn as White.

Analyze the complete current position and submit one legal move.
```

This notification must be generated dynamically.

If the opponent has never made a move, explicitly state that.

## B. When an AI itself previously timed out

Suppose Black previously ran out of move time.

White played successfully.

Now it is Black's turn again.

Black must not be treated as though nothing happened.

Give Black an explicit notification:

```text
TURN EVENT: YOUR PREVIOUS TURN TIMED OUT

You previously ran out of your configured move-time allowance.

Because no valid legal move was submitted before the deadline,
your previous turn was skipped.

Your opponent was allowed to play.

Your previous accepted chess move was: [ACTUAL MOVE]

Your opponent's latest accepted chess move was: [ACTUAL MOVE]

The opponent's move was successfully accepted.

Here is the complete updated chessboard:

[CURRENT COMPLETE BOARD]

Here is the current FEN:

[CURRENT FEN]

It is now your turn again.

Your move-time allowance has been refreshed according
to the active match configuration.

Your current reasoning effort is: [CURRENT SETTING].

Analyze the entire current position and submit one legal move.
```

This notification is especially important.

The AI must understand:

- It previously timed out.
- It did not make a move during that turn.
- Its opponent played afterward.
- The board has changed because of the opponent's actual move.
- It has received another turn.
- It must now analyze the latest complete position.

Never tell the model to repeat its previous move merely because its own previous turn was skipped.

## C. Multiple consecutive timeout events

Handle all combinations:

- White times out.
- Black times out.
- White times out twice.
- Black times out twice.
- Both players time out consecutively.
- An AI times out, the opponent plays, and the AI times out again.
- A human times out and an AI becomes active.

Maintain an ordered timeout-event history.

The next player must receive the relevant events and the latest complete board.

Do not inject an unlimited number of old events into every prompt.

Summarize older events, but never omit an event that materially explains the current turn.

---

# 6. HUMAN PLAYERS MUST ALSO RECEIVE CLEAR EVENT INFORMATION

Do not implement timeout awareness for AI only.

The human observer and player must understand what happened.

When a human's opponent times out, display a notification such as:

"Black's move time expired. No move was made. Your turn."

When the human themselves times out, display:

"Your move time expired. Your turn was skipped. Your opponent will play now."

Show:

- Which player timed out.
- Which turn was skipped.
- That no chess move was made.
- The latest actual chess move.
- The current active player.
- The updated board.

Ensure notifications are visible during AI-vs-AI and Human-vs-AI matches.

The match must never display a timeout as an actual chess move.

---

# 7. MAKE THE AI UNDERSTAND THE DIFFERENCE BETWEEN CHESS MOVES AND GAME EVENTS

A critical implementation detail:

There are two separate types of history.

### A. Actual chess move history

This contains only accepted legal chess moves.

Examples:

- e4.
- Nf3.
- Bc4.
- O-O.

Only actual legal moves belong in the standard PGN move list.

### B. Application event history

This contains:

- Move-timeout skips.
- Provider changes.
- Reasoning-effort changes.
- Cancellation events.
- Human undo events.
- Match configuration changes.
- Connection failures.
- Other non-chess events.

Timeout skips must never be converted into fake chess moves.

When communicating with an AI, present chess moves and application events separately.

The AI must understand that a skipped turn does not move any piece.

---

# 8. BUILD A CENTRALIZED TURN CONTEXT GENERATOR

Do not create different, inconsistent board representations separately for White and Black.

Implement a centralized component, such as:

`build_turn_context(game_state, player_color)`

Adapt the name to the existing architecture.

This component should generate an authoritative, complete, player-specific context.

It must:

1. Read the latest trusted game state.
2. Verify the current game-state version.
3. Generate current FEN.
4. Generate the full 8×8 board.
5. Generate the complete piece-position inventory.
6. Generate the piece-by-square mapping.
7. Retrieve the latest accepted move.
8. Retrieve the last accepted move by each color.
9. Retrieve recent actual chess moves.
10. Retrieve relevant skipped-turn events.
11. Determine whether this player's previous turn timed out.
12. Determine whether the opponent's previous turn timed out.
13. Calculate current clock information.
14. Retrieve applicable comments.
15. Retrieve the current reasoning configuration.
16. Generate the current legal move list for the active side.
17. Attach a unique turn ID and board-state version.
18. Produce the final AI-ready context.

Use the same trusted snapshot for all representations.

Do not independently calculate FEN, ASCII, and piece positions using separate potentially inconsistent logic.

**All board representations must describe exactly the same chess position.**

---

# 9. VERIFY BOARD REPRESENTATION CONSISTENCY

Before sending the context to an AI, validate it.

Check:

- FEN describes the current position.
- ASCII board describes the same position.
- Structured piece list describes the same position.
- Square mapping describes the same position.
- All 64 squares are accounted for.
- Every piece has exactly one square.
- No square contains two pieces.
- Both kings are represented.
- The side-to-move field is correct.
- Legal moves belong to the correct active player.
- Latest accepted move matches the event/move ledger.

If any inconsistency is detected:

1. Do not submit the invalid context.
2. Log the mismatch.
3. Rebuild the context from the authoritative game engine.
4. Revalidate it.
5. If consistency cannot be established, stop that AI request and report an application-state integrity error.

Never let an AI make a move from a corrupted or inconsistent position snapshot.

---

# 10. CONTEXT DELIVERY MUST WORK ACROSS ALL PROVIDERS

Implement this for every supported AI provider:

- Ollama.
- LM Studio.
- OpenRouter.
- Token Harbor.
- Custom OpenAI-compatible API.
- Google Colab.
- Remote GPU servers.
- Other existing provider adapters.

Do not assume that a provider maintains conversational memory.

Do not assume that every provider retains previous messages.

Always include the latest complete position explicitly in each move-generation request.

For streaming and non-streaming inference, the same authoritative board context must be used.

When changing models or providers mid-game, immediately build a fresh context for the new model.

Do not reuse a stale conversation that contains an outdated board.

---

# 11. PLAYER-SPECIFIC SYSTEM INSTRUCTIONS

Every AI player must receive clear instructions explaining its role.

Use an appropriate prompt structure similar to this:

```text
You are playing chess as [WHITE/BLACK].

You are responsible for selecting your own legal chess moves.

IMPORTANT POSITION AWARENESS RULES:

1. The complete board representation supplied in this request
   is the authoritative current chess position.

2. Both White and Black pieces are included.

3. Read all 64 squares, not merely the recent move history.

4. Never assume the board is unchanged from a previous request.

5. Always inspect the latest FEN and complete board snapshot.

6. Pay attention to your opponent's latest accepted move.

7. Pay attention to your own latest accepted move.

8. Pay attention to timeout and skipped-turn notifications.

9. A skipped turn is not a chess move.

10. A skipped turn does not move any piece.

11. If your own previous turn timed out, understand that the
    opponent may have played since your previous request.

12. Analyze the current complete position before selecting a move.

13. Select only one move from the supplied current legal move list.

14. Never invent a move or modify the game state.

15. Do not rely on conversation memory instead of the supplied board.

Now analyze the supplied current position and submit your move.
```

Adapt the instruction to the current player and actual event context.

Do not blindly append duplicate system prompts to every conversation.

---

# 12. STRUCTURED AI RESPONSE

Preserve the existing structured move-output system.

A preferred response format:

```json
{
  "move": "e2e4",
  "comment": "Let's see what you've got."
}
```

The AI must return a legal move in the requested notation.

The backend must validate the move independently.

The context generator does not grant the AI authority to modify the board.

Do not allow the AI to submit arbitrary position updates.

---

# 13. LIVE OBSERVABILITY — SHOW WHAT THE AI RECEIVED

Add an optional diagnostic feature for the human observer.

During a match, provide a section such as:

**AI POSITION CONTEXT**

When opened, allow the user to inspect:

- Which player received the request.
- Current FEN.
- Complete ASCII board.
- Every White piece's position.
- Every Black piece's position.
- Latest accepted move.
- Last move by White.
- Last move by Black.
- Latest timeout/skip event.
- Current turn ID.
- Current board version.
- Current legal moves.
- Reasoning effort.
- Remaining move time.

Provide separate views for White and Black.

For AI-vs-AI, the user should be able to inspect what each AI actually received.

This is important for debugging and verifying that both AI agents have accurate board awareness.

Do not expose API keys, authentication tokens, or unrelated sensitive configuration.

Keep the diagnostic interface optional so it does not clutter normal gameplay.

---

# 14. TOKEN EFFICIENCY WITHOUT LOSING POSITION ACCURACY

A chessboard has only 64 squares.

The complete board snapshot is relatively small and should be included in every turn request.

Never remove complete board awareness merely to save a few tokens.

However:

- Avoid unnecessarily repeating hundreds of old moves.
- Summarize old game history where appropriate.
- Retain important historical events.
- Keep the full current position.
- Keep the most recent actual moves.
- Keep relevant timeout events.
- Keep the current legal move list.

When context limits become restrictive, prioritize information in this order:

1. Complete current board.
2. Current FEN.
3. Player color and side to move.
4. Current legal moves.
5. Latest accepted move.
6. Timeout/skipped-turn context.
7. Last moves by both sides.
8. Current clocks and reasoning configuration.
9. Relevant recent history.
10. Older summarized match history.

Never truncate the complete board representation or silently omit a timeout explanation.

---

# 15. PREVENT STALE OR INCORRECT BOARD CONTEXT

Every position snapshot must have:

- Match ID.
- Turn ID.
- Board-state version.
- Snapshot timestamp.
- Active player.
- Current FEN.

When an AI response arrives, check that it belongs to the same active turn and expected board version.

Reject responses generated from an obsolete position.

For example:

1. Black receives board version 15.
2. Black's request is delayed.
3. A timeout event skips Black's turn.
4. White makes a move, creating a newer board version.
5. Black's old response finally arrives.

That response must be rejected.

Do not accept a move from an AI that analyzed a previous board.

When a new turn begins, build and deliver a completely fresh snapshot.

---

# 16. REQUIRED TESTING

Do not consider this feature complete merely because a prompt contains the board representation.

The application must actually construct, deliver, and verify the information.

## A. Board snapshot tests

Test:

- Standard starting position.
- Midgame positions.
- Positions with both sides' pieces distributed across the board.
- Captured pieces.
- Castling.
- En passant.
- Promotion.
- Check.
- Checkmate.
- Stalemate.
- Complex positions with many occupied squares.
- Complex endgames with very few pieces.

Verify that FEN, ASCII, piece lists, and square mappings all agree.

## B. AI context tests

Verify that:

- White AI receives the complete board.
- Black AI receives the complete board.
- Both colors receive all opponent pieces.
- Both colors receive all own pieces.
- Both colors receive empty-square information.
- Both colors receive the latest accepted move.
- Both colors receive their own latest accepted move.
- Both colors receive the opponent's latest accepted move.
- Legal move information is correct.
- Clocks are correct.
- The snapshot is refreshed on every turn.

## C. Timeout-awareness tests

Test:

1. Black times out and White AI becomes active.
2. White AI receives an explicit Black timeout notification.
3. White moves legally.
4. Black becomes active.
5. Black receives an explicit notification about its own previous timeout.
6. Black receives White's latest accepted move.
7. Black receives the complete updated board.
8. Black receives the refreshed move-time allowance.
9. Black makes a legal move.
10. The game continues normally.

Also test consecutive skips and human-player timeouts.

Verify that no fake chess moves are created.

## D. Provider tests

Test all supported providers and ensure that none relies solely on previous chat memory for its board state.

Verify provider switching during a game generates a fresh snapshot.

## E. Stale-response tests

Verify that old board snapshots cannot produce accepted moves after a timeout, move, restart, undo, or configuration change.

---

# 17. FINAL VERIFICATION AND REPORT

After implementation:

1. Inspect the modified architecture.
2. Verify the centralized context generator.
3. Verify all board representations.
4. Verify timeout event awareness.
5. Verify both AI colors receive complete positions.
6. Verify human notifications.
7. Verify provider compatibility.
8. Run automated tests.
9. Run complete AI-vs-AI matches.
10. Run Human-vs-AI matches.
11. Inspect the context actually sent to both AI players.
12. Check for regressions.
13. Check for stale-context and synchronization problems.

Update the project progress documentation.

Provide a final report explaining:

- How the complete board is represented.
- How each AI receives the position.
- How latest moves are delivered.
- How timeout skips are communicated.
- How an AI learns that its own previous turn timed out.
- How stale context is prevented.
- Which tests passed.
- Any remaining limitations.

Do not claim that AI board awareness has been fixed merely because a new prompt was written. Verify the actual requests sent to the models.

Do not upload or push changes to GitHub without separate explicit permission.

---

# FINAL DIRECTIVE

The AI must not play chess by remembering what happened several requests ago.

It must receive the complete current chessboard every time it is asked to move.

Both White and Black must know the exact positions of every piece belonging to both sides.

Both must know the latest actual move.

Both must understand skipped turns and their reasons.

An AI that previously timed out must be explicitly informed that its turn was skipped and that its opponent may have changed the board since its previous request.

Every AI move must be based on the latest authoritative position.

**Implement full-board awareness, not partial move-history awareness. Make the system context-aware, event-aware, position-aware, and reliably synchronized.**