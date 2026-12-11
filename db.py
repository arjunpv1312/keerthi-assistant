import os
import sqlite3
import threading
import time


class SQLiteStore:
    """Thread-safe parameterized SQLite persistence for chat messages and timers."""

    def __init__(self, db_path: str = "keerthi.db") -> None:
        self.db_path = db_path
        if db_path != ":memory:":
            parent = os.path.dirname(os.path.abspath(db_path))
            if parent:
                os.makedirs(parent, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(db_path, timeout=5.0, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self) -> None:
        with self._lock:
            if self.db_path != ":memory:":
                self._conn.execute("PRAGMA journal_mode=WAL")
                self._conn.execute("PRAGMA synchronous=NORMAL")
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_id TEXT NOT NULL,
                    role TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
                    content TEXT NOT NULL,
                    created_at REAL NOT NULL
                )
                """
            )
            self._conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_messages_session_id_id
                ON messages (session_id, id)
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS timers (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_id TEXT NOT NULL,
                    label TEXT NOT NULL,
                    due_at REAL NOT NULL,
                    status INTEGER NOT NULL DEFAULT 0 CHECK (status IN (0, 1)),
                    acknowledged INTEGER NOT NULL DEFAULT 0 CHECK (acknowledged IN (0, 1)),
                    created_at REAL NOT NULL
                )
                """
            )
            self._conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_timers_status_due
                ON timers (status, due_at)
                """
            )
            self._conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_timers_session_status
                ON timers (session_id, status, due_at)
                """
            )
            self._conn.commit()

    def append_turn(
        self,
        session_id: str,
        user_message: str,
        assistant_reply: str,
        created_at: float | None = None,
    ) -> None:
        """Persist a completed user + assistant turn inside a transaction."""
        ts = time.time() if created_at is None else created_at
        with self._lock:
            with self._conn:
                self._conn.execute(
                    "INSERT INTO messages (session_id, role, content, created_at) VALUES (?, ?, ?, ?)",
                    (session_id, "user", user_message, ts),
                )
                self._conn.execute(
                    "INSERT INTO messages (session_id, role, content, created_at) VALUES (?, ?, ?, ?)",
                    (session_id, "assistant", assistant_reply, ts),
                )

    def get_recent_messages(
        self, session_id: str, limit: int = 20
    ) -> list[dict[str, str]]:
        """Load the most recent messages for a session in chronological order."""
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT role, content
                FROM (
                    SELECT id, role, content
                    FROM messages
                    WHERE session_id = ?
                    ORDER BY id DESC
                    LIMIT ?
                )
                ORDER BY id ASC
                """,
                (session_id, limit),
            ).fetchall()
        messages = [{"role": row["role"], "content": row["content"]} for row in rows]
        if messages and messages[0]["role"] != "user":
            del messages[0]
        return messages

    def list_messages(self, session_id: str, limit: int = 50) -> list[dict]:
        """Return persisted messages with timestamps for UI history hydration."""
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT id, role, content, created_at
                FROM (
                    SELECT id, role, content, created_at
                    FROM messages
                    WHERE session_id = ?
                    ORDER BY id DESC
                    LIMIT ?
                )
                ORDER BY id ASC
                """,
                (session_id, limit),
            ).fetchall()
        return [
            {
                "id": row["id"],
                "role": row["role"],
                "content": row["content"],
                "created_at": row["created_at"],
            }
            for row in rows
        ]

    def create_timer(
        self,
        session_id: str,
        label: str,
        due_at: float,
        created_at: float | None = None,
        max_per_session: int = 20,
    ) -> dict | None:
        """Create a pending timer if below per-session quota; return None when full."""
        ts = time.time() if created_at is None else created_at
        with self._lock:
            with self._conn:
                pending_count = self._conn.execute(
                    "SELECT COUNT(*) AS cnt FROM timers WHERE session_id = ? AND status = 0",
                    (session_id,),
                ).fetchone()["cnt"]
                if pending_count >= max_per_session:
                    return None
                cur = self._conn.execute(
                    """
                    INSERT INTO timers (session_id, label, due_at, status, acknowledged, created_at)
                    VALUES (?, ?, ?, 0, 0, ?)
                    """,
                    (session_id, label, due_at, ts),
                )
                timer_id = cur.lastrowid
        return {
            "id": timer_id,
            "label": label,
            "due_at": due_at,
            "status": 0,
            "created_at": ts,
        }

    def list_timers(self, session_id: str, limit: int = 50) -> list[dict]:
        """List pending timers for a session ordered by due_at."""
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT id, label, due_at, status, created_at
                FROM timers
                WHERE session_id = ? AND status = 0
                ORDER BY due_at ASC, id ASC
                LIMIT ?
                """,
                (session_id, limit),
            ).fetchall()
        return [dict(row) for row in rows]

    def delete_timer(self, session_id: str, timer_id: int) -> bool:
        """Delete a timer scoped to session_id. Returns True if a row was deleted."""
        with self._lock:
            with self._conn:
                cur = self._conn.execute(
                    "DELETE FROM timers WHERE id = ? AND session_id = ?",
                    (timer_id, session_id),
                )
                return cur.rowcount > 0

    def fire_due_timers(self, now: float | None = None) -> int:
        """Mark all due pending timers as fired (status = 1). Returns count updated."""
        current = time.time() if now is None else now
        with self._lock:
            with self._conn:
                cur = self._conn.execute(
                    "UPDATE timers SET status = 1 WHERE status = 0 AND due_at <= ?",
                    (current,),
                )
                return cur.rowcount

    def poll_fired_timers(
        self, session_id: str, now: float | None = None
    ) -> list[dict]:
        """Fire due timers for session_id and return newly fired unacknowledged timers."""
        current = time.time() if now is None else now
        with self._lock:
            with self._conn:
                self._conn.execute(
                    """
                    UPDATE timers
                    SET status = 1
                    WHERE session_id = ? AND status = 0 AND due_at <= ?
                    """,
                    (session_id, current),
                )
                rows = self._conn.execute(
                    """
                    SELECT id, label, due_at, status, created_at
                    FROM timers
                    WHERE session_id = ? AND status = 1 AND acknowledged = 0
                    ORDER BY due_at ASC, id ASC
                    """,
                    (session_id,),
                ).fetchall()
                if rows:
                    ids = [row["id"] for row in rows]
                    placeholders = ",".join("?" for _ in ids)
                    self._conn.execute(
                        f"UPDATE timers SET acknowledged = 1 WHERE session_id = ? AND id IN ({placeholders})",
                        [session_id, *ids],
                    )
        return [dict(row) for row in rows]

    def clear_all(self) -> None:
        """Remove all messages and timers (intended for tests)."""
        with self._lock:
            with self._conn:
                self._conn.execute("DELETE FROM messages")
                self._conn.execute("DELETE FROM timers")

    def close(self) -> None:
        """Close the SQLite connection."""
        with self._lock:
            self._conn.close()


class TimerWatcher:
    """Periodic background checker that marks due timers as fired every interval."""

    def __init__(self, db_store: SQLiteStore, interval_seconds: float = 15.0) -> None:
        self.db_store = db_store
        self.interval_seconds = interval_seconds
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None

    def run_once(self, now: float | None = None) -> int:
        """Execute a single due-timer check."""
        return self.db_store.fire_due_timers(now=now)

    def _loop(self) -> None:
        while not self._stop_event.wait(self.interval_seconds):
            try:
                self.run_once()
            except Exception:
                pass

    def start(self) -> None:
        """Start the daemon timer checker thread if not already running."""
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self._loop,
            name="keerthi-timer-watcher",
            daemon=True,
        )
        self._thread.start()

    def stop(self) -> None:
        """Signal the timer checker thread to stop."""
        self._stop_event.set()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=1.0)
