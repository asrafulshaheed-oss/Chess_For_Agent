"""Hierarchical, indexed, context-budgeted match memory.

The application remembers completed matches as structured records and supplies
grounded, compact summaries to future prompts.  It never trains or fine-tunes
model weights and never invents historical weaknesses: every statement is
derived from stored match data.

Hierarchy:
1. Complete records (persisted in ``match_history.json`` / ``matches/``).
2. Compact per-match summaries and an in-memory index.
3. Cumulative player-performance summaries.
4. Recorded mistake records (engine rejections, timeouts, provider errors).
5. Recent match detail (newest few).
6. Targeted retrieval of relevant older matches within a character budget.
"""
from __future__ import annotations

from dataclasses import dataclass
import time
from typing import Any, Iterable

MEMORY_HEADER = (
    "PREVIOUS MATCH MEMORY (prompt-supplied history from stored matches in this arena — "
    "you have seen these before; study your recorded mistakes and improve. This is NOT "
    "model fine-tuning or permanent weight training):"
)

DEFAULT_CONTEXT_CHARS = 7000
MAX_CONTEXT_CHARS = 60000
MIN_CONTEXT_CHARS = 500


def estimate_tokens(text: str) -> int:
    """Cheap deterministic token estimate used only for context budgeting."""
    return max(1, (len(text or "") + 3) // 4)


def player_identity(side_info: dict[str, Any] | None) -> dict[str, str]:
    """Normalize model/provider/seat identity for one side of a record."""
    info = side_info or {}
    kind = str(info.get("kind") or "ai")
    name = str(info.get("name") or info.get("display_name") or info.get("model") or "")
    provider = str(info.get("provider") or "")
    model = str(info.get("model") or ("" if kind == "human" else name))
    if kind == "human":
        return {
            "kind": "human",
            "name": name or "Human",
            "provider": "human",
            "model": "Human",
            "identity_key": "human",
            "identity_label": name or "Human",
        }
    label = name or model or provider or "AI"
    return {
        "kind": "ai",
        "name": label,
        "provider": provider,
        "model": model,
        "identity_key": f"{provider}:{model or label}".lower(),
        "identity_label": f"{label} ({provider} · {model})" if provider and model else label,
    }


def current_identity(side: str, cfg: Any) -> dict[str, str]:
    """Build identity info from a PlayerConfig-like object."""
    if getattr(cfg, "kind", "ai") == "human":
        return player_identity({"kind": "human", "name": getattr(cfg, "display_name", None) or "Human"})
    return player_identity(
        {
            "kind": "ai",
            "name": getattr(cfg, "display_name", None) or getattr(cfg, "model", None) or getattr(cfg, "provider", None),
            "provider": getattr(cfg, "provider", ""),
            "model": getattr(cfg, "model", ""),
        }
    )


def record_mistakes(record: dict[str, Any]) -> list[dict[str, Any]]:
    """Extract only objectively recorded mistakes/events from a match record.

    No chess-engine tactical claims are invented here.  These mistakes come
    from the trusted controller's own rejection/timeout/provider counters.
    """
    out: list[dict[str, Any]] = []
    stats = record.get("stats") or {}
    for side in ("white", "black"):
        st = stats.get(side) or {}
        if st.get("illegal_attempts"):
            out.append(
                {
                    "player": side,
                    "kind": "illegal_move_attempt",
                    "note": f"{int(st['illegal_attempts'])} illegal move attempt(s) rejected by the engine",
                }
            )
        if st.get("parsing_failures"):
            out.append(
                {
                    "player": side,
                    "kind": "unparsable_response",
                    "note": f"{int(st['parsing_failures'])} unparsable model response(s)",
                }
            )
        if st.get("timeouts"):
            out.append(
                {
                    "player": side,
                    "kind": "timeout",
                    "note": f"{int(st['timeouts'])} clock timeout(s)",
                }
            )
        if st.get("provider_errors"):
            out.append(
                {
                    "player": side,
                    "kind": "provider_error",
                    "note": f"{int(st['provider_errors'])} provider error(s)",
                }
            )
    for ev in record.get("timeout_events") or []:
        if isinstance(ev, dict):
            data = ev.get("data") if isinstance(ev.get("data"), dict) else ev
            side = str(data.get("side") or ev.get("side") or "")
            note = data.get("message") or ev.get("message") or ""
            channel = str(data.get("channel") or "")
        else:
            side, note, channel = "", str(ev), ""
        if not note:
            note = f"{channel or 'clock'} timeout recorded" if (channel or side) else ""
        if not note:
            continue
        if channel == "total" or not side:
            if not any(m["kind"] == "timeout_total" for m in out):
                out.append({"player": "both", "kind": "timeout_total", "note": note})
        elif not any(m["kind"] == "timeout" and m.get("player") == side for m in out):
            out.append({"player": side, "kind": "timeout", "note": note})
    for ev in record.get("provider_events") or []:
        if not isinstance(ev, dict):
            continue
        err = ev.get("error") if isinstance(ev.get("error"), dict) else {}
        side = str(ev.get("side") or "")
        if not side:
            continue
        note = str(err.get("message") or err.get("category") or ev.get("type") or "provider error")
        if not any(m["kind"] == "provider_error" and m.get("player") == side for m in out):
            out.append({"player": side, "kind": "provider_error", "note": f"provider error recorded: {note}"})
    return out


def record_turning_points(record: dict[str, Any]) -> list[dict[str, Any]]:
    """Derive factual turning points (checks, queen captures, decisive events)."""
    points: list[dict[str, Any]] = []
    for idx, move in enumerate(record.get("moves_detail") or []):
        if not isinstance(move, dict):
            continue
        san = str(move.get("san") or "")
        captured = str(move.get("captured") or "")
        if move.get("is_checkmate"):
            points.append({"ply": idx + 1, "san": san, "side": move.get("color"), "note": "checkmate"})
        elif captured.lower() == "q":
            points.append({"ply": idx + 1, "san": san, "side": move.get("color"), "note": "queen captured"})
        elif move.get("is_check") and len(points) < 8:
            points.append({"ply": idx + 1, "san": san, "side": move.get("color"), "note": "check"})
    res = record.get("result") or {}
    reason = str(res.get("reason") or "")
    if reason in ("timeout_move", "timeout_total_capture", "resign") or (reason and not reason.startswith("check")):
        points.append({"ply": len(record.get("moves") or []), "side": None, "note": reason})
    return points[:16]


def compact_match_line(record: dict[str, Any], side: str | None = None, max_chars: int = 260) -> str:
    """One-line compact summary used for older matches and indexes."""
    white = record.get("white") or {}
    black = record.get("black") or {}
    res = record.get("result") or {}
    date = str(record.get("finished_at_iso") or record.get("timestamp") or "")[:10]
    moves = record.get("moves") or []
    base = (
        f"[{date}] {white.get('name', '?')} (W) vs {black.get('name', '?')} (B) — "
        f"{res.get('text') or res.get('reason') or 'result unknown'} ({len(moves)} plies)"
    )
    if side:
        winner = res.get("winner")
        outcome = "draw" if not winner else ("you WON" if winner == side else "you LOST")
        base += f" | Outcome for you: {outcome}"
    return base if len(base) <= max_chars else base[: max_chars - 1].rstrip() + "…"


@dataclass
class MemoryIndex:
    """In-memory index over complete records (never mutates records)."""

    records: list[dict[str, Any]]

    def __len__(self) -> int:
        return len(self.records)

    def all(self) -> list[dict[str, Any]]:
        return list(self.records)

    def by_id(self, match_id: str) -> dict[str, Any] | None:
        for rec in reversed(self.records):
            if rec.get("id") == match_id or rec.get("match_id") == match_id:
                return rec
        return None

    def search(
        self,
        query: str = "",
        *,
        side: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        q = (query or "").strip().lower()
        rows: list[dict[str, Any]] = []
        for rec in reversed(self.records):
            if side in ("white", "black"):
                info = rec.get(side) or {}
                if info.get("kind") == "human" and not q:
                    pass
            if q:
                hay_parts = [
                    str(rec.get("id") or ""),
                    str(rec.get("match_id") or ""),
                    str(rec.get("pgn") or ""),
                    " ".join(str(x) for x in (rec.get("moves") or [])),
                    str((rec.get("white") or {}).get("name") or ""),
                    str((rec.get("black") or {}).get("name") or ""),
                    str((rec.get("result") or {}).get("text") or ""),
                    " ".join(str(r.get("text") or "") for r in (rec.get("reviews") or []) if isinstance(r, dict)),
                    " ".join(str(c.get("text") or "") for c in (rec.get("comments") or []) if isinstance(c, dict)),
                    " ".join(str(m.get("note") or "") for m in (rec.get("key_mistakes") or []) if isinstance(m, dict)),
                ]
                hay = "\n".join(hay_parts).lower()
                if q not in hay:
                    continue
            rows.append(rec)
        return rows[offset : offset + limit]

    def summary_index(self) -> list[dict[str, Any]]:
        return [
            {
                "id": rec.get("id"),
                "match_id": rec.get("match_id"),
                "finished_at_iso": rec.get("finished_at_iso"),
                "white": (rec.get("white") or {}).get("name"),
                "black": (rec.get("black") or {}).get("name"),
                "result": (rec.get("result") or {}).get("text"),
                "winner": (rec.get("result") or {}).get("winner"),
                "reason": (rec.get("result") or {}).get("reason"),
                "moves_count": len(rec.get("moves") or []),
                "duration_s": rec.get("duration_s"),
                "review_count": len(rec.get("reviews") or []),
                "mistake_count": len(rec.get("key_mistakes") or []),
            }
            for rec in self.records
        ]


def _relevant_records(
    records: list[dict[str, Any]],
    side: str,
    *,
    scope: str,
    my_identity: dict[str, str] | None,
    opponent_identity: dict[str, str] | None,
    opening_moves: list[str] | None,
) -> list[dict[str, Any]]:
    """Filter (isolated mode) and rank records for one player."""
    if scope == "isolated" and my_identity and my_identity.get("kind") == "ai":
        key = my_identity.get("identity_key")
        filtered: list[dict[str, Any]] = []
        for rec in records:
            w = player_identity(rec.get("white"))
            b = player_identity(rec.get("black"))
            if w.get("identity_key") == key or b.get("identity_key") == key:
                filtered.append(rec)
        records = filtered
    return records


def _record_score(
    rec: dict[str, Any],
    side: str,
    *,
    my_identity: dict[str, str] | None,
    opponent_identity: dict[str, str] | None,
    opening_moves: list[str] | None,
) -> tuple[int, int]:
    """Return (score, original_index) for relevance ranking (higher better)."""
    score = 0
    other = "black" if side == "white" else "white"
    opp = player_identity(rec.get(other))
    my = player_identity(rec.get(side))
    if opponent_identity and opp.get("identity_key") == opponent_identity.get("identity_key"):
        score += 6
    if my_identity and my.get("identity_key") == my_identity.get("identity_key"):
        score += 2
    moves = [str(x) for x in (rec.get("moves") or [])]
    if opening_moves:
        prefix = [str(x) for x in opening_moves[:4]]
        if moves[: len(prefix)] == prefix:
            score += 5
        elif moves and prefix and moves[0] == prefix[0]:
            score += 2
    if rec.get("key_mistakes"):
        score += 1
    # Prefer more recent on ties via index added by caller.
    return score, 0


def _format_detailed_line(
    rec: dict[str, Any],
    idx: int,
    side_name: str,
    other_name: str,
    *,
    include_moves: bool = True,
) -> list[str]:
    my_side = rec.get(side_name) or {}
    opp_side = rec.get(other_name) or {}
    res = rec.get("result") or {}
    winner = res.get("winner")
    outcome = "draw" if not winner else ("you WON" if winner == side_name else "you LOST")
    stats = rec.get("stats") or {}
    own = stats.get(side_name) or {}
    opp = stats.get(other_name) or {}
    own_mistakes: list[str] = []
    if own.get("illegal_attempts"):
        own_mistakes.append(f"{own['illegal_attempts']} illegal move attempt(s)")
    if own.get("parsing_failures"):
        own_mistakes.append(f"{own['parsing_failures']} unparsable response(s)")
    if own.get("timeouts"):
        own_mistakes.append(f"{own['timeouts']} timeout(s)")
    if own.get("provider_errors"):
        own_mistakes.append(f"{own['provider_errors']} provider error(s)")
    if not own_mistakes:
        own_mistakes.append("none recorded")
    opp_mistakes: list[str] = []
    if opp.get("illegal_attempts"):
        opp_mistakes.append(f"{opp['illegal_attempts']} illegal move attempt(s)")
    if opp.get("timeouts"):
        opp_mistakes.append(f"{opp['timeouts']} timeout(s)")
    date = str(rec.get("finished_at_iso") or "")[:10]
    mode = "Human vs AI" if rec.get("mode") == "human_vs_ai" else "AI vs AI"
    moves = rec.get("moves") or []
    moves_text = " ".join(str(x) for x in moves)
    if not include_moves:
        moves_text = "(moves omitted for context budget; stored in match record)"
    elif len(moves_text) > 420:
        moves_text = moves_text[:419] + "…"
    line = (
        f"#{idx} [{date}] {mode} | You ({side_name.title()}): {my_side.get('name', '?')} vs "
        f"Opponent: {opp_side.get('name', '?')} | Result: {res.get('text', '?')} | Outcome for you: {outcome} | "
        f"Moves ({len(moves)} plies): {moves_text or '(none)'} | Your mistakes: {', '.join(own_mistakes)}"
    )
    if opp_mistakes:
        line += f" | Opponent mistakes: {', '.join(opp_mistakes)}"
    lines = [line]
    reviews = rec.get("reviews") or []
    if reviews:
        rev_text = " | ".join(
            f"{'White' if r.get('side') == 'white' else 'Black'}: {r.get('text', '')}"
            for r in reviews
            if isinstance(r, dict)
        )
        if rev_text:
            lines.append(f"    Final reviews: {rev_text}")
    comments = rec.get("comments") or []
    if comments:
        talk = " | ".join(
            f"{'White' if c.get('side') == 'white' else 'Black' if c.get('side') == 'black' else 'Human'}: {c.get('text', '')}"
            for c in comments[-4:]
            if isinstance(c, dict) and c.get("text")
        )
        if talk:
            lines.append(f"    Recorded comments: {talk}")
    mistakes = rec.get("key_mistakes") or []
    if mistakes:
        lines.append(
            "    Recorded mistakes: "
            + "; ".join(
                f"{'White' if m.get('player') == 'white' else 'Black' if m.get('player') == 'black' else m.get('player', '?')}: {m.get('note', '')}"
                for m in mistakes[:6]
                if isinstance(m, dict)
            )
        )
    return lines


def _cumulative_summary(
    records: list[dict[str, Any]],
    side: str,
    *,
    my_identity: dict[str, str] | None,
    opponent_identity: dict[str, str] | None,
) -> list[str]:
    if not records:
        return []
    other = "black" if side == "white" else "white"
    games = wins = losses = draws = 0
    total_moves = 0
    total_duration = 0.0
    illegal = parsing = timeouts = provider_errors = 0
    as_white = as_black = 0
    opponents: dict[str, int] = {}
    for rec in records:
        res = rec.get("result") or {}
        winner = res.get("winner")
        games += 1
        if not winner:
            draws += 1
        elif winner == side:
            wins += 1
        else:
            losses += 1
        total_moves += len(rec.get("moves") or [])
        try:
            total_duration += float(rec.get("duration_s") or 0.0)
        except (TypeError, ValueError):
            pass
        if rec.get("mode") == "ai_vs_ai":
            if side == "white":
                as_white += 1
            else:
                as_black += 1
        st = (rec.get("stats") or {}).get(side) or {}
        illegal += int(st.get("illegal_attempts") or 0)
        parsing += int(st.get("parsing_failures") or 0)
        timeouts += int(st.get("timeouts") or 0)
        provider_errors += int(st.get("provider_errors") or 0)
        opp = player_identity(rec.get(other))
        label = opp.get("name") or "Unknown"
        opponents[label] = opponents.get(label, 0) + 1
    who = my_identity.get("identity_label") if my_identity else side
    lines = [
        f"CUMULATIVE RECORDED HISTORY for {who}: {games} match(es), {wins} win(s), {losses} loss(es), {draws} draw(s); "
        f"{total_moves} total plies; average duration {round(total_duration / games, 1) if games else 0}s."
    ]
    if illegal or parsing or timeouts or provider_errors:
        lines.append(
            f"RECURRING RECORDED MISTAKES: illegal move attempts={illegal}, unparsable responses={parsing}, "
            f"clock timeouts={timeouts}, provider errors={provider_errors}. "
            "These counts come from trusted controller events, not tactical guesses."
        )
    top_opp = sorted(opponents.items(), key=lambda kv: (-kv[1], kv[0]))[:4]
    if top_opp:
        lines.append(
            "RECURRING OPPONENTS: " + ", ".join(f"{name} ({count} game(s))" for name, count in top_opp) + "."
        )
    if opponent_identity and opponent_identity.get("kind") == "ai":
        vs_opp = [
            r
            for r in records
            if player_identity(r.get(other)).get("identity_key") == opponent_identity.get("identity_key")
        ]
        if vs_opp:
            ow = sum(1 for r in vs_opp if (r.get("result") or {}).get("winner") == side)
            ol = sum(1 for r in vs_opp if (r.get("result") or {}).get("winner") == other)
            od = len(vs_opp) - ow - ol
            lines.append(
                f"VS CURRENT OPPONENT ({opponent_identity.get('identity_label')}): {len(vs_opp)} match(es), "
                f"{ow} win(s), {ol} loss(es), {od} draw(s)."
            )
    return lines


def build_memory_context(
    history: list[dict[str, Any]],
    side: str,
    *,
    my_identity: dict[str, str] | None = None,
    opponent_identity: dict[str, str] | None = None,
    scope: str = "shared",
    budget_chars: int = DEFAULT_CONTEXT_CHARS,
    opening_moves: list[str] | None = None,
    max_records_detail: int = 5,
) -> list[str]:
    """Build bounded prompt lines for one AI player.

    The output always stays near ``budget_chars`` (estimated as characters, with
    a final hard truncation guard) and never includes every raw game once the
    history grows large.
    """
    budget = max(MIN_CONTEXT_CHARS, min(MAX_CONTEXT_CHARS, int(budget_chars or DEFAULT_CONTEXT_CHARS)))
    side_name = "white" if side == "white" else "black"
    other_name = "black" if side_name == "white" else "white"
    all_records = [r for r in history if isinstance(r, dict)]
    records = _relevant_records(
        all_records,
        side_name,
        scope=scope,
        my_identity=my_identity,
        opponent_identity=opponent_identity,
        opening_moves=opening_moves,
    )
    if not records:
        return []
    lines: list[str] = [MEMORY_HEADER]

    def used() -> int:
        return sum(len(x) + 1 for x in lines)

    # Small histories: preserve the rich human-readable summary (up to budget).
    if len(records) <= 12:
        cumulative = _cumulative_summary(
            records, side_name, my_identity=my_identity, opponent_identity=opponent_identity
        )
        for line in cumulative:
            if used() + len(line) + 1 <= budget:
                lines.append(line)
        for idx, rec in enumerate(records[-12:], start=1):
            detail = _format_detailed_line(rec, idx, side_name, other_name, include_moves=True)
            block = "\n".join(detail)
            if used() + len(block) + 1 > budget:
                break
            lines.extend(detail)
        return lines

    # Large histories: cumulative summary + recent detail + targeted retrieval.
    cumulative = _cumulative_summary(
        records, side_name, my_identity=my_identity, opponent_identity=opponent_identity
    )
    for line in cumulative:
        if used() + len(line) + 1 <= budget:
            lines.append(line)
    lines.append(
        f"MEMORY INDEX: {len(records)} relevant stored matches (oldest retained in persistent index; "
        "recent matches shown in detail, older matches retrieved as compact summaries)."
    )

    recent = records[-max_records_detail:]
    recent_ids = {id(r) for r in recent}
    for offset, rec in enumerate(recent, start=1):
        idx = len(records) - len(recent) + offset
        detail = _format_detailed_line(rec, idx, side_name, other_name, include_moves=True)
        block = "\n".join(detail)
        if used() + len(block) + 1 > budget:
            # Fall back to compact line if a detailed entry does not fit.
            compact = compact_match_line(rec, side_name)
            if used() + len(compact) + 1 <= budget:
                lines.append(compact)
            continue
        lines.extend(detail)

    older = [r for r in records[:-len(recent)]] if len(records) > len(recent) else []
    if older:
        scored: list[tuple[int, int, dict[str, Any]]] = []
        for idx, rec in enumerate(older):
            score, _ = _record_score(
                rec,
                side_name,
                my_identity=my_identity,
                opponent_identity=opponent_identity,
                opening_moves=opening_moves,
            )
            scored.append((score, idx, rec))
        scored.sort(key=lambda t: (-t[0], -t[1]))
        lines.append("TARGETED OLDER MATCHES (relevance-ranked, compact):")
        included = 0
        for score, idx, rec in scored:
            if id(rec) in recent_ids:
                continue
            tag = "relevant" if score > 0 else "older"
            compact = f"- ({tag}) " + compact_match_line(rec, side_name)
            if used() + len(compact) + 1 > budget:
                continue
            lines.append(compact)
            included += 1
        if included == 0:
            lines.pop()
    # Hard guard: never exceed the configured budget due to headers/edge cases.
    while len(lines) > 1 and used() > budget:
        lines.pop()
    if len(lines) == 1 and len(lines[0]) > budget:
        lines[0] = lines[0][: max(0, budget - 1)] + "…"
    return lines


def format_previous_matches_legacy(history: list[dict[str, Any]], side: str) -> list[str]:
    """Backward-compatible wrapper used by older call sites/tests."""
    return build_memory_context(history, "white" if side == "white" else "black")


def export_memory(records: Iterable[dict[str, Any]]) -> dict[str, Any]:
    items = [r for r in records if isinstance(r, dict)]
    return {
        "format": "chess-arena-memory-v2",
        "exported_at": time.time(),
        "count": len(items),
        "matches": items,
    }
