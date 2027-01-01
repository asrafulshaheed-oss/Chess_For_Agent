"""Atomic persistence for game state, session configuration, match memory and audit events.

Persistence failures never crash a live game, but they are never silently
swallowed either: every failure is logged, recorded in ``last_error`` and an
error counter so the controller/UI can surface degraded persistence.
"""
from __future__ import annotations

import datetime as _dt
import hashlib
import json
import logging
import os
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

from .config import LOGS_DIR, PROGRESS_DIR, redact_obj, redact_secrets

logger = logging.getLogger(__name__)

GENESIS_MOVE_CHAIN_HASH = "sha256:" + ("0" * 64)
_MOVE_AUDIT_REQUIRED_FIELDS = (
    "seq",
    "player",
    "raw_response",
    "parsed_move",
    "fen_before",
    "fen_after",
    "chain_hash",
    "timestamp",
)


def _triplet_sha256(fen_before: str, parsed_move: str, fen_after: str) -> str:
    raw = f"{fen_before}|{parsed_move}|{fen_after}".encode("utf-8")
    return "sha256:" + hashlib.sha256(raw).hexdigest()


def _move_chain_hash(prev_hash: str, fields: dict[str, Any]) -> str:
    canonical = json.dumps(fields, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    raw = f"{prev_hash}|{canonical}".encode("utf-8")
    return "sha256:" + hashlib.sha256(raw).hexdigest()


def atomic_write_text(path: Path, text: str) -> None:
    """Write text atomically (temp file in the same directory + os.replace)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def atomic_write_json(path: Path, data: Any) -> None:
    atomic_write_text(path, json.dumps(data, indent=2, ensure_ascii=False, default=str))


def _safe_id(value: str) -> str:
    cleaned = "".join(c if c.isalnum() or c in "-_." else "_" for c in str(value or ""))[:120]
    return cleaned or "unknown"


class StorageManager:
    """Persists authoritative state, match memory and an append-only audit trail.

    Secrets are redacted before anything touches disk.  All methods are
    thread-safe; write failures are logged and exposed through ``status()``.
    """

    def __init__(self, logs_dir: Path | str | None = None, *, progress_dir: Path | str | None = None) -> None:
        self.logs_dir = Path(logs_dir) if logs_dir else LOGS_DIR
        if progress_dir:
            self.progress_dir = Path(progress_dir)
        elif os.environ.get("CHESS_ARENA_PROGRESS_DIR"):
            self.progress_dir = Path(os.environ["CHESS_ARENA_PROGRESS_DIR"])
        elif logs_dir is not None:
            # Production logs dir is <project>/logs -> <project>/progress.
            # Tests using tmp_path/logs get tmp_path/progress, keeping fixtures isolated.
            self.progress_dir = self.logs_dir.parent / "progress"
        else:
            self.progress_dir = PROGRESS_DIR
        self.game_state_path = self.logs_dir / "game_state.json"
        self.session_path = self.logs_dir / "session.json"
        self.audit_path = self.logs_dir / "audit.jsonl"
        self.move_audit_path = self.logs_dir / "move_audit.jsonl"
        self.chess_history_path = self.logs_dir / "chess_history.jsonl"
        self.event_history_path = self.logs_dir / "event_history.jsonl"
        self.timeout_events_path = self.logs_dir / "timeout_events.jsonl"
        self.provider_calls_path = self.logs_dir / "provider_calls.jsonl"
        self.match_history_path = self.logs_dir / "match_history.json"
        self.comments_path = self.logs_dir / "comments.json"
        self.matches_dir = self.logs_dir / "matches"
        self.reviews_dir = self.logs_dir / "reviews"
        self.model_calls_dir = self.logs_dir / "model_calls"
        self.tamper_alert_path = self.progress_dir / "ALERT_TAMPER.md"
        self.move_audit_last_error: str | None = None
        self._lock = threading.RLock()
        self.last_error: str | None = None
        self.error_count = 0
        self.last_error_at: float | None = None
        try:
            self.logs_dir.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            self._record_error_unlocked("create_logs_dir", exc)

    # ------------------------------------------------------------- error state
    def _record_error_unlocked(self, operation: str, exc: BaseException) -> None:
        message = f"{operation}: {type(exc).__name__}: {exc}"
        self.last_error = redact_secrets(message)
        self.error_count += 1
        self.last_error_at = time.time()
        logger.warning("Chess Arena storage failure (%s)", self.last_error)

    def _record_error(self, operation: str, exc: BaseException) -> None:
        with self._lock:
            self._record_error_unlocked(operation, exc)

    def status(self) -> dict[str, Any]:
        with self._lock:
            return {
                "ok": self.error_count == 0,
                "error_count": self.error_count,
                "last_error": self.last_error,
                "last_error_at": self.last_error_at,
                "logs_dir": str(self.logs_dir),
            }

    def clear_errors(self) -> None:
        with self._lock:
            self.last_error = None
            self.error_count = 0
            self.last_error_at = None

    # --------------------------------------------------------------- core I/O
    def save_state(self, state: dict[str, Any]) -> bool:
        try:
            with self._lock:
                atomic_write_json(self.game_state_path, redact_obj(state))
            return True
        except (OSError, ValueError, TypeError) as exc:
            # Persistence failure must never crash a live game.
            self._record_error("save_state", exc)
            return False

    def save_session(self, session: dict[str, Any]) -> bool:
        try:
            with self._lock:
                atomic_write_json(self.session_path, redact_obj(session))
            return True
        except (OSError, ValueError, TypeError) as exc:
            self._record_error("save_session", exc)
            return False

    def append_audit(self, event: dict[str, Any]) -> bool:
        """Append one event to the immutable audit log (JSON Lines)."""
        try:
            line = json.dumps(redact_obj(event), ensure_ascii=False, default=str)
            with self._lock:
                self.logs_dir.mkdir(parents=True, exist_ok=True)
                with open(self.audit_path, "a", encoding="utf-8") as fh:
                    fh.write(line + "\n")
            return True
        except (OSError, ValueError, TypeError) as exc:
            self._record_error("append_audit", exc)
            return False

    def load_state(self) -> dict[str, Any] | None:
        try:
            data = json.loads(self.game_state_path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else None
        except FileNotFoundError:
            return None
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            self._record_error("load_state", exc)
            return None

    def load_session(self) -> dict[str, Any] | None:
        try:
            data = json.loads(self.session_path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else None
        except FileNotFoundError:
            return None
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            self._record_error("load_session", exc)
            return None

    def load_audit(self) -> list[dict[str, Any]]:
        events: list[dict[str, Any]] = []
        try:
            if not self.audit_path.is_file():
                return events
            for line in self.audit_path.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    parsed = json.loads(line)
                    if isinstance(parsed, dict):
                        events.append(parsed)
                except (ValueError, json.JSONDecodeError):
                    continue
        except OSError as exc:
            self._record_error("load_audit", exc)
        return events

    # ------------------------------------------- immutable hash-chained move audit
    def _read_move_audit_unlocked(self) -> tuple[list[dict[str, Any]], list[str]]:
        """Read ``move_audit.jsonl``, returning (entries, structural_errors)."""
        entries: list[dict[str, Any]] = []
        errors: list[str] = []
        if not self.move_audit_path.exists():
            return entries, errors
        try:
            raw_lines = self.move_audit_path.read_text(encoding="utf-8").splitlines()
        except OSError as exc:
            self._record_error("load_move_audit", exc)
            return entries, [f"unreadable move_audit.jsonl: {exc}"]
        for lineno, line in enumerate(raw_lines, start=1):
            if not line.strip():
                continue
            try:
                item = json.loads(line)
            except (ValueError, json.JSONDecodeError):
                errors.append(f"line {lineno}: invalid JSON")
                continue
            if not isinstance(item, dict):
                errors.append(f"line {lineno}: not a JSON object")
                continue
            entries.append(item)
        return entries, errors

    def load_move_audit(self) -> list[dict[str, Any]]:
        with self._lock:
            entries, _errors = self._read_move_audit_unlocked()
            return entries

    def verify_move_audit_chain(self) -> tuple[bool, str | None, list[dict[str, Any]]]:
        """Verify the full hash chain + each entry's move triplet hash.

        Returns ``(ok, error, entries)``.  Any gap, malformed line, broken
        previous-hash link or mismatched content hash is tamper evidence.
        """
        with self._lock:
            entries, errors = self._read_move_audit_unlocked()
            if errors:
                self.move_audit_last_error = "; ".join(errors[:5])
                return False, self.move_audit_last_error, entries
            prev = GENESIS_MOVE_CHAIN_HASH
            expected_seq = 1
            for idx, entry in enumerate(entries):
                lineno = idx + 1
                missing = [f for f in _MOVE_AUDIT_REQUIRED_FIELDS if f not in entry]
                if missing:
                    err = f"entry {lineno}: missing field(s) {', '.join(missing)}"
                    self.move_audit_last_error = err
                    return False, err, entries
                seq = entry.get("seq")
                if not isinstance(seq, int) or isinstance(seq, bool) or seq != expected_seq:
                    err = f"entry {lineno}: sequence gap (expected {expected_seq}, got {seq!r})"
                    self.move_audit_last_error = err
                    return False, err, entries
                chain_hash = entry.get("chain_hash")
                if not isinstance(chain_hash, str) or not chain_hash.startswith("sha256:"):
                    err = f"entry {lineno}: malformed chain_hash"
                    self.move_audit_last_error = err
                    return False, err, entries
                triplet = entry.get("triplet_sha256")
                expected_triplet = _triplet_sha256(
                    str(entry.get("fen_before") or ""),
                    str(entry.get("parsed_move") or ""),
                    str(entry.get("fen_after") or ""),
                )
                if triplet != expected_triplet:
                    err = f"entry {lineno}: fen/move triplet hash mismatch"
                    self.move_audit_last_error = err
                    return False, err, entries
                fields = {k: v for k, v in entry.items() if k != "chain_hash"}
                expected_chain = _move_chain_hash(prev, fields)
                if chain_hash != expected_chain:
                    err = f"entry {lineno}: chain hash mismatch (broken link)"
                    self.move_audit_last_error = err
                    return False, err, entries
                prev = chain_hash
                expected_seq += 1
            self.move_audit_last_error = None
            return True, None, entries

    def append_move_audit(self, entry: dict[str, Any]) -> dict[str, Any] | None:
        """Append one move entry to the immutable hash chain.

        Refuses to append (returns None) if the existing chain is already
        broken, so a tamper event cannot be silently extended.  Storage
        failures are recorded in ``last_error`` and never crash gameplay.
        """
        try:
            with self._lock:
                entries, errors = self._read_move_audit_unlocked()
                if errors:
                    self.move_audit_last_error = "; ".join(errors[:5])
                    self._record_error("append_move_audit", RuntimeError(self.move_audit_last_error))
                    return None
                ok, err, entries = self.verify_move_audit_chain()
                if not ok:
                    self._record_error("append_move_audit", RuntimeError(err or "broken chain"))
                    return None
                prev = entries[-1]["chain_hash"] if entries else GENESIS_MOVE_CHAIN_HASH
                seq = (int(entries[-1]["seq"]) + 1) if entries else 1
                timestamp = str(
                    entry.get("timestamp")
                    or _dt.datetime.now(_dt.timezone.utc).isoformat()
                )
                fields: dict[str, Any] = {
                    "seq": seq,
                    "match_id": str(entry.get("match_id") or ""),
                    "player": str(entry.get("player") or ""),
                    "raw_response": str(entry.get("raw_response") or ""),
                    "parsed_move": str(entry.get("parsed_move") or ""),
                    "fen_before": str(entry.get("fen_before") or ""),
                    "fen_after": str(entry.get("fen_after") or ""),
                    "triplet_sha256": _triplet_sha256(
                        str(entry.get("fen_before") or ""),
                        str(entry.get("parsed_move") or ""),
                        str(entry.get("fen_after") or ""),
                    ),
                    "timestamp": timestamp,
                }
                fields = redact_obj(fields)
                fields["chain_hash"] = _move_chain_hash(prev, fields)
                self.logs_dir.mkdir(parents=True, exist_ok=True)
                line = json.dumps(fields, ensure_ascii=False, default=str)
                with open(self.move_audit_path, "a", encoding="utf-8") as fh:
                    fh.write(line + "\n")
                    fh.flush()
                    os.fsync(fh.fileno())
                return fields
        except (OSError, ValueError, TypeError) as exc:
            self._record_error("append_move_audit", exc)
            return None

    # ------------------------------------ dual history hash chains (chess/events)
    def _read_jsonl_unlocked(self, path: Path) -> tuple[list[dict[str, Any]], list[str]]:
        entries: list[dict[str, Any]] = []
        errors: list[str] = []
        if not path.exists():
            return entries, errors
        try:
            raw_lines = path.read_text(encoding="utf-8").splitlines()
        except OSError as exc:
            self._record_error(f"load_{path.name}", exc)
            return entries, [f"unreadable {path.name}: {exc}"]
        for lineno, line in enumerate(raw_lines, start=1):
            if not line.strip():
                continue
            try:
                item = json.loads(line)
            except (ValueError, json.JSONDecodeError):
                errors.append(f"{path.name} line {lineno}: invalid JSON")
                continue
            if not isinstance(item, dict):
                errors.append(f"{path.name} line {lineno}: not a JSON object")
                continue
            entries.append(item)
        return entries, errors

    def _verify_simple_chain_locked(
        self, path: Path, required_fields: tuple[str, ...]
    ) -> tuple[bool, str | None, list[dict[str, Any]]]:
        entries, errors = self._read_jsonl_unlocked(path)
        if errors:
            return False, "; ".join(errors[:5]), entries
        prev = GENESIS_MOVE_CHAIN_HASH
        expected_seq = 1
        for idx, entry in enumerate(entries):
            lineno = idx + 1
            missing = [f for f in required_fields if f not in entry]
            if missing:
                return False, f"{path.name} entry {lineno}: missing field(s) {', '.join(missing)}", entries
            seq = entry.get("seq")
            if not isinstance(seq, int) or isinstance(seq, bool) or seq != expected_seq:
                return False, f"{path.name} entry {lineno}: sequence gap (expected {expected_seq}, got {seq!r})", entries
            chain_hash = entry.get("chain_hash")
            if not isinstance(chain_hash, str) or not chain_hash.startswith("sha256:"):
                return False, f"{path.name} entry {lineno}: malformed chain_hash", entries
            fields = {k: v for k, v in entry.items() if k != "chain_hash"}
            expected_chain = _move_chain_hash(prev, fields)
            if chain_hash != expected_chain:
                return False, f"{path.name} entry {lineno}: chain hash mismatch (broken link)", entries
            prev = chain_hash
            expected_seq += 1
        return True, None, entries

    def _append_simple_chain(
        self, path: Path, entry: dict[str, Any], required_fields: tuple[str, ...]
    ) -> dict[str, Any] | None:
        try:
            with self._lock:
                ok, err, entries = self._verify_simple_chain_locked(path, required_fields)
                if not ok:
                    self._record_error(f"append_{path.name}", RuntimeError(err or "broken chain"))
                    return None
                prev = entries[-1]["chain_hash"] if entries else GENESIS_MOVE_CHAIN_HASH
                seq = (int(entries[-1]["seq"]) + 1) if entries else 1
                fields = redact_obj({k: v for k, v in dict(entry).items() if k != "chain_hash"})
                fields["seq"] = seq
                fields.setdefault(
                    "timestamp",
                    _dt.datetime.now(_dt.timezone.utc).isoformat(),
                )
                fields["chain_hash"] = _move_chain_hash(prev, fields)
                self.logs_dir.mkdir(parents=True, exist_ok=True)
                with open(path, "a", encoding="utf-8") as fh:
                    fh.write(json.dumps(fields, ensure_ascii=False, default=str) + "\n")
                    fh.flush()
                    os.fsync(fh.fileno())
                return fields
        except (OSError, ValueError, TypeError) as exc:
            self._record_error(f"append_{path.name}", exc)
            return None

    def append_chess_history(self, entry: dict[str, Any]) -> dict[str, Any] | None:
        """Append one accepted legal chess move to chess_history.jsonl."""
        required = ("seq", "match_id", "side", "uci", "san", "fen_before", "fen_after", "chain_hash")
        return self._append_simple_chain(self.chess_history_path, entry, required)

    def verify_chess_history_chain(self) -> tuple[bool, str | None, list[dict[str, Any]]]:
        required = ("seq", "match_id", "side", "uci", "san", "fen_before", "fen_after", "chain_hash")
        with self._lock:
            return self._verify_simple_chain_locked(self.chess_history_path, required)

    def append_event_history(self, entry: dict[str, Any]) -> dict[str, Any] | None:
        """Append one non-chess application event to event_history.jsonl."""
        required = ("seq", "match_id", "event_type", "chain_hash")
        saved = self._append_simple_chain(self.event_history_path, entry, required)
        if saved is not None and saved.get("event_type") in (
            "MOVE_TIMEOUT",
            "TURN_SKIPPED",
            "TOTAL_TIME_EXPIRED",
        ):
            self.append_timeout_event(saved)
        return saved

    def verify_event_history_chain(self) -> tuple[bool, str | None, list[dict[str, Any]]]:
        required = ("seq", "match_id", "event_type", "chain_hash")
        with self._lock:
            return self._verify_simple_chain_locked(self.event_history_path, required)

    def append_timeout_event(self, entry: dict[str, Any]) -> bool:
        """Append one timeout/skip/notice record to timeout_events.jsonl."""
        try:
            with self._lock:
                self.logs_dir.mkdir(parents=True, exist_ok=True)
                rec = redact_obj(dict(entry))
                rec.setdefault("timestamp", _dt.datetime.now(_dt.timezone.utc).isoformat())
                with open(self.timeout_events_path, "a", encoding="utf-8") as fh:
                    fh.write(json.dumps(rec, ensure_ascii=False, default=str) + "\n")
                    fh.flush()
                    os.fsync(fh.fileno())
            return True
        except (OSError, ValueError, TypeError) as exc:
            self._record_error("append_timeout_event", exc)
            return False

    def write_tamper_alert(self, reason: str, details: dict[str, Any] | None = None) -> str:
        """Write ``progress/ALERT_TAMPER.md`` and return its path string."""
        now_iso = _dt.datetime.now(_dt.timezone.utc).isoformat()
        lines = [
            "# CRITICAL: TAMPER_DETECTED",
            "",
            f"- Detected at: {now_iso}",
            f"- Reason: {redact_secrets(reason)}",
            f"- Move audit file: `{self.move_audit_path}`",
            "",
            "The move audit hash chain failed verification. The game was halted and",
            "the saved match was NOT resumed. Investigate the authoritative state and",
            "the audit log before trusting or restarting this match.",
        ]
        if details:
            lines += ["", "## Details", "", "```json", json.dumps(redact_obj(details), indent=2, default=str)[:12000], "```"]
        text = "\n".join(lines) + "\n"
        try:
            self.progress_dir.mkdir(parents=True, exist_ok=True)
            atomic_write_text(self.tamper_alert_path, text)
            return str(self.tamper_alert_path)
        except OSError as exc:
            self._record_error("write_tamper_alert", exc)
            return str(self.tamper_alert_path)

    # ------------------------------------------------------------ match memory
    def load_match_history(self) -> list[dict[str, Any]]:
        try:
            data = json.loads(self.match_history_path.read_text(encoding="utf-8"))
            if isinstance(data, list):
                return [r for r in data if isinstance(r, dict)]
            if isinstance(data, dict) and isinstance(data.get("matches"), list):
                return [r for r in data["matches"] if isinstance(r, dict)]
            return []
        except FileNotFoundError:
            return []
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            self._record_error("load_match_history", exc)
            return []

    def save_match_history(self, history: list[dict[str, Any]]) -> bool:
        try:
            with self._lock:
                atomic_write_json(self.match_history_path, redact_obj(history))
            return True
        except (OSError, ValueError, TypeError) as exc:
            self._record_error("save_match_history", exc)
            return False

    def save_match_record(self, record: dict[str, Any]) -> bool:
        """Write one complete match record to ``matches/<id>.json``."""
        try:
            match_id = str(record.get("id") or record.get("match_id") or "")
            if not match_id:
                return False
            with self._lock:
                path = self.matches_dir / f"{_safe_id(match_id)}.json"
                atomic_write_json(path, redact_obj(record))
            return True
        except (OSError, ValueError, TypeError) as exc:
            self._record_error("save_match_record", exc)
            return False

    def load_match_record(self, match_id: str) -> dict[str, Any] | None:
        try:
            path = self.matches_dir / f"{_safe_id(match_id)}.json"
            if path.is_file():
                data = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    return data
        except FileNotFoundError:
            pass
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            self._record_error("load_match_record", exc)
        for rec in self.load_match_history():
            if rec.get("id") == match_id or rec.get("match_id") == match_id:
                return rec
        return None

    def update_match_record(self, match_id: str, updates: dict[str, Any]) -> bool:
        """Merge fields into a persisted match record (list, file and reviews)."""
        try:
            with self._lock:
                history = self.load_match_history()
                for rec in reversed(history):
                    if rec.get("id") == match_id or rec.get("match_id") == match_id:
                        rec.update(redact_obj(updates))
                        atomic_write_json(self.match_history_path, redact_obj(history))
                        atomic_write_json(
                            self.matches_dir / f"{_safe_id(str(rec.get('id') or match_id))}.json",
                            redact_obj(rec),
                        )
                        return True
                path = self.matches_dir / f"{_safe_id(match_id)}.json"
                if path.is_file():
                    rec = json.loads(path.read_text(encoding="utf-8"))
                    if isinstance(rec, dict):
                        rec.update(redact_obj(updates))
                        atomic_write_json(path, redact_obj(rec))
                        return True
            return False
        except (OSError, ValueError, TypeError, json.JSONDecodeError) as exc:
            self._record_error("update_match_record", exc)
            return False

    def delete_match_record(self, match_id: str) -> bool:
        """Delete one match from history, per-match storage, reviews and comments."""
        removed = False
        try:
            with self._lock:
                history = self.load_match_history()
                kept = [r for r in history if r.get("id") != match_id and r.get("match_id") != match_id]
                removed = len(kept) != len(history)
                if removed:
                    atomic_write_json(self.match_history_path, redact_obj(kept))
                safe = _safe_id(match_id)
                for path in (
                    self.matches_dir / f"{safe}.json",
                    self.reviews_dir / f"{safe}.json",
                ):
                    try:
                        path.unlink()
                        removed = True
                    except FileNotFoundError:
                        pass
                comments = self._load_comments_unlocked()
                if match_id in comments:
                    comments.pop(match_id, None)
                    atomic_write_json(self.comments_path, redact_obj(comments))
                    removed = True
            return removed
        except (OSError, ValueError, TypeError) as exc:
            self._record_error("delete_match_record", exc)
            return False

    def clear_match_history(self) -> bool:
        try:
            with self._lock:
                atomic_write_json(self.match_history_path, [])
                for directory in (self.matches_dir, self.reviews_dir):
                    if directory.is_dir():
                        for path in directory.glob("*.json"):
                            try:
                                path.unlink()
                            except OSError:
                                pass
                if self.comments_path.exists():
                    atomic_write_json(self.comments_path, {})
            return True
        except (OSError, ValueError, TypeError) as exc:
            self._record_error("clear_match_history", exc)
            return False

    # ---------------------------------------------------------------- reviews
    def save_match_reviews(self, match_id: str, reviews: list[dict[str, Any]]) -> bool:
        try:
            with self._lock:
                path = self.reviews_dir / f"{_safe_id(match_id)}.json"
                atomic_write_json(path, redact_obj({"match_id": match_id, "reviews": reviews}))
            return True
        except (OSError, ValueError, TypeError) as exc:
            self._record_error("save_match_reviews", exc)
            return False

    def load_match_reviews(self, match_id: str) -> list[dict[str, Any]]:
        try:
            path = self.reviews_dir / f"{_safe_id(match_id)}.json"
            if path.is_file():
                data = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(data, dict) and isinstance(data.get("reviews"), list):
                    return data["reviews"]
                if isinstance(data, list):
                    return data
        except FileNotFoundError:
            return []
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            self._record_error("load_match_reviews", exc)
        rec = self.load_match_record(match_id)
        return list(rec.get("reviews") or []) if rec else []

    # --------------------------------------------------------------- comments
    def _load_comments_unlocked(self) -> dict[str, list[dict[str, Any]]]:
        try:
            data = json.loads(self.comments_path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return {str(k): list(v) for k, v in data.items() if isinstance(v, list)}
            return {}
        except FileNotFoundError:
            return {}
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            self._record_error("load_comments", exc)
            return {}

    def save_comments(self, match_id: str, comments: list[dict[str, Any]]) -> bool:
        try:
            with self._lock:
                data = self._load_comments_unlocked()
                data[str(match_id)] = list(comments)
                atomic_write_json(self.comments_path, redact_obj(data))
            return True
        except (OSError, ValueError, TypeError) as exc:
            self._record_error("save_comments", exc)
            return False

    def load_comments(self, match_id: str | None = None) -> Any:
        with self._lock:
            data = self._load_comments_unlocked()
        if match_id is None:
            return data
        return data.get(str(match_id), [])

    # --------------------------------------------------------- provider calls
    def append_provider_call(self, record: dict[str, Any]) -> bool:
        """Append one provider attempt record to ``logs/provider_calls.jsonl``.

        Secrets are redacted; write failures are logged and never crash play.
        """
        try:
            rec = redact_obj(dict(record))
            rec.setdefault("timestamp", _dt.datetime.now(_dt.timezone.utc).isoformat())
            line = json.dumps(rec, ensure_ascii=False, default=str)
            with self._lock:
                self.logs_dir.mkdir(parents=True, exist_ok=True)
                with open(self.provider_calls_path, "a", encoding="utf-8") as fh:
                    fh.write(line + "\n")
                    fh.flush()
            return True
        except (OSError, ValueError, TypeError) as exc:
            self._record_error("append_provider_call", exc)
            return False

    def read_provider_calls(self, limit: int = 500) -> list[dict[str, Any]]:
        """Read the most recent provider call records (oldest -> newest)."""
        rows: list[dict[str, Any]] = []
        try:
            if not self.provider_calls_path.is_file():
                return rows
            with self._lock:
                lines = self.provider_calls_path.read_text(encoding="utf-8", errors="replace").splitlines()
            for line in lines[-max(1, int(limit)):]:
                line = line.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                except (ValueError, json.JSONDecodeError):
                    continue
                if isinstance(obj, dict):
                    rows.append(obj)
        except OSError as exc:
            self._record_error("read_provider_calls", exc)
        return rows

    # ------------------------------------------------------------ model calls
    def log_model_call(self, request_id: str, side: str, record: dict[str, Any]) -> bool:
        """Persist a forensic record of one model call (secrets redacted)."""
        try:
            with self._lock:
                self.model_calls_dir.mkdir(parents=True, exist_ok=True)
                safe_id = _safe_id(request_id)
                path = self.model_calls_dir / f"{int(time.time())}_{_safe_id(side)}_{safe_id}.json"
                atomic_write_json(path, redact_obj(record))
            return True
        except (OSError, ValueError, TypeError) as exc:
            self._record_error("log_model_call", exc)
            return False


def safe_log_snippet(text: str, limit: int = 400) -> str:
    return redact_secrets((text or "")[:limit])
