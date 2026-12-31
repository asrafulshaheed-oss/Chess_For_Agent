This is your **final upgrade and release-management prompt** for Chess Arena. It instructs the coding agent to implement all the new features, preserve existing functionality, thoroughly test everything, and—most importantly—not upload anything to GitHub until it has completed its final review and obtained your explicit permission.

I've also included two important safeguards: private model reasoning cannot always be accessed through APIs, so the application must show whatever reasoning or progress the provider actually exposes; and API keys must never be committed to either repository.

# CHESS ARENA — MAJOR FEATURE UPGRADE, UI REENGINEERING, CONTEXTUAL AI, AND DUAL-GITHUB RELEASE

## ROLE AND EXPECTATIONS

Act as a Principal Software Architect, Senior Full-Stack Developer, AI Infrastructure Engineer, Chess Engine Specialist, UI/UX Designer, Distributed Systems Engineer, Reliability Engineer, and GitHub Release Engineer.

You are continuing development of the existing Chess Arena project.

Your task is to upgrade the actual existing application with the requirements below.

This is an implementation task, not a brainstorming session.

You must inspect the existing project, understand its architecture, preserve all working functionality, implement the requested features, execute tests, conduct a rigorous final review, and prepare the application for publication to two GitHub repositories.

**Do not upload or push anything to GitHub until the entire project has passed the final verification process and the user has explicitly approved publication.**

---

# 1. FIRST: INSPECT BEFORE MODIFYING

Before implementing anything:

1. Read the complete `Rule.md`.
2. Read the existing Chess Arena project specification.
3. Inspect the entire project structure.
4. Inspect the current `index.html`.
5. Inspect existing chess engine and AI provider implementations.
6. Inspect all current features and identify what is already operational.
7. Inspect `README.md`.
8. Inspect `.gitignore`, Git configuration, existing remotes, branches, and uncommitted changes.
9. Inspect the existing `progress/` documentation.
10. Identify technical debt, known issues, and incomplete features.

Do not assume that a feature is missing simply because its implementation is not immediately obvious.

Do not replace working implementations with unnecessary new implementations.

Do not destroy existing project data or overwrite unrelated changes.

Follow the existing `Rule.md` requirements, including:

- Working-directory restrictions.
- Five-minute progress updates.
- Advanced performance engineering.
- Parallel execution without freezing the application.
- Fault tolerance.
- Linux compatibility.
- Final verification.

Preserve all existing Chess Arena functionality, particularly:

- AI vs AI.
- Human vs AI.
- Local models.
- API-based models.
- Google Colab and remote GPU connections.
- Reasoning-effort selection.
- All four clock configurations.
- Dynamic clock changes.
- Legal-move enforcement.
- Human-only undo in Human-vs-AI.
- Anti-cheating architecture.
- Model performance statistics.

New features must integrate with these existing systems rather than break them.

---

# 2. CRITICAL REQUIREMENT: KEEP index.html IN THE PROJECT ROOT

The main application entry point MUST be:

`~/Shared/All-Projects/Github_Projects/Series-C/Chess_For_Agent/index.html`

This location is mandatory.

I want to open the application by simply clicking `index.html` in my file manager.

I also want to publish the application through GitHub and potentially host it using GitHub Pages.

### Requirements

- Keep `index.html` directly inside the project root.
- Do not move it into a separate frontend directory.
- Do not replace it with an index file hidden inside a build directory.
- Do not make launching the UI dependent on an unnecessarily complicated startup procedure.
- Keep the interface compatible with static hosting.
- Preserve a working direct-open experience through `file://` wherever supported.
- Test both direct file opening and local HTTP hosting.
- Ensure that all required frontend assets resolve correctly.

If the existing application uses a backend, preserve its architecture.

However, make the frontend capable of running as a static application wherever technically possible.

### Important static-hosting limitation

GitHub Pages provides static hosting, not a private backend.

Some API providers, local inference servers, and remote endpoints may impose CORS restrictions or require server-side authentication.

Design the application accordingly:

- Direct-browser provider connections when supported.
- Optional local gateway/backend when necessary.
- Proper CORS error reporting.
- No fake connection-success messages.
- Clear instructions when a provider requires a local proxy.

Never hardcode API keys into `index.html` or any published JavaScript file.

The application must explain the difference between local standalone execution, optional backend-assisted execution, and GitHub Pages hosting.

---

# 3. MAJOR UI/UX REENGINEERING

Upgrade the existing interface into a premium, polished, professional chess application.

The design should feel modern and elegant without becoming excessively dark or excessively white.

### Visual requirements

- Modern chess pieces.
- Beautiful chessboard.
- Elegant square colors.
- Smooth hover interactions.
- Smooth piece movement.
- Modern selection indicators.
- Clear legal-move indicators.
- Attractive captured-piece presentation.
- Premium typography.
- Proper spacing.
- Balanced light/dark appearance.
- Responsive layout.
- Smooth transitions.
- Accessible text contrast.
- Excellent desktop experience.
- Proper mobile and tablet adaptation.

Avoid an unnecessarily complicated interface.

Use the existing `Extra/ChessBoardImage.png` as a reference where appropriate.

Do not use a static chessboard image instead of a functioning interactive board.

Maintain accurate orientation, chess notation, coordinates, and board state.

---

# 4. COMPLETE INPUT AND CONFIGURATION PANEL

The main web interface must contain clearly organized input fields, dropdowns, and selectable options.

Do not hide essential configuration behind source-code changes.

Create a polished configuration panel with separate White and Black player settings.

## Required input controls

### A. Provider selection

Allow the user to choose:

- Local AI.
- Ollama.
- LM Studio.
- API provider.
- OpenRouter.
- Token Harbor.
- Custom OpenAI-compatible endpoint.
- Google Colab.
- Remote GPU server.

Use dynamic fields appropriate to the selected connection type.

### B. API configuration

Provide:

- API key input.
- API provider selection.
- Base URL input.
- Model input or model-selection dropdown.
- Connection test.
- Connection status.

API keys should be masked by default.

Never display the complete secret after the user has entered it.

Do not send keys to unrelated services.

### C. Local model configuration

Provide:

- Local server/base URL.
- Model name.
- Model discovery where supported.
- Connection test.
- Reasoning configuration.
- Generation configuration where supported.

### D. Google Colab configuration

Provide:

- Colab connection URL input.
- Optional authentication input where required.
- Connection test.
- Model discovery where supported.
- Reasoning-effort selection.
- Connection status.

Follow the actual `Colab-Crush` protocol and existing project integration.

Do not invent endpoint formats.

### E. Reasoning configuration

Provide a selectable reasoning-effort control.

Support provider/model-specific values such as:

- Auto.
- Low.
- Medium.
- High.
- Extra High.
- Maximum.
- Other supported provider-specific settings.

Only expose capabilities actually supported by the selected provider/model.

Do not send unsupported reasoning parameters.

### F. Additional options and features

Provide an expandable configuration area containing relevant selectable controls, such as:

- Generation temperature.
- Maximum output tokens.
- Streaming enable/disable.
- Model timeout configuration.
- Retry configuration.
- Thinking/activity display.
- Optional AI commentary.
- Match-memory configuration.
- Other genuinely supported features.

Each option must be implemented and connected to actual application behavior.

Do not create decorative controls that do nothing.

### G. Configuration validation

Validate:

- Missing endpoints.
- Invalid URLs.
- Missing required API keys.
- Invalid model identifiers.
- Unsupported parameters.
- Conflicting clock settings.
- Invalid generation parameters.

Display understandable errors directly in the UI.

---

# 5. LIVE MODEL THINKING AND ACTIVITY PANEL

This is a high-priority feature.

During an AI turn, display a visible button:

**Open Thinking / Activity**

When clicked, open a polished, expandable panel showing the model's live activity.

### Desired functionality

Where the provider exposes streaming output, show it incrementally.

The panel should support:

- Live generation output.
- Publicly exposed reasoning summaries or reasoning-channel content.
- Current generation status.
- Request stage.
- Time spent thinking.
- First-token latency.
- Token statistics where available.
- Streaming status.
- Retry status.
- Connection interruptions.
- Cancellation and recovery events.

For example, the panel could display:

"Analyzing current position..."

"Considering candidate moves..."

"Response generation started..."

"Evaluating the available legal moves..."

"Proposed move: Nf3."

These are examples of user-visible activity messages, not fabricated claims about actual internal computation.

### Important reasoning restrictions

Different models and providers expose different reasoning interfaces.

Some expose reasoning-related tokens or summaries. Others do not.

Never claim to expose private hidden chain-of-thought when the provider does not provide access to it.

Never fabricate reasoning text.

When private reasoning is unavailable, display:

- Actual streamed output.
- Provider-exposed summaries.
- Generation progress.
- Current request state.
- Other verifiable activity.

The chess game must continue to function even when reasoning information is unavailable.

### Performance requirements

Opening and closing the thinking panel must not:

- Freeze the chessboard.
- Stop the clocks.
- Block the backend.
- Interrupt the model request.
- Cause additional duplicate generations.

Allow the panel to remain open during an entire generation.

---

# 6. TOTAL MATCH ELAPSED-TIME COUNTER

Add a permanent match-duration counter.

This counter must work in all four clock configurations.

It must exist even when:

- Total time is unlimited.
- Move time is unlimited.
- Both are limited.
- Only one is limited.

Display the total elapsed match time prominently.

For example:

`MATCH DURATION: 00:24:35`

The counter begins when the game starts.

It must:

- Continue while either player is thinking.
- Continue during normal play.
- Remain accurate during model switching.
- Remain accurate during provider reconnection.
- Follow explicitly defined pause behavior.
- Remain visible until the match ends.

When total time is limited, show both:

- Total elapsed time.
- Remaining total time.

When move time is limited, also show:

- Current turn elapsed time.
- Remaining move time.

Use a monotonic clock for elapsed-duration calculations.

The UI timer must not be the authoritative source of timeout decisions.

Use the trusted game controller.

---

# 7. WIN, LOSS, AND DRAW ANIMATIONS

Implement polished match-result animations.

### When White wins

Display a clear winning animation for White and a corresponding loss state for Black.

### When Black wins

Display a clear winning animation for Black and a corresponding loss state for White.

### When the game is drawn

Display an appropriate draw animation.

Possible visual effects include:

- Elegant result panels.
- Subtle particle effects.
- Smooth board transitions.
- Animated result text.
- Appropriate highlighting of the winning side.
- Subtle celebration effects.

Avoid excessive visual effects that reduce performance.

Animations must never block game termination, result recording, or navigation.

Respect reduced-motion accessibility preferences.

The result must always reflect the authoritative chess engine and clock manager.

Never determine a winner from an animation or frontend-only state.

---

# 8. DYNAMIC PROVIDER, MODEL, AND API SWITCHING DURING A MATCH

This is a mandatory feature.

The user must be able to change AI configurations during an active match without restarting the entire game.

Examples:

- Switch from OpenRouter to local Ollama.
- Switch from local AI to Google Colab.
- Switch from Colab to an API provider.
- Change API key.
- Change base URL.
- Change model.
- Change reasoning effort.
- Switch from one remote GPU endpoint to another.

The ability must work independently for White and Black.

### Required behavior

The user must be able to open the active player's configuration panel, modify settings, test the new connection, and apply the changes.

Support both:

- Apply after the current legal move completes.
- Cancel the current inference and switch immediately for the same turn.

When switching immediately:

1. Preserve the authoritative chess position.
2. Cancel the old inference request.
3. Close abandoned streams.
4. Invalidate the old request ID.
5. Retain the active turn.
6. Preserve the actual remaining move time.
7. Verify the new provider configuration.
8. Submit a new request to the replacement model.
9. Reject any response from the obsolete request.
10. Accept only one valid legal move.

Do not change the board simply because an API key or model was changed.

Do not accidentally cause two AI models to move for the same turn.

Do not reset match elapsed time.

Record which provider and model generated every accepted move.

### Mid-game reasoning changes

Allow the user to change reasoning effort during an active game.

Apply the new setting either:

- To the current turn through safe cancellation and resubmission.
- To the next turn when selected.

Make the behavior explicit in the UI.

Do not silently ignore the change.

If the replacement setting is unsupported, explain the problem instead of pretending it was applied.

---

# 9. OPTIONAL AI AND HUMAN COMMENTARY SYSTEM

Introduce a lightweight commentary and interaction system.

This feature is intended to make matches feel more alive.

Both AI agents and human players must have the opportunity to comment.

Commenting is completely optional.

No participant must comment.

No participant must reply.

No participant must say something positive.

Natural examples include:

- Nice move!
- Good game.
- Well played.
- My bad.
- Interesting.
- You noob.
- Fool.
- That's clever.
- Hurry up!
- What are you thinking?
- Longer time, please.

These are examples, not a mandatory vocabulary.

### Strict word limit

Maximum: 10 words per comment.

The recommended length is:

- 2 words.
- 3 words.
- 4 words.

Validate the maximum ten-word limit for both human and AI comments in the trusted application layer.

Do not rely on model instructions alone.

### Human commenting

Provide a visible comment input box in the web interface.

The human can:

- Type a message.
- Submit it.
- See their own comment.
- See opponent comments.

Show a clear remaining-word counter.

Reject submissions exceeding ten words.

Escape rendered content and protect against HTML/script injection.

### AI commenting

Inform both AI agents that an optional commentary feature exists.

Each AI agent may independently decide whether to comment.

Comments must be optional and must not be generated at the expense of a valid chess move.

An AI should be able to make a move without providing any comment.

Support an optional comment field alongside the proposed move when the model returns one.

Example:

{\
"move": "e2e4",\
"comment": "Let's see what you've got!"\
}

Validate the comment independently from the move.

An invalid or excessively long comment must never invalidate an otherwise legal chess move.

When the provider cannot generate a comment through the normal response, an optional separate low-priority request may be used.

However, commentary must not block move generation, consume the active move budget unnecessarily, or create duplicate generations.

### AI awareness of comments

An AI agent must receive relevant opponent comments in its subsequent game context.

For example:

Human: "Nice move!"

AI receives that comment as part of the next turn's context.

The AI may respond, ignore it, or make another independent comment.

Do not require conversational reciprocity.

### AI vs AI

Both AI agents must be able to see each other's comments.

The human observing the match must also see all comments.

The interface should display comments in a dedicated commentary feed or elegant speech bubbles.

### Animation

Comments should appear with subtle, smooth animations.

Do not obscure important parts of the chessboard.

Provide timestamps and identify the speaker.

---

# 10. FINAL GAME REVIEW AND POST-MATCH DISCUSSION

After a match finishes, initiate a post-match review process.

## Human vs AI

The AI should provide a review of the completed game for the human player.

The review should ideally be approximately 2–3 lines, although this is not a strict limit.

Include useful observations such as:

- Important turning points.
- Strong moves.
- Mistakes.
- Tactical opportunities.
- How the result was achieved.
- Possible improvements.

The review must be based on the actual recorded game.

## AI vs AI

Both AI agents should independently be offered the opportunity to provide a final review.

They can comment on:

- Their own performance.
- Their opponent's strategy.
- Important moves.
- The final result.
- What could have been played differently.

Each agent should receive the completed match context and the other agent's final review when available.

The human observer must be able to read both reviews.

The reviews should be displayed clearly in the post-match screen.

### Important restrictions

Do not request hidden chain-of-thought.

Use genuine model-generated evaluations based on the available game history.

Do not fabricate tactical accuracy or chess-engine evaluations.

If deeper objective analysis is available through an optional chess analysis engine, clearly distinguish engine analysis from the models' own reviews.

Post-match reviews must not alter:

- The board.
- The game result.
- The move history.
- The clock result.
- Model performance records.

Post-match analysis must not delay game termination.

---

# 11. PERSISTENT CONTEXT-AWARE MATCH MEMORY

This is one of the most important intelligence-related features.

A new AI match should not necessarily begin as if the model has never encountered the previous games.

The system should maintain persistent knowledge of previous matches.

Even after 100 rematches, relevant previous match summaries must remain available.

### What to remember

For every completed game, store:

- Match ID.
- Date and time.
- White player identity.
- Black player identity.
- Model and provider information.
- Final result.
- Winner, loser, or draw.
- Total match duration.
- Move history.
- Relevant FEN positions.
- Important turning points.
- Captured-piece statistics.
- Major tactical mistakes identified.
- Successful strategies.
- AI final reviews.
- Relevant comments.
- Timeout events.
- Provider reliability information where useful.

### New-game preparation

When a new match begins, prepare a contextual memory package for each AI player.

Give the AI relevant information about previous matches.

Examples:

"You lost the previous two games after neglecting king safety."

"Your opponent frequently uses aggressive openings."

"In a previous match, you missed a tactical opportunity."

"Your previous games show repeated problems with queen development."

These observations must be grounded in actual stored match data.

Do not invent weaknesses or historical outcomes.

### Persistent storage

Store match records persistently across:

- New games.
- Rematches.
- Browser refreshes.
- Application restarts.

Use the appropriate storage architecture, such as IndexedDB for browser-based static hosting or the project's existing database.

Do not lose match memory merely because the user starts a new game.

### Context management

Do not blindly inject unlimited raw match histories into every prompt.

Use a hierarchical memory architecture:

1. Persistent complete match records.
2. Compact per-match summaries.
3. Cumulative player-performance summaries.
4. Relevant historical mistake records.
5. Recent match summaries.
6. Targeted retrieval of relevant older matches.

Make historical summaries accessible even when there are hundreds of matches.

Use indexing and retrieval rather than unnecessarily loading every raw game into every AI request.

Preserve a way to inspect the complete historical record.

Use the appropriate context budget for each model.

Never exceed the model's context window through uncontrolled memory injection.

### Model identity

Associate match memories with the correct player/model identity.

Distinguish between:

- Model name.
- Provider.
- Model version where available.
- Player seat.
- User-defined AI identity.

Changing a provider must not accidentally erase a player's historical records.

Allow the user to choose whether memories are shared across AI configurations or kept separate.

### Learning honesty

The application is not automatically fine-tuning the AI model.

Historical match summaries are context supplied to future prompts.

Never claim that a model has permanently learned from previous matches unless actual training or fine-tuning has occurred.

Clearly distinguish prompt-based memory from model-weight training.

### Memory management

Provide appropriate controls to:

- View match history.
- Search previous matches.
- Open a detailed match.
- View the AI's historical reviews.
- Inspect saved mistakes.
- Export records.
- Delete selected records.
- Clear all match memory.

Make memory persistence transparent.

---

# 12. UPGRADE README.md — PREMIUM DOCUMENTATION

Completely redesign the existing `README.md` while preserving technical accuracy.

The README should look professional and polished.

Use:

- Clean Markdown.
- A clear title.
- Attractive section organization.
- Short descriptions.
- Feature highlights.
- Useful badges only when accurate.
- Installation instructions.
- Screenshots where available.
- Usage examples.
- Configuration examples.
- Provider documentation.
- Clock-mode explanations.
- AI commentary documentation.
- Match-memory explanation.
- Troubleshooting.
- Testing instructions.
- Deployment instructions.

### Use HTML details blocks intelligently

Use `<details>` and `<summary>` to make the README easier to navigate.

Good candidates include:

- Installation details.
- Provider-specific configuration.
- Advanced options.
- API configuration.
- Colab setup.
- Troubleshooting.
- Technical architecture.
- Developer documentation.

Do not wrap every paragraph in a details block.

Do not use them where a visible section heading is more useful.

Keep the primary project overview and essential features immediately visible.

The README must remain readable on GitHub.

Do not include private keys, confidential endpoints, or personal local filesystem information unnecessarily.

Ensure every instruction in the README actually matches the implemented software.

---

# 13. RELIABILITY AND ANTI-HANG REQUIREMENTS

The existing project has a history of AI requests getting stuck for unexplained reasons.

Do not weaken or bypass the reliability mechanisms established in `Rule.md`.

In particular, new features must not introduce new blocking operations.

Test:

- Thinking-panel rendering during streaming.
- Provider switching during generation.
- Reasoning changes during generation.
- Colab disconnection.
- API key replacement.
- Optional commentary generation.
- Simultaneous AI responses.
- Match memory retrieval.
- Post-match reviews.
- Browser refresh during a match.
- Slow model responses.
- Cancelled requests.
- Stale responses.
- Network interruptions.

A commentary or review operation must not block the chess engine.

Historical memory retrieval must not freeze the board.

Animations must not block clocks.

An AI provider outage must not freeze the application.

Every asynchronous task must have a controlled lifecycle, meaningful error handling, cancellation, resource cleanup, and stale-response protection.

Never allow infinite retries.

Never silently fabricate model success.

---

# 14. PERFORMANCE AND QUALITY

Maintain the existing performance requirements.

Use:

- Efficient data structures.
- Controlled asynchronous processing.
- Non-blocking I/O.
- Appropriate caching.
- Indexed persistent storage.
- Efficient DOM updates.
- Bounded concurrency.
- Incremental rendering.
- Safe cancellation.
- Appropriate algorithmic complexity.

Avoid:

- Unnecessary polling.
- Excessive DOM re-rendering.
- Memory leaks.
- Unbounded comment feeds.
- Unbounded logs.
- Uncontrolled historical context growth.
- Duplicate inference requests.
- Excessive animation calculations.

Optimize through measurement, not guesswork.

Do not sacrifice chess correctness or reliability for raw speed.

---

# 15. REQUIRED TESTING

Before considering the upgrade complete, execute thorough testing.

## A. Entry point and hosting tests

- Open `index.html` directly using `file://`.
- Test the local HTTP deployment.
- Verify all assets.
- Verify all frontend routes and controls.
- Test static-hosting compatibility.
- Identify any functions requiring a backend.
- Verify that GitHub Pages deployment does not depend on missing local files.

## B. Provider and switching tests

- Local to local.
- API to API.
- Local to API.
- API to local.
- Colab to API.
- API to Colab.
- Colab to local.
- Mid-game API key replacement.
- Mid-game base URL replacement.
- Mid-game model replacement.
- Mid-game reasoning change.
- Cancelled old requests.
- Rejected stale responses.

## C. Thinking-panel tests

- Streaming output.
- Non-streaming output.
- Hidden reasoning unavailable.
- Provider-generated summaries.
- Connection interruption.
- Cancelled generation.
- Panel opened and closed during generation.

## D. Clock tests

- All four existing clock modes.
- Total elapsed-time display.
- Dynamic clock changes.
- Model switching without clock reset.
- Pause/resume behavior.
- Timeout handling.
- Game-end timer behavior.

## E. Commentary tests

- Human comment.
- AI comment.
- AI-vs-AI commentary.
- Maximum ten words.
- Eleven-word rejection.
- Empty comment.
- Unicode and punctuation.
- HTML/script injection.
- No-response behavior.
- Comment visible to both players and observer.

## F. Post-match review tests

- Human-vs-AI review.
- AI-vs-AI dual review.
- Reviews based on actual game records.
- Failed review generation.
- Delayed model response.
- Review availability without delaying match termination.

## G. Match-memory tests

- First game.
- Second game.
- Repeated rematches.
- Browser refresh.
- Application restart.
- More than 100 recorded games.
- Memory retrieval for the correct player.
- Model/provider replacement.
- Context-window limits.
- Data export.
- Data deletion.

## H. UI tests

- Modern board presentation.
- Responsive layout.
- Winner animation.
- Loser animation.
- Draw animation.
- Thinking panel.
- Commentary feed.
- Configuration panels.
- Accessibility and reduced-motion support.

Use deterministic automated tests and mock providers wherever external credentials are unavailable.

Execute the tests.

Do not merely create test files and claim success.

---

# 16. FINAL REVIEW — DOUBLE-CHECK EVERYTHING

This requirement is mandatory.

After implementation, conduct a separate final review.

Do not immediately publish after finishing the code.

Review the complete project independently.

### Code review

Check:

- Incorrect logic.
- Broken imports.
- Duplicate functions.
- Unused code.
- Race conditions.
- Deadlocks.
- Resource leaks.
- Memory growth.
- Security weaknesses.
- Exposed credentials.
- Incorrect clock behavior.
- Chess-rule regressions.
- Broken provider integrations.
- Broken cancellation.
- Incorrect model switching.
- Context-memory corruption.
- Invalid word-count validation.

### UI review

Check:

- Visual consistency.
- Mobile layout.
- Desktop layout.
- Broken controls.
- Misleading statuses.
- Incorrect animations.
- Accessibility.
- Missing assets.
- Console errors.

### Documentation review

Check that:

- README instructions are accurate.
- Setup steps work.
- Configuration examples are valid.
- The root `index.html` is documented.
- Hosting limitations are clearly described.
- New features are documented.
- No unsupported capabilities are claimed.

### Security review

Check:

- No API keys committed.
- No real `.env` uploaded.
- No authentication tokens committed.
- No private local endpoint information unnecessarily exposed.
- No credentials in screenshots or logs.
- `.gitignore` is correct.
- No temporary files or build artifacts are accidentally included.

### Regression testing

Verify that all previously working core Chess Arena features still work.

The introduction of new features must not damage existing ones.

### Final release checklist

Create a release checklist and verify every item with actual evidence.

Mark items as:

- PASS.
- FAIL.
- NOT TESTED.
- BLOCKED.

Do not mark an untested feature as PASS.

Fix all critical and high-severity problems before requesting publication approval.

---

# 17. GITHUB PUBLICATION — TWO TARGETS, ONE EXPLICIT APPROVAL GATE

This section is extremely important.

The final intention is to publish or update the finished Chess Arena project in both GitHub locations:

1. `asrafulshaheed-oss`
2. `boss-defender`

These identifiers may represent GitHub accounts or organizations. Do not assume repository names or construct URLs without verifying the actual targets.

## Stage A — Discover the actual repositories

Inspect:

- Existing Git remotes.
- GitHub repository ownership.
- Current repository names.
- Default branches.
- Existing project history.
- Existing branches.
- Repository visibility.
- Current authentication availability.

Use connected GitHub access or GitHub CLI where available.

Determine the exact target repository URL under each intended owner.

Do not guess repository names.

Do not upload the project to an unrelated repository.

If no matching repository exists, identify that fact and ask for the missing repository name or permission to create it.

## Stage B — Prepare both repositories locally

After successful implementation and testing:

1. Inspect `git status`.
2. Review every modified file.
3. Review newly created files.
4. Inspect `.gitignore`.
5. Search for sensitive information.
6. Confirm that root `index.html` is included.
7. Confirm that README and required assets are included.
8. Exclude temporary files, secrets, caches, and local-only artifacts.
9. Prepare appropriate commits if needed.
10. Prepare the publication plan for both targets.

Do not force-push.

Do not overwrite unrelated remote commits.

If remote changes exist, inspect and reconcile them safely.

Preserve existing repository history and unrelated branches.

Do not change public/private repository visibility without explicit permission.

## Stage C — Final approval request

Only after all local implementation, testing, and final review have finished:

Present the user with a concise but complete release report.

Include:

- What was implemented.
- What was fixed.
- What tests passed.
- What tests failed.
- What remains untested.
- Whether the application opens through root `index.html`.
- Whether static hosting is supported.
- Exact first GitHub target URL.
- Exact second GitHub target URL.
- Branch names.
- Whether each repository already exists.
- Whether each will be updated or newly created.
- Any remote conflicts or publication risks.

Then explicitly ask:

"Final verification is complete. May I publish this version to both GitHub repositories listed above?"

**STOP HERE.**

Do not push, upload, create remote repositories, publish releases, or modify GitHub branches until the user explicitly approves.

Do not interpret previous requests to eventually update GitHub as permission to skip this final approval gate.

## Stage D — After explicit user approval

Only after receiving a clear affirmative approval:

1. Fetch the latest remote state.
2. Recheck the intended branches.
3. Ensure there are no newly introduced local or remote conflicts.
4. Upload/update the first verified repository.
5. Verify the resulting commit and remote files.
6. Upload/update the second verified repository.
7. Verify the resulting commit and remote files.
8. Confirm that both repositories contain the intended version.
9. Verify that both contain the correct root `index.html`.
10. Check README rendering and required assets.
11. Report exact repository URLs and published commit hashes.

If the first upload succeeds but the second fails, report the partial publication accurately.

Never claim that both repositories were updated unless both have been independently verified.

Never force-push to solve a conflict.

Never upload secrets or sensitive information.

---

# 18. FINAL ACCEPTANCE CRITERIA

The upgrade is complete only when:

- The existing project has been inspected.
- Previous functionality has been preserved.
- `index.html` remains in the exact project-root location.
- The main interface opens directly where supported.
- Static hosting compatibility has been tested.
- Configuration inputs are operational.
- Provider and model switching work mid-game.
- API keys can be changed mid-game safely.
- Reasoning effort can be changed mid-game.
- Live thinking/activity display works where supported.
- The total elapsed match timer works in every clock mode.
- Winner, loser, and draw animations work.
- Human commentary works.
- AI commentary works.
- The ten-word limit is enforced.
- AI agents receive relevant opponent comments.
- Both AI agents can produce final reviews.
- Persistent contextual match memory works.
- Historical memory remains available after refresh and restart.
- The memory system handles more than 100 games.
- Stalled AI requests remain recoverable.
- The application does not freeze during remote inference.
- README.md has been professionally redesigned.
- Automated tests have been executed.
- Final regression and security reviews have been completed.
- Both GitHub publication targets have been identified.
- The final publication report has been prepared.

**Publishing is a separate final action and must remain blocked until explicit user approval.**

---

# FINAL DIRECTIVE

Work in the existing project directory.

Read `Rule.md`.

Understand the existing architecture.

Preserve working features.

Implement the requested upgrades with professional engineering standards.

Do not fake functionality.

Do not use simulated success as a substitute for actual provider connectivity.

Do not fabricate private reasoning, historical mistakes, model capabilities, or match results.

Do not make optional commentary or reviews interfere with chess gameplay.

Do not let provider switching corrupt an active match.

Do not let historical memory overwhelm the model context.

Keep the application polished, reliable, and maintainable.

Complete all testing and the independent final review.

Prepare both GitHub publication targets.

**Then ask the user for explicit permission before publishing anything to either repository.**

The objective is not merely to add features. It is to deliver a stable, polished, context-aware, extensible Chess Arena that can be safely maintained and published.

**One architectural detail worth emphasizing:** the new match-memory feature should remember previous games at the application level, not pretend to permanently train the models. That way, switching from a local Qwen model to a Colab model or an OpenRouter model doesn't destroy the historical knowledge.

And the GitHub process has a strict approval gate: the agent must finish, test, inspect both repository targets, present the exact URLs and release report, and only then request your permission to publish.