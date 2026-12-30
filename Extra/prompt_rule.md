# MASTER INSTRUCTION: AUDIT, REENGINEER, AND UPGRADE RULE.md

## ROLE

Act as a world-class Principal Software Architect, Senior Systems Engineer, AI Infrastructure Engineer, Concurrency Specialist, Reliability Engineer, Cybersecurity Engineer, Linux Systems Engineer, and Professional Technical Instruction Designer.

Your task is to critically inspect, improve, and rewrite the existing `Rule.md` into a comprehensive, production-grade operating instruction document for AI coding agents working on this project.

This is a RULE FILE, not the application specification.

It must govern how AI agents operate, research, plan, implement, optimize, debug, recover from failures, test, document, and hand over work.

The goal is to make future AI agents significantly more reliable, technically disciplined, efficient, and resistant to getting stuck.

Do not simply add paragraphs to the existing file. Audit its structure, identify ambiguities, contradictions, missing engineering requirements, and weak instructions. Then produce a coherent upgraded version.

---

# 1. FIRST: UNDERSTAND THE EXISTING ENVIRONMENT

Working directory:

`~/Shared/All-Projects/Github_Projects/Series-C/Chess_For_Agent/`

Before making any changes:

1. Read the entire existing `Rule.md`.
2. Inspect the project directory structure.
3. Identify the existing application architecture and technology stack.
4. Inspect the existing project specifications and relevant documentation.
5. Identify existing progress reports and development conventions.
6. Understand which existing instructions must be preserved.
7. Identify instructions that need clarification or stronger enforcement.

Do not assume that the project is empty.

Do not replace useful existing requirements with generic advice.

The purpose is to improve the existing operating rules, not discard their original intent.

## Important distinction

Do not start rebuilding the Chess Arena application as part of this task.

Your primary deliverable is an improved `Rule.md`.

You may inspect the codebase, documentation, configurations, and references to understand what the operating rules need to cover.

Do not make unrelated application changes.

---

# 2. STRICT WORKING-DIRECTORY BOUNDARY

All project work must remain inside:

`~/Shared/All-Projects/Github_Projects/Series-C/Chess_For_Agent/`

This includes:

- Source code.
- Downloaded repositories.
- Dependencies and project-specific tools.
- Temporary files.
- Test files.
- Build artifacts.
- Logs.
- Progress reports.
- Debugging data.
- Generated documentation.
- Backups.

The agent may access files outside this directory only for read-only inspection or research when genuinely necessary.

It must not modify, delete, overwrite, or install anything outside the permitted directory.

Do not interpret permission to inspect external resources as permission to execute arbitrary external commands or modify the host system.

Preserve original files.

Never execute destructive commands without first understanding their exact consequences.

Prefer reversible operations and safe file replacement.

---

# 3. ABSOLUTE PRIORITY: PREVENT AND RECOVER FROM STUCK AI OPERATIONS

This section must be one of the most important parts of the upgraded Rule.md.

A recurring problem in agentic systems is that an AI model starts working, appears operational, but suddenly stops making progress.

This can happen even when:

- The API key is valid.
- The provider endpoint is reachable.
- Google Colab is running.
- The remote GPU server is healthy.
- The model is loaded.
- Other requests work successfully.

A successful connection test does not prove that every subsequent inference request will complete successfully.

Do not treat a healthy endpoint as proof of a healthy generation.

Future agents must design software that actively detects, diagnoses, and recovers from stalled operations.

## 3.1 Understand the different types of stalls

Agents must distinguish between:

1. Connection establishment stalls.
2. DNS resolution failures.
3. TCP connection failures.
4. TLS negotiation failures.
5. HTTP request transmission failures.
6. Server response-header delays.
7. First-token delays.
8. Streaming responses that stop producing data.
9. Models generating unusually slowly.
10. Models spending a long time reasoning before producing output.
11. Infinite or abnormally long generation.
12. Deadlocked asynchronous operations.
13. Blocked event loops.
14. Exhausted connection pools.
15. Locked mutexes or semaphores.
16. Worker-process failures.
17. Thread starvation.
18. Memory exhaustion.
19. GPU out-of-memory conditions.
20. Colab runtime disconnections.
21. Cloudflare Tunnel or other proxy interruptions.
22. SSE/WebSocket parsing failures.
23. Provider rate limits.
24. Internal retry loops.
25. Unhandled exceptions.
26. UI updates stopping while the backend continues working.
27. Backend operations stopping while the UI incorrectly shows activity.
28. Stale responses arriving after a request has already been cancelled.

Do not classify all these problems as generic network failures.

The diagnosis must be based on observable evidence.

## 3.2 Introduce request lifecycle tracking

Every external AI operation must have a clearly defined lifecycle.

Use an explicit state machine where applicable:

- CREATED
- QUEUED
- CONNECTING
- REQUEST_SENT
- WAITING_FOR_HEADERS
- WAITING_FOR_FIRST_OUTPUT
- STREAMING
- PARSING
- VALIDATING
- COMPLETED
- CANCELLING
- CANCELLED
- RETRYING
- FAILED
- TIMED_OUT

Record timestamps for meaningful transitions.

Each request should have:

- Unique request ID.
- Agent/task ID.
- Provider name.
- Model name.
- Start timestamp.
- Current state.
- Last observed progress.
- Request deadline.
- Cancellation token.
- Retry count.
- Relevant error information.

Never allow an operation to remain in an ambiguous state forever.

## 3.3 Watchdog and heartbeat architecture

Require appropriate watchdog mechanisms for long-running tasks.

A watchdog should be capable of determining:

- Is the task still alive?
- Is the worker process responsive?
- Is the connection still alive?
- Is the HTTP response still active?
- Is the model producing output?
- Is the streaming transport sending heartbeat events?
- Has meaningful progress occurred recently?
- Is the UI still receiving state updates?

Keep transport-level heartbeat and actual model-generation progress separate.

For example:

An SSE connection may send keepalive events while the model itself is not producing tokens.

A heartbeat therefore does not automatically prove that inference is progressing.

Likewise, a model may legitimately spend time reasoning without producing visible tokens.

Do not mistake legitimate reasoning latency for a confirmed deadlock.

Use provider-specific, configurable, and adaptive watchdog thresholds.

## 3.4 Use layered timeouts

Every network-backed operation should have appropriate timeout handling.

Consider separate limits for:

- DNS/connect time.
- TLS establishment.
- HTTP response headers.
- Time to first token.
- Inter-token inactivity.
- Overall request duration.
- Queue waiting.
- Tool execution.
- Cancellation acknowledgement.

These must be configurable and appropriate to the provider and model.

Do not apply one arbitrary timeout to every operation.

Do not impose short generation limits on models that legitimately require longer reasoning.

Do not confuse an operational watchdog threshold with the user's chess move-time limit.

For unlimited-move-time chess mode, the application must still be capable of detecting and recovering from stuck requests, but must not silently invent a chess timeout that the user did not configure.

When recovery is exhausted in unlimited-time mode, keep the game state intact and expose an actionable failure state, rather than silently forfeiting or fabricating a move.

When a genuine configured chess move deadline expires, apply the game's timeout rules.

## 3.5 Multi-stage recovery system

The upgraded Rule.md must require agents to design a controlled recovery process.

A recommended recovery sequence:

**Stage 1 — Detect**

Identify missing progress, failed transport, stalled worker, or unexpected state transitions.

**Stage 2 — Diagnose**

Determine which layer is failing using request state, timestamps, logs, health checks, and available metrics.

**Stage 3 — Notify**

Expose the current issue to the UI and diagnostic system.

**Stage 4 — Cancel safely**

Cancel the stalled operation using an actual cancellation mechanism.

Close abandoned response streams and release acquired resources.

**Stage 5 — Clean up**

Release locks, semaphores, connections, temporary objects, and other resources.

**Stage 6 — Verify**

Check whether the provider, worker, and application are responsive.

**Stage 7 — Retry carefully**

Use bounded retries with exponential backoff and jitter when appropriate.

Respect provider-supplied `Retry-After` headers.

**Stage 8 — Recover or escalate**

Resume with a new request, report the failure, or use an explicitly configured fallback provider.

Never retry forever.

Never switch to a different model silently.

Never create a fake response to make the operation appear successful.

Never allow a cancelled request to commit a stale response.

## 3.6 Idempotency and stale-response protection

Repeated requests can introduce subtle concurrency bugs.

Require:

- Unique request IDs.
- Unique task or turn IDs.
- Cancellation tokens.
- Generation attempt identifiers.
- State-version checks.
- Explicit request ownership.
- Stale-response rejection.

Before applying any asynchronous result, confirm that its originating task is still active and its expected application state has not changed.

This is particularly important after:

- Cancellation.
- Retries.
- Undo.
- Restart.
- Configuration changes.
- Provider switching.
- Game termination.

A late response from an obsolete request must never overwrite a newer result.

## 3.7 Provider health is not generation health

A connection test is only one layer of validation.

Agents must distinguish:

- Endpoint reachable.
- Authentication successful.
- Model available.
- Model loaded.
- Inference request accepted.
- Generation started.
- Generation progressing.
- Generation completed.
- Output parsed successfully.

Where appropriate, implement actual inference health checks rather than relying exclusively on HTTP reachability.

Do not repeatedly test a valid API key when the actual failure is a streaming parser, blocked event loop, dead worker, or stale request.

## 3.8 Streaming reliability

For streaming APIs, carefully handle:

- Partial HTTP chunks.
- Partial JSON fragments.
- UTF-8 characters split between chunks.
- SSE event boundaries.
- Keepalive events.
- Empty content events.
- Stream termination.
- Malformed events.
- Connection interruptions.
- Cancelled streams.
- Incomplete final responses.

Do not assume one network chunk equals one token or one JSON object.

Use correct incremental parsers.

Make streaming consumption bounded in memory.

## 3.9 No uncontrolled recovery loops

Implement safeguards against:

- Infinite retry loops.
- Infinite recursion.
- Reconnection storms.
- Excessive concurrency.
- Duplicate requests.
- Repeated model initialization.
- Resource leaks.
- Unbounded task queues.

Use bounded retry strategies, circuit breakers, backpressure, and concurrency limits where appropriate.

A failing provider must not bring down the entire application.

If one AI player fails, unrelated application components and other providers should remain responsive.

---

# 4. CONCURRENCY, PARALLELISM AND SYSTEM RESPONSIVENESS

The project must favor responsive, non-blocking execution.

Do not build unnecessarily sequential systems when independent operations can safely execute concurrently.

However, parallelism must be controlled and justified.

Require agents to consider:

- Async I/O.
- Parallel independent operations.
- Worker pools.
- Bounded queues.
- Backpressure.
- Cooperative cancellation.
- Structured concurrency.
- Task supervision.
- Deadlock avoidance.
- Lock contention.
- Race conditions.
- Resource cleanup.
- Thread safety.
- Process isolation when beneficial.

Never perform blocking network calls on a critical UI or event-loop thread.

Do not hold locks while waiting for remote AI responses.

Do not create unlimited threads, tasks, workers, or connections.

Use appropriate concurrency limits based on available CPU, memory, GPU resources, and provider restrictions.

AI-vs-AI operation must not freeze the chessboard, clocks, or interface while either model is thinking.

Parallel operations must not compromise correctness or ordering of authoritative game-state updates.

---

# 5. ADVANCED ALGORITHMS AND PERFORMANCE ENGINEERING

Use strong engineering and algorithmic principles.

Require agents to understand and consider:

- Time complexity.
- Space complexity.
- Data-structure selection.
- Algorithmic optimization.
- Competitive-programming techniques.
- Efficient parsing.
- Efficient searching.
- Caching.
- Memory locality.
- Batch processing.
- Vectorization where useful.
- Incremental computation.
- Efficient serialization.
- Database indexing.
- Asynchronous I/O.
- Resource pooling.

Prefer efficient algorithms with clear correctness guarantees.

For critical algorithms, document the expected time and space complexity.

Profile actual bottlenecks before optimizing.

Do not add complicated algorithms simply to appear advanced.

Do not sacrifice maintainability, determinism, or correctness for insignificant performance gains.

Benchmark meaningful changes where practical.

Optimize the expensive operations first.

---

# 6. RESOURCE MANAGEMENT AND MEMORY SAFETY

AI workloads can consume significant resources.

Future agents must actively consider:

- CPU utilization.
- RAM consumption.
- GPU memory.
- Model context length.
- Response buffers.
- Temporary files.
- Connection pools.
- Worker lifetimes.
- Cache size.
- Log growth.
- Queue size.

Require:

- Bounded memory buffers.
- Proper response-stream closure.
- Explicit resource cleanup.
- Controlled concurrency.
- Memory-aware processing.
- Avoidance of unnecessary object copies.
- Appropriate cache eviction.
- Recovery from worker failure.

Never assume unlimited system resources.

Do not let a stalled operation consume resources indefinitely.

---

# 7. MULTI-PROVIDER AND REMOTE INFRASTRUCTURE RELIABILITY

The project may use local models, API providers, remote inference services, and Google Colab-hosted models.

Do not assume every provider behaves identically.

Require provider-specific adapters and capability detection.

Handle:

- Authentication errors.
- Invalid model names.
- Invalid request formats.
- Provider rate limits.
- Quota exhaustion.
- HTTP 4xx and 5xx responses.
- Network interruptions.
- Proxy failures.
- Colab runtime expiration.
- Temporary tunnel URLs.
- Model unloading.
- Server restarts.
- Streaming differences.
- Reasoning-parameter differences.
- Context-window restrictions.

Do not assume that the availability of an endpoint means the model is ready.

Never expose API keys or sensitive credentials in logs.

Use safe configuration storage.

Fallback providers must only be used when explicitly configured by the user.

Do not silently change models, generation parameters, or reasoning settings in ways that could invalidate performance comparisons.

---

# 8. DEBUGGING AND ROOT-CAUSE ANALYSIS

Do not merely treat symptoms.

When a task hangs, fails, or behaves unexpectedly, investigate the actual execution path.

Check:

1. Application state.
2. Request lifecycle state.
3. Network connection state.
4. Provider response status.
5. Streaming parser.
6. Worker process.
7. Async task state.
8. Thread and lock status.
9. Resource consumption.
10. Recent configuration changes.
11. Error logs and stack traces.
12. Relevant timing measurements.

Use structured logs.

Where practical, record:

- Timestamp.
- Severity.
- Component.
- Request ID.
- Provider.
- Model.
- Task ID.
- Lifecycle stage.
- Elapsed time.
- Retry attempt.
- Error category.
- Recovery action.

Redact API keys, authentication tokens, and other secrets.

Do not log enormous prompts, full confidential responses, or arbitrary sensitive user data without a clear need.

Distinguish between:

- Confirmed root cause.
- Probable cause.
- Possible cause.
- Unknown cause.

Never invent a technical explanation when evidence is insufficient.

Document what was observed and what was actually verified.

---

# 9. FAULT INJECTION AND RELIABILITY TESTING

Agents must not only test whether everything works under ideal conditions.

They must test whether the application survives failures.

Where applicable, introduce controlled tests for:

- Delayed connection.
- No response headers.
- HTTP success with no model output.
- Extremely delayed first token.
- Streaming that stops midway.
- Heartbeats without generation progress.
- Malformed streaming events.
- Abrupt disconnection.
- Rate limits.
- Server errors.
- Worker crashes.
- Memory pressure.
- CPU saturation.
- Cancellation during generation.
- Late responses after cancellation.
- Repeated retries.
- Deadlock scenarios.
- Concurrent requests.
- Resource exhaustion.
- Provider restart.
- Colab runtime expiration.
- Browser/UI responsiveness during slow inference.

Test recovery, not just failure detection.

Verify that:

- The UI does not freeze.
- The backend stays responsive.
- Resources are released.
- Duplicate responses are rejected.
- State remains consistent.
- Retrying does not corrupt data.
- The user sees a meaningful status.
- The application can continue safely.

Use fake clocks, controlled network mocks, and deterministic failure injection where appropriate.

Never make the main test suite depend on waiting for real-world network timeouts unnecessarily.

---

# 10. CROSS-DISTRIBUTION LINUX COMPATIBILITY

The application should work across mainstream Linux distributions while being especially well suited to Kali Linux.

Do not hardcode Kali-specific paths or commands into core functionality.

Consider:

- Debian-based systems.
- Ubuntu.
- Kali Linux.
- Fedora.
- Arch Linux.
- openSUSE.
- Other common Linux distributions.

Detect the available package manager where installation automation is needed.

Do not assume that every distribution uses `apt`.

Do not assume systemd exists in every environment.

Consider:

- X11.
- Wayland.
- Desktop environment differences.
- File permission differences.
- User-local installation paths.
- Shell differences.
- Python and Node.js version differences where relevant.
- Missing system dependencies.

Prefer portable implementations.

Avoid unnecessary privileged operations.

Never modify system configuration just to make a project-level feature work when a local alternative is possible.

Clearly document distribution-specific limitations.

---

# 11. SECURITY AND SAFE ENGINEERING

Treat external model output as untrusted input.

Never execute arbitrary AI-generated commands or code without explicit authorization and appropriate isolation.

Never expose:

- API keys.
- Private tokens.
- Unrelated local files.
- Internal system credentials.
- Sensitive environment variables.

Validate all external data.

Use appropriate process boundaries and access controls.

Keep core application authority separate from external model responses.

Avoid unsafe deserialization, command injection, path traversal, and arbitrary file writes.

Do not disable security mechanisms to make integrations easier.

Never allow reliability improvements to weaken security.

---

# 12. RESEARCH AND TECHNICAL DECISION-MAKING

The agent is allowed to perform deep online research when appropriate.

Use current official documentation, source code, technical papers, benchmarks, maintained repositories, and reliable engineering references.

Prioritize official provider documentation for API behavior.

For third-party repositories, inspect:

- Maintenance status.
- License.
- Dependencies.
- Security.
- Architecture.
- Known issues.
- Actual implementation.

Do not blindly copy code from GitHub.

Do not fabricate benchmarks, API capabilities, or compatibility claims.

When choosing between multiple implementations, explain the technical trade-offs.

Prefer reliable, maintained, efficient solutions over fashionable but unstable dependencies.

---

# 13. FIVE-MINUTE PROGRESS REPORTING AND HANDOFF

The agent must maintain a `progress/` directory inside the project root.

Create it if necessary.

Maintain a central progress document, for example:

`progress/PROJECT_STATUS.md`

Update it at least every five minutes during active development, and whenever a major milestone, failure, architectural decision, or test result occurs.

Each update must record:

1. Date and time.
2. Current development phase.
3. Work completed.
4. Files created or modified.
5. Tests executed.
6. Tests passed.
7. Tests failed.
8. Problems discovered.
9. Solutions implemented.
10. Unresolved issues.
11. Current risks.
12. Exact next steps.

Maintain enough technical detail for another AI agent to continue the work without repeating previous research.

Do not write meaningless updates such as "still working."

If the current agent environment does not support background timers or autonomous scheduled updates, do not pretend otherwise. Create checkpoints throughout active work, especially before lengthy operations and before ending a session.

Never promise future background work that cannot actually be performed.

The progress report must reflect real work, not imagined completion.

---

# 14. CODE QUALITY AND DEVELOPMENT DISCIPLINE

Require:

- Modular architecture.
- Clear responsibilities.
- Meaningful naming.
- Strong error handling.
- Type safety where supported.
- Appropriate comments.
- Reusable components.
- Testable interfaces.
- Consistent formatting.
- Maintainable abstractions.
- Explicit dependency management.

Avoid:

- Giant monolithic files.
- Duplicate implementations.
- Unnecessary abstraction.
- Unbounded retries.
- Silent exception handling.
- Fake success states.
- Hardcoded secrets.
- Magic constants without explanation.
- Unnecessary dependencies.
- Premature optimization.

Do not hide errors simply to produce a clean terminal.

Errors must be handled and reported appropriately.

---

# 15. FINAL VERIFICATION AND SELF-REVIEW

Before declaring any task complete, the agent must perform a second independent review.

Check for:

- Logical errors.
- Syntax errors.
- Runtime failures.
- Broken imports.
- Dependency conflicts.
- Race conditions.
- Deadlocks.
- Unhandled exceptions.
- Resource leaks.
- Security weaknesses.
- Incorrect timeout behavior.
- Stale asynchronous responses.
- Broken cancellation.
- Memory growth.
- UI freezes.
- Distribution compatibility problems.
- Incorrect documentation.
- Unverified claims.

Run the available automated tests.

Run applicable integration tests.

Test failure and recovery paths.

Inspect the final changes.

If something could not be verified, state that explicitly.

Do not claim that the project is fully working simply because it builds.

---

# 16. RULE.md MAINTENANCE PRINCIPLES

The upgraded Rule.md must be:

- Clear.
- Strict where necessary.
- Technically accurate.
- Practical.
- Well organized.
- Reusable across coding agents.
- Suitable for long development sessions.
- Resistant to ambiguous interpretations.
- Focused on reliable execution.

Avoid unnecessary repetition.

Use clearly organized sections and explicit mandatory requirements.

Distinguish between:

- MUST: mandatory requirements.
- SHOULD: strong recommendations.
- MAY: optional techniques.

Do not contradict the existing project's purpose.

Do not turn Rule.md into a giant copy of the chess game feature specification.

Keep the rules reusable for future development tasks within the same project.

---

# 17. REQUIRED DELIVERABLE AND EXECUTION PROCEDURE

This task is complete only after the following work has been performed:

1. Read the original Rule.md completely.
2. Inspect the relevant project context.
3. Identify missing rules and contradictions.
4. Design an improved document structure.
5. Rewrite Rule.md in full.
6. Preserve all important existing requirements.
7. Strengthen stuck-operation detection and recovery requirements.
8. Strengthen concurrency, resource management, and testing requirements.
9. Check the document for ambiguities and contradictory instructions.
10. Verify that all filesystem restrictions are preserved.
11. Save the finished file to the original Rule.md location.
12. Inspect the saved document again.
13. Verify that no unrelated project files were accidentally modified.

Use a safe temporary file and atomic replacement when appropriate.

Retain a recoverable backup inside the permitted project directory if necessary.

Do not overwrite the original until the replacement document has been validated.

## FINAL MISSION

Produce a significantly stronger Rule.md that makes every future AI coding agent work like a disciplined senior engineering team.

The priority order is:

1. Correctness.
2. Reliability.
3. Security.
4. Fault tolerance and recovery.
5. Responsiveness.
6. Maintainability.
7. Performance.
8. Cross-distribution compatibility.

Speed is important, but never at the expense of correctness or system stability.

A system that responds quickly but hangs unpredictably is not optimized.

A system that detects failure but cannot recover is not reliable.

A system that retries forever is not fault tolerant.

A system that silently fabricates success is not trustworthy.

**Build engineering rules that demand observable progress, controlled execution, evidence-based debugging, reliable recovery, and verifiable results.**

Now audit and upgrade the actual Rule.md file in the specified project directory.












Again, 


# Rule.md — Operational Constitution for Agentic Execution

> **File Purpose:** This is the master operational document for any AI agent working on this project. It defines where to work, how to work, how to report progress, and—critically—**how to never get stuck**. This file is the single source of truth. If an agent is handing off to another agent, that agent MUST read this file completely before touching anything.

---

## 1. Working Directory — Hard Boundaries

**Your working directory:**
```
~/Shared/All-Projects/Github_Projects/Series-C/Chess_For_Agent/
```

### Rules:
- **ALL work** — source code, temp files, tests, logs, downloads, experiments — MUST live inside this directory.
- **Reading outside** is permitted ONLY for **analysis/inspection purposes** (e.g., reading a system library or reference repo you cloned into `Help_Source/`).
- **Writing outside is forbidden.** No exceptions. No `/tmp`, no `~/.cache`, no `/usr/local`. If a tool insists on writing outside, redirect it (`TMPDIR=./tmp`, `--cache-dir ./cache`, etc.).
- **Copying in is allowed** — you may copy any file/folder INTO this directory (without harming the original).
- **Downloads** — all files, tools, packages, repos downloaded for this project MUST land inside this directory (e.g., `./Help_Source/`, `./downloads/`, `./tools/`).

### Directory Layout (create if missing):
```
Chess_For_Agent/
├── Rule.md                    ← this file
├── Extra/                     ← Rule.md, ChessBoardImage.png, assets
├── Help_Source/               ← cloned reference repos
├── progress/                  ← 5-minute progress reports (REQUIRED)
├── src/                       ← project source code
├── tests/                     ← test files
├── tmp/                       ← temp files (set TMPDIR here)
├── cache/                     ← caches
├── logs/                      ← execution logs
└── backups/                   ← snapshots before risky operations
```

**First action of any agent:** `pwd` and verify you are inside the allowed directory. If not, `cd` into it before doing anything else.

---

## 2. Progress Reporting — Every 5 Minutes, Non-Negotiable

Create `progress/` if it doesn't exist. Write a **timestamped progress file every ≤5 minutes** of active work. This is so the project can be handed off to another agent at any moment with zero context loss.

### File naming:
```
progress/YYYY-MM-DD_HH-MM_progress.md
```
(Overwrite the current 5-minute slot if you write twice in the same window.)

### Mandatory content of every progress file:

```markdown
# Progress Report — [YYYY-MM-DD HH:MM:SS]

## Agent Identity
- Agent model: [model name]
- Session start: [timestamp]
- Heartbeat: [current timestamp]  ← MUST be updated every 5 min

## Current Task
[One-line description of what you are doing right now]

## Status
- [ ] In progress / ✅ Complete / ⚠️ Blocked / ❌ Failed

## What Was Done (this 5-min window)
- Bullet list of concrete actions taken
- Files created/modified (full paths)
- Commands run (exact commands)

## What Succeeded
- Specific outcomes with evidence (file paths, test output, exit codes)

## What Failed / Blocked
- Exact error messages (verbatim, not paraphrased)
- What you tried to fix it
- What you suspect the cause is

## Next Steps (for handoff)
1. Exact next action — be specific enough that another agent can execute without guessing
2. Following action
3. Known risks / things to watch out for

## Open Questions
- Anything you need clarified before proceeding

## Environment Snapshot
- Python version:
- Key packages + versions:
- Any services running (Ollama? LM Studio? Colab URL?):
- Ports in use:
- Disk space remaining:
```

### Why this matters:
A different agent may pick up this project at any time. **If your progress file is stale, missing, or vague, the handoff fails and the project stalls.** Treat progress files as a first-class deliverable, not an afterthought.

### Auto-reminder mechanism:
- Start a background timer the moment you begin work.
- Every 300 seconds, write a progress file **before** continuing your current task.
- If a task is running long (e.g., a download, a test suite, a model call), write the progress file **while it runs** — never block on the task to write progress.

---

## 3. Anti-Stuck Protocol — The Most Important Section

> **Context:** Agents on this project have historically gotten stuck for *unknown reasons* — API calls that hang silently, model responses that never arrive, WebSocket disconnects that aren't detected, parallel tasks that deadlock, infinite loops, memory pressure, context loss. **This section exists to make "stuck" impossible to hide and impossible to persist.**

### 3.1 The Golden Rules

1. **NO operation runs without a timeout.** Ever. Not a single one.
2. **NO operation runs silently.** Every long operation logs its start and end.
3. **NO task runs without a heartbeat.** If you're alive, you're updating the heartbeat file.
4. **NO failure is swallowed.** Every exception is logged with full context.
5. **NO state lives only in your head.** Everything is written to disk so a fresh agent can resume.

### 3.2 Mandatory Timeouts (hard limits)

| Operation Type | Max Timeout | On Timeout |
|---|---|---|
| HTTP request (general) | 30 s | Abort, log, retry (see 3.4) |
| AI model API call | 300 s (5 min) | Abort, log, notify, retry or forfeit |
| Local model call (Ollama/LM Studio) | 180 s | Abort, log, retry |
| Colab/ngrok request | 60 s | Abort, log, ping health endpoint |
| File read/write | 10 s | Abort, log |
| Subprocess | 300 s | `kill -9`, log |
| Database query | 15 s | Abort, log |
| WebSocket message wait | 30 s | Ping, reconnect if dead |
| Test suite run | 600 s | Kill, log partial results |
| Any `await` in async code | **MUST have `asyncio.wait_for()`** | Abort, log |

**Implementation pattern — use this everywhere:**
```python
async def safe_call(coro, timeout, label):
    try:
        return await asyncio.wait_for(coro, timeout=timeout)
    except asyncio.TimeoutError:
        log.error(f"TIMEOUT: {label} exceeded {timeout}s")
        heartbeat.update(f"timeout:{label}")
        raise
```

### 3.3 Heartbeat + Watchdog System

**Heartbeat file:** `progress/heartbeat.txt` — updated at least every 30 seconds with current timestamp + current activity.

```
[2026-01-01 12:34:56] activity=waiting_on_ai_move player=white model=llama3
```

**Watchdog (runs in background thread):**
- Every 60 seconds, check `heartbeat.txt` mtime.
- If > 180 seconds old → write `progress/STALL_ALERT.md` with full state dump.
- If > 300 seconds old → the watchdog itself writes a progress file from last-known state and **terminates the stalled operation** (kill subprocess, close socket, cancel async task).
- Watchdog **never** blocks the main work — it runs in its own thread/process.

**Watchdog rule:** The watchdog is the *only* component allowed to force-kill things. It must log every kill with the reason.

### 3.4 Retry with Exponential Backoff + Circuit Breaker

Every network/API/model call MUST use this pattern:

```python
# Retry policy
MAX_RETRIES = 3
BASE_DELAY = 2  # seconds
BACKOFF = [2, 5, 15]  # explicit delays — do NOT use unbounded exponential

# Circuit breaker
FAILURE_THRESHOLD = 5      # consecutive failures → open circuit
RECOVERY_TIMEOUT = 60      # seconds before trying again
```

**Behavior:**
- Attempt 1 → wait 2 s → Attempt 2 → wait 5 s → Attempt 3 → wait 15 s → Attempt 4 fails → **circuit opens**.
- While circuit is open: fail fast (do not call the dead endpoint). Log `CIRCUIT_OPEN: <endpoint>`.
- After 60 s: half-open — allow **one** probe call. Success → close circuit. Failure → re-open.
- **Every retry is logged** with attempt number, error, and delay.

### 3.5 AI Model Call — Special Handling (the #1 stuck vector)

Model calls are the most common place agents hang. Apply **all** of these:

1. **Wrap every model call in `asyncio.wait_for(..., timeout=MOVE_TIMEOUT)`** where `MOVE_TIMEOUT` is the configured move time (or 300 s hard cap if unlimited).
2. **Stream the response** if the backend supports it. If no token arrives for 30 s → treat as stalled, abort, retry.
3. **Record raw request + raw response** to `logs/model_calls/<timestamp>_<player>.json` — even on failure. This is your forensic trail.
4. **Validate the response is parseable** (UCI move) before accepting. If unparseable → send correction prompt, retry (max 3), then forfeit.
5. **Detect "silent hang":** if the HTTP connection is open but no bytes for > 30 s → abort. Do not wait for the socket's own timeout (it may be infinite).
6. **Health-check before calling:** for local servers (Ollama `GET /api/tags`, LM Studio `GET /v1/models`), for Colab (ping the ngrok URL). If health check fails → do not attempt the move; log and surface the error.
7. **Never retry a model call in the same event loop tick as a UI update** — keep the event loop free so the UI stays responsive and you can see it hang.

### 3.6 Parallel Execution — Safe Patterns

The project MUST run in parallel, but parallelism is where deadlocks hide. Rules:

- **Use `asyncio` for I/O concurrency.** Never `time.sleep()` or blocking calls inside an `async def`.
- **Use `concurrent.futures.ThreadPoolExecutor` only for truly blocking I/O** (e.g., blocking SDKs). Set `max_workers` explicitly (≤ 8).
- **Use `ProcessPoolExecutor` for CPU-bound work** (e.g., chess engine analysis). Set `max_workers = min(4, os.cpu_count())`.
- **Shared state:** protect with `asyncio.Lock` (async) or `threading.Lock` (sync). Never hold a lock across an `await` or a slow I/O call.
- **Deadlock prevention:** always acquire locks in the **same order** everywhere. Prefer `asyncio.wait_for(lock.acquire(), timeout=10)`.
- **Resource limits:** cap concurrent AI calls (e.g., `asyncio.Semaphore(2)` — one per side). Cap concurrent downloads. Cap concurrent subprocesses.
- **Never `await` a task that could await you.** No cycles.
- **Cancel on shutdown:** every background task has a cancel path; `try/finally` cleans up.

### 3.7 State Persistence — Resume Anything

Write these to disk continuously:

- `logs/game_state.json` — full board, move history, clocks, current player, after every move.
- `logs/session.json` — adapter configs, reasoning levels, time controls, rule-change history.
- `progress/heartbeat.txt` — see 3.3.
- `logs/model_calls/` — every model request/response.

**Resume contract:** A fresh agent given only this directory must be able to:
1. Read `progress/` newest file → know what was happening.
2. Read `logs/game_state.json` → restore exact game state.
3. Read `logs/session.json` → restore adapters + settings.
4. Continue from the exact next step.

If a fresh agent **cannot** resume from disk alone → your persistence is incomplete → fix it.

### 3.8 Self-Monitoring Checklist (run every 60 s)

The agent must periodically self-check and log:
- [ ] Heartbeat file updated < 60 s ago?
- [ ] Any operation running longer than its timeout?
- [ ] Any subprocess orphaned? (list and kill)
- [ ] Any socket with no activity > 30 s?
- [ ] Memory usage < 80%? (log `psutil` snapshot)
- [ ] Disk space > 1 GB free?
- [ ] Event loop responsive? (schedule a no-op task and measure latency; if > 1 s → event loop blocked → investigate)

**If any check fails → write `progress/ALERT_<timestamp>.md` with the failing check + full state, and take corrective action.**

### 3.9 When You Detect You Are Stuck

If you notice (via watchdog, self-check, or your own reasoning) that you are stuck:

1. **Stop. Do not retry blindly.**
2. Write `progress/STUCK_<timestamp>.md` containing:
   - What operation is stuck (exact command/function/line)
   - How long it has been stuck
   - What you already tried
   - Full error output (verbatim)
   - Current state dump (from 3.7 files)
   - Your best hypothesis for the cause
3. **Escalate:** write `progress/NEEDS_HUMAN.md` with a one-paragraph summary.
4. **Do not loop.** If 3 retries fail, stop and escalate. Infinite retry loops are themselves a stuck state.

### 3.10 The "Unknown Reason" Defense

Because stuck reasons are often *unknown*, the defense is **observation density**:
- Log **before** and **after** every external call.
- Log **every** retry.
- Log **every** state transition.
- Log **every** timeout.
- When something hangs, the logs must show the **exact last line** before the hang — that line is your clue.

**Rule:** If you can't tell from the logs *where* you were when you got stuck, your logging is insufficient. Add more logging before continuing.

---

## 4. Technical Excellence Requirements

The project must be **fast, parallel, and algorithmically sound** — not naive linear code.

### 4.1 Algorithm & Complexity
- Choose algorithms by complexity: justify why an O(n log n) choice beats O(n²) where it matters.
- Use appropriate data structures (hash maps for O(1) lookup, heaps for priority, bitboards for chess where beneficial).
- Chess move generation / validation: leverage `python-chess` (already optimized) — do not reimplement unless a measured bottleneck demands it.
- Avoid unnecessary copies of large structures (board state, move lists). Use immutable representations + structural sharing where practical.
- Profile before optimizing. Use `cProfile` / `py-spy` to find hot paths; optimize only what's measured.

### 4.2 Parallelism
- Run independent work concurrently (e.g., health-check both AI adapters in parallel, fetch move while rendering UI, pre-validate next-state while current move animates).
- Never block the event loop. Never freeze the system. Every parallel task has a timeout and a cancel path (see 3.6).
- Measure wall-clock time before/after parallelization to confirm improvement.

### 4.3 Space Complexity
- Stream large responses (don't load entire model streams into memory if avoidable).
- Bound in-memory caches (LRU with a max size).
- Clean up temp files (`tmp/`) after use.

### 4.4 Code Quality
- Type hints everywhere (`from __future__ import annotations`).
- Docstrings on every public function/class.
- No bare `except:` — catch specific exceptions, log, and handle.
- No silent failures.
- Follow PEP 8. Use `ruff` or `flake8` if available.

---

## 5. Online Research & Resources

- You **may** do deep online research about anything relevant (chess logic, LLM APIs, asyncio patterns, etc.).
- You **may** download files/tools/repos — **only into this directory**.
- Clone reference repos into `Help_Source/` (see the list in the development prompt: `cli-chess`, `Chess`, `Static_Chess`, `EL_chessGame`, `llm_chess`, `LLMChessArena`, `chess-llm-vs-llm`, `llm-chess-arena`, `Colab-Crush`).
- **Do not modify** `Help_Source/` repos in place — copy what you need into `src/` and adapt.
- When you use external code, **note the source** (repo + file + commit) in a comment and in your progress file.

---

## 6. Cross-Platform Compatibility

- Must work on **all Linux distros**, with **Kali Linux as the primary target**.
- Avoid distro-specific assumptions:
  - Don't hardcode `/usr/bin/python3` — use `sys.executable`.
  - Don't assume systemd is present (Kali in WSL/container may not have it).
  - Don't assume `apt` — check for `apt`/`dnf`/`pacman` and degrade gracefully.
  - Don't assume X11 — headless fallback should still start the server and print the URL.
- Use `pathlib.Path`, not string path joins.
- Use `os.environ` with sane defaults, not hardcoded paths.
- Test at least: `python3 --version`, `webbrowser.open` behavior, and file permission handling on a fresh shell.

---

## 7. Verification & QA — Before Declaring Anything Done

Before you hand off or say a task is complete:

1. **Double-check for bugs.** Re-read your own code. Look for:
   - Off-by-one errors
   - Timeout values that are missing or too long
   - `await` without `wait_for`
   - Bare `except`
   - Locks held across `await`
   - Resource leaks (open files, sockets, subprocesses)
   - Race conditions in shared state
   - Hardcoded paths
   - Silent failures
2. **Run the tests** (or write them if missing). A task with no test is not done.
3. **Simulate the failure paths** — kill the AI server mid-move, disconnect the WebSocket, feed an illegal move, feed garbage JSON. The app must not hang or crash; it must log and recover or forfeit.
4. **Verify resume:** kill the process, restart, confirm it can read `logs/game_state.json` + `progress/` and continue.
5. **Check the progress files** — is the latest one ≤5 min old and does it contain everything another agent needs?

**If any of these fails → do not declare done. Fix it, then re-verify.**

---

## 8. Emergency Recovery

### If the agent itself is about to lose context / get terminated:
1. Write a **final progress file** immediately — `progress/FINAL_HANDOFF_<timestamp>.md` — with the full handoff template (Section 2) plus:
   - Exact current state of every file
   - Exact next 3 actions
   - Every known bug and its status
   - Every environment dependency (running services, env vars, ports)
2. Do not start any new long-running task. Finish or abort cleanly.

### If a service (Ollama / LM Studio / Colab) is down:
1. Log `SERVICE_DOWN: <name>` with the health-check error.
2. Do not silently retry forever — apply circuit breaker (3.4).
3. Write `progress/SERVICE_DOWN_<name>_<timestamp>.md` with the exact health-check command and output.
4. Continue with any work that does **not** depend on that service (e.g., UI, tests, docs).

### If a model call hangs with no response:
1. Timeout fires (3.5) → abort → log raw request.
2. Apply retry policy (3.4).
3. If all retries fail → write `progress/MODEL_HANG_<player>_<timestamp>.md` with:
   - Endpoint URL, model name, reasoning effort, prompt sent
   - Time elapsed, bytes received (if streaming)
   - Whether the endpoint health-check still passes
4. Forfeit that player's move per game rules; do not freeze the game.

---

## 9. The One-Sentence Summary

> **Work only inside the project directory; write a detailed progress file every 5 minutes; put a timeout, a log, and a heartbeat on every single operation; persist all state to disk so any agent can resume; never retry infinitely; escalate when stuck; and double-check for bugs before declaring done.**

---

*This Rule.md is binding. Any agent that cannot follow it must stop and escalate via `progress/NEEDS_HUMAN.md` rather than proceeding.*















