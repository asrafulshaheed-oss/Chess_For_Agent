"""Atomic persistence for game state, session configuration and audit events."""
from __future__ import annotations

import json
import os
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

from .config import LOGS_DIR, redact_obj, redact_secrets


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


class StorageManager:
    """Persists authoritative state and an append-only audit trail.

    Secrets are redacted before anything touches disk.
    """

    def __init__(self, logs_dir: Path | str | None = None) -> None:
        self.logs_dir = Path(logs_dir) if logs_dir else LOGS_DIR
        self.logs_dir.mkdir(parents=True, exist_ok=True)
        self.game_state_path = self.logs_dir / "game_state.json"
        self.session_path = self.logs_dir / "session.json"
        self.audit_path = self.logs_dir / "audit.jsonl"
        self.match_history_path = self.logs_dir / "match_history.json"
        self._lock = threading.Lock()

    def save_state(self, state: dict[str, Any]) -> None:
        try:
            with self._lock:
                atomic_write_json(self.game_state_path, redact_obj(state))
        except OSError:
            # Persistence failure must never crash a live game.
            pass

    def save_session(self, session: dict[str, Any]) -> None:
        try:
            with self._lock:
                atomic_write_json(self.session_path, redact_obj(session))
        except OSError:
            pass

    def append_audit(self, event: dict[str, Any]) -> None:
        """Append one event to the immutable audit log (JSON Lines)."""
        try:
            line = json.dumps(redact_obj(event), ensure_ascii=False, default=str)
            with self._lock:
                self.logs_dir.mkdir(parents=True, exist_ok=True)
                with open(self.audit_path, "a", encoding="utf-8") as fh:
                    fh.write(line + "\n")
        except OSError:
            pass

    def load_state(self) -> dict[str, Any] | None:
        try:
            return json.loads(self.game_state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError, json.JSONDecodeError):
            return None

    def load_session(self) -> dict[str, Any] | None:
        try:
            return json.loads(self.session_path.read_text(encoding="utf-8"))
        except (OSError, ValueError, json.JSONDecodeError):
            return None

    def load_audit(self) -> list[dict[str, Any]]:
        events: list[dict[str, Any]] = []
        try:
            for line in self.audit_path.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    events.append(json.loads(line))
                except (ValueError, json.JSONDecodeError):
                    continue
        except OSError:
            pass
        return events

    def load_match_history(self) -> list[dict[str, Any]]:
        try:
            data = json.loads(self.match_history_path.read_text(encoding="utf-8"))
            return data if isinstance(data, list) else []
        except (OSError, ValueError, json.JSONDecodeError):
            return []

    def save_match_history(self, history: list[dict[str, Any]]) -> None:
        try:
            with self._lock:
                atomic_write_json(self.match_history_path, redact_obj(history))
        except OSError:
            pass

    def log_model_call(self, request_id: str, side: str, record: dict[str, Any]) -> None:
        """Persist a forensic record of one model call (secrets redacted)."""
        try:
            directory = self.logs_dir / "model_calls"
            directory.mkdir(parents=True, exist_ok=True)
            safe_id = "".join(c if c.isalnum() or c in "-_" else "_" for c in request_id)[:64]
            path = directory / f"{int(time.time())}_{side}_{safe_id}.json"
            atomic_write_json(path, redact_obj(record))
        except OSError:
            pass


def safe_log_snippet(text: str, limit: int = 400) -> str:
    return redact_secrets((text or "")[:limit])
