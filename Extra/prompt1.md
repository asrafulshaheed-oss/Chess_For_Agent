# PROJECT: CHESS ARENA — AGENTIC AI CHESS PLATFORM

## 1. YOUR ROLE AND MISSION

Act as a senior software architect, professional full-stack developer, AI integration engineer, chess-rules specialist, cybersecurity engineer, and UI/UX designer.

Your mission is to **design, build, test, and deliver a complete working agentic AI chess platform**.

This is not a normal chess game with a chatbot attached. It is an AI-versus-AI and human-versus-AI chess environment designed to evaluate how well different language models play chess under configurable conditions.

The application must support AI models running:

1. Completely locally through Ollama, LM Studio, or compatible local inference servers.
2. On Google Colab or another remotely hosted GPU through a connection URL.
3. Through API providers such as OpenRouter, Token Harbor, or other compatible services.
4. Through custom OpenAI-compatible endpoints and configurable remote inference servers.

The user must be able to configure White and Black independently. For example:

- White: Qwen running locally through Ollama.
- Black: A model running on a Google Colab T4 GPU.
- Alternatively, White: OpenRouter model A; Black: OpenRouter model B.
- Alternatively, Human: White; Local AI: Black.

Build the real application. Do not stop at planning, architecture diagrams, mockups, or a demonstration.

**Your success is measured by working functionality, correct chess rules, reliable AI integration, security, and passing tests.**

---

# 2. FIRST ACTION — INSPECT THE PROJECT

Before modifying anything:

1. Inspect the entire current workspace and understand its existing structure.
2. Find and read `Rule.md` first.
3. Specifically check the `Extra/` folder for `Rule.md` and `ChessBoardImage.png`.
4. Follow the applicable project instructions in `Rule.md`.
5. Identify the existing language, framework, dependencies, architecture, and startup process.
6. Identify existing code that can be reused safely.
7. Never overwrite existing work without understanding its purpose.

Do not assume the workspace is empty.

Preserve valuable existing code, configuration, assets, and documentation. Avoid destructive commands.

If there are conflicting instructions in multiple Rule.md files, identify the conflict and follow the most specific applicable project instruction without silently ignoring either file.

## Reference repositories

Create or reuse a directory named `Help_Source/` for reference projects.

Clone and inspect these repositories when network access permits:

### Chess logic and implementation references

- https://github.com/trb346/cli-chess.git
- https://github.com/fredzqm/Chess.git
- https://github.com/TMHSDigital/Static_Chess.git
- https://github.com/smangels/EL_chessGame.git

### LLM chess implementation references

- https://github.com/maxim-saplin/llm_chess.git
- https://github.com/DeadPackets/LLMChessArena.git
- https://github.com/Laszlobeer/chess-llm-vs-llm.git
- https://github.com/llm-chess-arena/llm-chess-arena.git

### Colab integration reference

- https://github.com/boss-defender/Colab-Crush.git

Inspect their README files, implementation, dependencies, interfaces, and licenses.

Use these projects to understand chess logic, LLM integration, model connection workflows, and Colab hosting.

**Important:** These repositories are references, not unquestionable sources of truth. Do not blindly copy code, introduce unnecessary dependencies, or violate software licenses. Reuse appropriate components only after evaluating them.

For Python implementations, evaluate the `python-chess` library as the authoritative chess-rules engine. Prefer a mature, tested chess implementation over writing a chess rules engine from scratch.

If a repository cannot be downloaded, document the problem and continue using available resources. Do not pretend that you inspected source code you could not access.

---

# 3. CORE GAME MODES

Implement the following game modes.

## Mode A — AI vs AI

Two independently configured AI players compete.

The user must be able to:

- Select a different provider for White and Black.
- Select different models for both players.
- Configure separate reasoning efforts.
- Configure separate generation parameters when supported.
- Observe the entire game live.
- See which model is thinking.
- See each model's submitted move.
- See accepted moves and the move history.
- See check, checkmate, stalemate, draw, and game termination.
- Inspect response latency and other available performance statistics.

AI-vs-AI games must not have an undo function.

No AI player may rewind the game, change an accepted move, or modify previous game states.

## Mode B — Human vs AI

Allow the user to choose whether they play White or Black.

The opponent can use any supported AI provider.

The human must be able to:

- Make legal moves through the chessboard.
- View legal destinations.
- View the move history.
- See clocks, warnings, and game status.
- Undo previous moves, including multiple moves.
- Undo repeatedly when needed.

Undo is available only in Human-vs-AI mode and only as a human-controlled action.

**The AI must never be allowed to request or execute an undo.**

Undo must restore a genuine previous chess position, not visually move pieces while leaving the internal game state unchanged.

Preserve an audit record of accepted moves and human undo events.

Do not let undo refund elapsed overall match time. Clearly define and test how the per-move clock behaves after a human undo.

---

# 4. CHESS RULES — ABSOLUTELY NON-NEGOTIABLE

The chess-rules engine is the ultimate authority.

Use a mature and tested library such as `python-chess` when appropriate for the selected architecture.

Implement complete standard chess rules, including:

- Legal move generation.
- Check and checkmate.
- Stalemate.
- Castling on both sides.
- En passant.
- Pawn promotion to Queen, Rook, Bishop, or Knight.
- Castling-right tracking.
- En passant state tracking.
- Fifty-move draw claims.
- Threefold repetition claims.
- Seventy-five-move automatic draws.
- Fivefold repetition automatic draws.
- Insufficient material.
- Draw handling.
- Game termination.

Maintain accurate FEN and PGN representations.

The board, move history, active player, captured pieces, clocks, and game status must always represent the same authoritative game state.

### Illegal moves are NEVER accepted.

Every proposed AI move and every human move must be validated by the authoritative chess engine before it is committed.

A model response must never be able to directly modify the board.

The AI may propose a move. The game engine decides whether that move is legal.

If the model proposes an illegal move:

1. Reject it.
2. Do not modify the board.
3. Record the invalid attempt for evaluation.
4. Send the model the current position and legal moves.
5. Request a corrected move.
6. Retry within the remaining move-time budget.
7. Never silently convert an illegal move into another move.

If the AI cannot produce a legal move before its deadline, apply the configured timeout/forfeit rule.

There must be no situation where an illegal move is accepted simply because the model insists on it.

### Terminal-position handling

Correctly detect checkmate, stalemate, and every applicable draw condition.

A stalemate is a draw, not a win. The interface must not freeze or wait for another move after a terminal position has been reached.

Checkmate and other terminal conditions must end the game immediately, even when a total-time limit has not expired.

---

# 5. AI PROVIDER ARCHITECTURE

Design a modular provider system.

Do not hardcode one model provider into the chess logic.

Separate the following concerns:

- Chess game engine.
- Game controller.
- AI provider interface.
- Provider-specific API adapters.
- Model capability detection.
- Clock and timeout management.
- AI response parsing and validation.
- UI and event handling.

Each AI player must have an independent configuration.

## Provider 1 — Local AI

Support:

- Ollama.
- LM Studio.
- Other compatible local inference servers.

Allow the user to configure:

- Server/base URL.
- Model selection.
- Connection testing.
- Available generation options.
- Reasoning effort when supported.

Discover available models from the provider where possible.

Do not assume that every local inference server implements the same API.

## Provider 2 — API-based AI

Support OpenAI-compatible APIs and other providers through dedicated adapters.

Examples include:

- OpenRouter.
- Token Harbor.
- Other compatible API services.
- Custom hosted inference endpoints.

Allow configuration of:

- Provider.
- API key.
- Base URL.
- Model.
- Reasoning effort.
- Supported generation settings.

Keep API keys protected. Never expose secrets to the browser unnecessarily, put them in client-side source code, or commit them into Git.

Use environment variables or secure application-side configuration where appropriate. Include `.env.example` and ensure real `.env` files are ignored by Git.

## Provider 3 — Google Colab / Remote GPU URL

This is a particularly important feature.

The user may run a model inside a Google Colab notebook or another remote GPU hosting environment. That environment may expose a temporary public URL through Cloudflare Tunnel or another tunneling service.

The user must be able to paste that URL into the application and connect.

Desired workflow:

1. Start the Colab notebook.
2. Load the model and launch its server.
3. Obtain the publicly accessible connection URL.
4. Paste the URL into the chess application.
5. Test the connection.
6. Select the exposed model if model selection is supported by that server.
7. Configure reasoning effort if supported.
8. Start playing.

The goal is to avoid forcing users to provide a conventional API key and manually select a model when the remote service already handles those functions.

However, do not invent a universal Colab API.

**Inspect the actual `Colab-Crush` repository and determine how its connection, model discovery, reasoning-effort selection, and inference endpoints work.**

Build an adapter around the actual supported interface.

If the Colab server exposes an OpenAI-compatible API, use that. If it exposes a different protocol, implement an appropriate adapter.

If the service requires a token or another authentication mechanism, support it without making unnecessary credentials mandatory for unauthenticated endpoints.

Provide:

- URL validation.
- Health checking.
- Connection testing.
- Model discovery where available.
- Reasoning capability detection.
- Request timeout handling.
- Connection-loss detection.
- Reconnection support.

Do not mark a connection as successful merely because its URL is syntactically valid.

---

# 6. MODEL REASONING EFFORT DETECTION

Different models and providers expose different reasoning configurations.

Some may support:

- Low.
- Medium.
- High.

Others may support:

- Low.
- Medium.
- High.
- Extra High.

Other providers may support additional levels, maximum reasoning, or entirely different parameter names.

Build a model capability detection system.

### Required behavior

When the user selects a provider and model:

1. Inspect available provider metadata and model information.
2. Detect reasoning controls where the provider exposes them.
3. Determine which effort values are actually supported.
4. Show only valid options for that model.
5. Allow the user to select the desired level.
6. Map the selected setting to the correct provider-specific API parameter.
7. Preserve the selected configuration independently for White and Black.

Support an `Auto` option.

When capabilities cannot be discovered reliably, do not pretend that they have been detected. Use a safe default and allow manual configuration where appropriate.

Do not send unsupported parameters to APIs.

Do not assume that the same reasoning-effort parameter has the same meaning or name across all providers.

The interface must make the currently selected reasoning setting visible.

---

# 7. FOUR CLOCK CONFIGURATIONS

Implement exactly these four configurations.

**Important terminology:**

- Total time means the shared maximum duration of the entire match.
- Move time means the maximum duration allowed for one individual turn.
- The total-time deadline is measured from the beginning of the match.
- Move time is measured from the beginning of the current turn.

Do not silently replace this design with a conventional per-player chess clock.

## Mode 1 — Unlimited Total Time + Unlimited Move Time

- No overall match deadline.
- No per-move deadline.
- Both players can take as long as necessary.
- The application must remain responsive.
- AI requests must not cause the interface to freeze.
- Detect connection failures, stalled requests, and provider errors.
- Provide retry and cancellation controls.

An AI that is thinking must not make the application unresponsive.

## Mode 2 — Unlimited Total Time + Limited Move Time

- No overall match deadline.
- Each move has a configurable time limit.
- The active player must make a legal move before the move deadline.
- If the deadline expires, the active player loses by timeout.

Example:

Move-time limit: 60 seconds.

The AI starts thinking.

When only 20 seconds remain, notify it that 20 seconds are left.

Then continue notifications:

- 15 seconds remaining.
- 10 seconds remaining.
- 5 seconds remaining.
- 4 seconds remaining.
- 3 seconds remaining.
- 2 seconds remaining.
- 1 second remaining.

Use appropriate dynamic warning thresholds for other configured durations.

For longer limits, provide meaningful earlier warnings. For shorter limits, scale the warning schedule sensibly.

The same timing principle applies to human players, with visible notifications.

### Critical AI notification behavior

A timer warning must not merely appear in the frontend.

Where the provider supports streaming events or live control, use the appropriate mechanism.

When an ordinary completion API cannot receive a new message during generation, use a safe cancellation-and-resubmission strategy:

1. Cancel the current request.
2. Preserve the current authoritative game state.
3. Include the updated remaining time and warning in the new request.
4. Reject any response from the cancelled request.
5. Continue until a valid move is received or the deadline expires.

Do not pretend that an API has received a live notification when it cannot actually receive one.

## Mode 3 — Limited Total Time + Unlimited Move Time

The entire match has a configurable maximum duration.

Examples:

- 1 minute.
- 5 minutes.
- 10 minutes.
- 20 minutes.
- 30 minutes.
- 1 hour.
- 2 hours.
- 5 hours.
- Custom duration.

There is no per-move deadline.

When the overall match deadline expires:

1. Stop accepting new moves.
2. Finalize the game.
3. Compare the number of opponent pieces captured by each player.
4. The player who captured more pieces wins.
5. If both players captured the same number of pieces, declare a draw.

Use the actual number of captured chess pieces, not a guessed score or a visual estimate.

Keep an accurate capture ledger.

Normal checkmate, stalemate, and applicable draw conditions still take precedence if the game ends before the overall time expires.

## Mode 4 — Limited Total Time + Limited Move Time

Both timers operate simultaneously.

The user selects:

- Overall match duration.
- Individual move duration.

**Restriction:**

Move-time limit must never exceed one-fourth of the total-time limit.

Formula:

`move_time_limit <= total_time_limit / 4`

Validate this restriction in the backend, not just in the UI.

If the user selects incompatible values, prevent the invalid configuration and explain why.

The per-move timeout and overall game timeout must each trigger their appropriate result.

---

# 8. DYNAMIC CLOCK AND RULE CHANGES

The user must be able to change clock settings during an active match.

Examples:

- Change total time from 30 minutes to 1 hour.
- Change total time from 30 minutes to 5 minutes.
- Change move time from 60 seconds to 30 seconds.
- Change from limited total time to unlimited total time.
- Change from limited move time to unlimited move time.
- Switch between any of the four clock configurations.

The user must not need to restart the match.

### Required behavior

When settings change:

1. Validate the new configuration.
2. Apply it to the authoritative game controller.
3. Update both player interfaces.
4. Update the visible timers immediately.
5. Notify both AI players through their next game-context request.
6. If an AI request is currently running, cancel and resubmit it when its context or deadline has materially changed.
7. Ignore stale responses from earlier requests.

Do not reset the overall match elapsed time when the total-time limit changes.

Calculate the new remaining time from the match's actual start time.

For example:

- Match has already run for 20 minutes.
- Original total limit was 30 minutes.
- User changes it to 60 minutes.
- New remaining time becomes 40 minutes.

Likewise, if the new overall deadline is already in the past, end the match immediately under the appropriate result rule.

For a changed move-time limit, calculate remaining time using the actual elapsed duration of the current turn. If the newly configured limit has already expired, trigger the timeout immediately.

Every clock or rule change must be recorded in the match event history.

---

# 9. AI MOVE GENERATION PROTOCOL

Models must not directly control chess state.

They are permitted to submit a proposed chess move and an optional short explanation.

Give each AI a structured game context containing:

- Current side to move.
- Current FEN.
- PGN or relevant move history.
- Legal moves in UCI notation.
- Captured-piece information.
- Current game status.
- Clock configuration.
- Remaining total time.
- Remaining move time.
- Latest rule changes.
- Any relevant timeout warnings.

Use structured output.

A preferred response format is:

{
  "move": "e2e4",
  "comment": "A short explanation of the move."
}

The parser must be robust against:

- Markdown fences.
- Extra text before or after JSON.
- Invalid JSON.
- Missing fields.
- Invalid UCI notation.
- Illegal moves.
- Unexpected API responses.
- Empty responses.
- Provider errors.

Only accept a move that:

1. Can be parsed.
2. Belongs to the active player.
3. Is present in the current legal move list.
4. Is still legal in the latest authoritative position.
5. Belongs to the currently active request and turn.

Use unique request IDs and turn IDs to prevent old asynchronous responses from being committed after an undo, cancellation, timeout, or rule change.

A move must be committed atomically.

Never let two overlapping requests commit competing moves.

### Model explanation

Show a concise model explanation when the model provides one.

Do not require hidden chain-of-thought or assume every provider exposes it.

The game must function even when a model returns only a legal move.

---

# 10. SECURITY — PREVENT AI CHEATING

This requirement is as important as chess correctness.

The AI is a chess player, not an administrator.

AI models must not be able to:

- Read the application's source code.
- Modify internal chess logic.
- Modify the database or stored game state.
- Change game rules.
- Manipulate clocks.
- Alter previous moves.
- Undo their moves.
- Force a win.
- Change captured-piece records.
- Access API keys or unrelated user secrets.
- Execute arbitrary commands.
- Read the host filesystem.
- Directly access internal application services beyond the intended move-submission interface.

### Architecture and isolation

Enforce a strict separation between:

**Trusted application layer**
- Chess engine.
- Game state.
- Clock manager.
- Rules and settings.
- Move validator.
- Result calculation.
- Audit log.

**Untrusted AI layer**
- External model.
- Provider response.
- Proposed move.
- Optional explanation.

The model receives only the information needed to play chess.

Do not expose source code, filesystem tools, shell tools, database tools, or unrestricted application APIs to the model.

Treat every model response as untrusted input.

Never execute model-generated code.

Do not let the AI send arbitrary state-changing commands.

The only permitted AI action is proposing a move through a strictly validated interface.

Enforce authorization server-side. Hiding an undo button from an AI is not sufficient protection.

### Immutable match history

Keep an authoritative event history for:

- Accepted moves.
- Rejected moves.
- Timeouts.
- Undo events.
- Clock changes.
- Rule changes.
- Provider failures.
- Game termination.

Do not allow AI players to rewrite or delete events.

---

# 11. PERFORMANCE AND RELIABILITY

The application must be responsive even when models are slow or remote servers become unavailable.

Implement:

- Asynchronous AI requests.
- Request cancellation.
- Request timeouts.
- Stale-response rejection.
- Connection health checks.
- Provider error handling.
- Controlled retry policies.
- Non-blocking clock updates.
- Safe state synchronization.
- Streaming where supported.
- Graceful handling of dropped connections.

Use monotonic timing for deadlines so that system-clock changes do not corrupt elapsed-time calculations.

Do not use arbitrary short timeouts that terminate otherwise valid long-running model generations in unlimited-move mode.

Unlimited time does not mean unlimited unresponsive waiting: the UI must still show progress, support cancellation, and recover from provider failure.

Do not silently substitute another model or randomly invent an AI move after a failed request.

For model evaluation, record failed generations and illegal attempts rather than hiding them.

---

# 12. MODEL EVALUATION AND MATCH STATISTICS

This project is intended to compare the chess-playing capabilities of different AI models.

Make evaluation data available without allowing it to interfere with the game.

Record, where available:

- White and Black model names.
- Provider and connection type.
- Reasoning-effort setting.
- Number of accepted moves.
- Illegal move attempts.
- Parsing failures.
- Retry count.
- Average response time.
- Total thinking time.
- Timeout losses.
- Checkmates.
- Draws.
- Captured-piece counts.
- Provider errors.
- Game duration.

Show useful statistics after the match.

Allow users to inspect the move history and export PGN.

Do not fabricate token counts, reasoning statistics, or performance data that the provider does not supply.

The game must not use Stockfish or another chess engine to secretly choose moves for the AI players. A chess-rules library may validate moves, but the selected model must actually choose its own moves.

Any future optional analysis engine must be clearly separated from the player's move-generation system.

---

# 13. USER INTERFACE — PREMIUM CHESS EXPERIENCE

Build a professional, modern, polished interface.

Visual direction:

- Premium and elegant.
- Balanced light/dark appearance.
- Not excessively dark.
- Not excessively white.
- Clear typography.
- Comfortable spacing.
- Subtle animations.
- Excellent contrast.
- Responsive layout.
- Professional chessboard design.

Use `Extra/ChessBoardImage.png` as a visual reference or suitable interface asset. Do not replace the functional chessboard with a static image.

The application must open in the user's default web browser when launched, where supported by the development environment.

### Main screen

Provide:

- Interactive chessboard.
- White player information.
- Black player information.
- Current turn indicator.
- Captured pieces.
- Move history.
- Current match status.
- Total-time display when enabled.
- Move-time display when enabled.
- AI thinking indicator.
- Provider connection status.
- Reasoning-effort information.
- Game controls.

### Configuration screen

Provide independent White and Black configuration panels.

Each panel must support:

- Human or AI player selection.
- Provider selection.
- Model selection when supported.
- Local/custom endpoint configuration.
- API key configuration when required.
- Colab URL connection.
- Connection test.
- Reasoning-effort selection.
- Supported generation settings.

### Live match controls

Provide:

- Start game.
- Pause/resume where appropriate.
- Resign.
- Restart.
- Human undo, only in Human-vs-AI.
- Clock/rule configuration.
- Change settings during a match.
- Confirm potentially destructive actions.

Do not expose undo in AI-vs-AI mode.

### AI-vs-AI presentation

The user must be able to observe both models playing in real time.

Show:

- Which model is thinking.
- Which side is active.
- The submitted and accepted move.
- A concise explanation when available.
- Response time.
- Move history.
- Current board position.

Avoid clutter. Use collapsible areas for technical logs and detailed provider information.

Make the board usable on different screen sizes.

---

# 14. PROJECT QUALITY AND ARCHITECTURE

Use the existing project stack if it is suitable.

If no usable stack exists, select a maintainable full-stack architecture appropriate for a local-first chess application with remote AI integrations.

Prefer:

- A clear separation of frontend and backend responsibilities.
- Typed interfaces where supported.
- A centralized chess-rules engine.
- Provider adapters.
- A centralized clock manager.
- A centralized game-state controller.
- Structured logging.
- Configuration validation.
- Automated testing.

Do not create unnecessary microservices.

Do not introduce excessive dependencies.

Avoid giant files containing unrelated application responsibilities.

Use clean module boundaries.

Keep the implementation maintainable and suitable for adding more providers later.

Do not sacrifice correctness for premature optimization.

---

# 15. REQUIRED TESTING

Do not consider the application complete because the homepage opens.

Create and run automated tests.

## Chess rule tests

Test at least:

- Standard starting position.
- Normal legal moves.
- Illegal moves.
- Check.
- Checkmate.
- Stalemate.
- Castling.
- En passant.
- All four promotion choices.
- Repetition.
- Fifty-move draw claims.
- Seventy-five-move draw.
- Fivefold repetition.
- Insufficient material.
- FEN import/export.
- PGN export.

## AI integration tests

Test:

- Successful model connection.
- Failed model connection.
- Model discovery.
- Unsupported reasoning settings.
- Valid JSON move.
- Extra-text response.
- Malformed JSON.
- Missing move.
- Illegal move.
- Stale response.
- Cancelled request.
- Provider timeout.
- Disconnected Colab endpoint.
- Model recovery and retry.

## Clock tests

Test all four modes.

Test:

- Move-time expiration.
- Overall-time expiration.
- Dynamic total-time increases.
- Dynamic total-time decreases.
- Switching between clock modes.
- Changing move-time during an active turn.
- The one-fourth restriction.
- Notifications.
- Simultaneous clock-event handling.
- Long-duration timing without UI freezing.

Use a controllable/fake clock for deterministic automated tests instead of making the test suite wait for real minutes.

## Security tests

Verify that:

- AI cannot directly modify the board.
- AI cannot execute application commands.
- AI cannot change game rules.
- AI cannot manipulate clocks.
- AI cannot invoke undo.
- AI cannot overwrite previous moves.
- AI cannot submit a move for the wrong color.
- AI responses from expired requests are ignored.
- API keys are not exposed through the frontend or logs.

## Game-mode tests

Test:

1. AI vs AI.
2. Human as White vs AI.
3. AI as White vs Human.
4. Different providers on both sides.
5. Same provider with different models.
6. Local AI vs remote AI.
7. Colab AI vs API AI.
8. Human undo over multiple moves.
9. Undo unavailable in AI-vs-AI.
10. Correct game completion and result reporting.

Run the tests and fix discovered problems. Do not merely write test files without executing them.

---

# 16. IMPLEMENTATION WORKFLOW

Follow this order.

### Phase 1 — Workspace inspection

Read Rule.md, inspect the workspace, review assets and understand the current architecture.

### Phase 2 — Reference research

Inspect the reference repositories and determine which chess, AI integration, and Colab components are useful.

### Phase 3 — Architecture

Define the actual modules, data structures, provider interfaces, game-state lifecycle, clock lifecycle, and security boundaries.

Do not over-engineer.

### Phase 4 — Chess foundation

Build the authoritative game controller, legal move validation, game history, and terminal-position handling.

Test the chess foundation before introducing LLM providers.

### Phase 5 — AI provider integration

Implement local, API-compatible, custom endpoint, and Colab adapters.

Implement connection testing, model detection, reasoning settings, structured move submission, error handling, and retries.

### Phase 6 — Clock system

Implement all four time modes, dynamic clock changes, warning thresholds, timeout results, and cancellation/resubmission behavior.

### Phase 7 — Security

Enforce the separation between untrusted AI responses and trusted game state.

### Phase 8 — Interface

Build the complete chessboard interface, model configuration, move history, live match experience, and dynamic controls.

### Phase 9 — Testing

Execute the chess, integration, clock, security, and game-mode tests.

Fix failures.

### Phase 10 — Final verification

Launch the actual application.

Verify that the browser opens, the chessboard works, both AI sides can connect, and complete games can be played.

---

# 17. FINAL ACCEPTANCE CRITERIA

The project is complete only when all of the following are true:

- A real interactive chess game works.
- The authoritative engine rejects every illegal move.
- AI-vs-AI works with independently configured models.
- Human-vs-AI works with either human color.
- Local AI integration works.
- API-based AI integration works.
- Remote URL-based integration works.
- Colab integration follows the actual inspected Colab-Crush protocol.
- Reasoning settings are detected and configured honestly.
- All four clock modes work.
- Dynamic clock and rule changes work during a match.
- Time warnings and timeout handling work.
- A shared overall deadline produces the required capture-count result.
- Human undo works in Human-vs-AI.
- AI cannot undo.
- AI cannot alter the chess engine or game state.
- Stalemate, checkmate, and draws are handled correctly.
- The application does not freeze when an AI is slow or unavailable.
- The automated tests pass.
- The application launches successfully in a browser.
- Setup and usage instructions are documented.

Create a README containing:

- Project description.
- System requirements.
- Installation instructions.
- Startup instructions.
- Provider configuration instructions.
- Ollama setup.
- LM Studio setup.
- API configuration.
- Google Colab connection workflow.
- Clock-mode explanations.
- Testing instructions.
- Known limitations.

Also provide `.env.example` when environment variables are used.

## FINAL INSTRUCTION

Start working in the current workspace.

Read `Rule.md` before changing files.

Inspect the source material, then implement the complete application.

Do not stop after providing a plan.

Do not use fake models, dummy chess moves, mock provider connections, or simulated success as substitutes for real functionality.

When a provider cannot be tested because credentials or a remote server are unavailable, implement the genuine integration, test everything possible with mocks and protocol-level tests, and clearly document what still requires real credentials.

Make sensible engineering decisions without repeatedly asking the user to approve routine implementation details.

Preserve existing work, execute the tests, fix problems, and verify the finished application.

**Build Chess Arena as a real, secure, extensible AI chess platform — not merely a chessboard demo.**
