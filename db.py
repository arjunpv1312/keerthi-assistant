import hmac
import os
import sqlite3
import threading
import time
from contextlib import closing
from datetime import datetime, timezone


CURRENT_SCHEMA_VERSION = 1


def init_db(path: str) -> None:
    """Create the simple chat-message table used by the Phase 2A helpers."""
    with closing(sqlite3.connect(path)) as conn:
        with conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_id TEXT NOT NULL,
                    role TEXT NOT NULL CHECK(role IN ('user', 'assistant')),
                    content TEXT NOT NULL,
                    created_at TEXT NOT NULL
                )
                """
            )


def add_message(path: str, session_id: str, role: str, content: str) -> None:
    """Append one chat message and store its UTC creation time."""
    created_at = datetime.now(timezone.utc).isoformat()
    with closing(sqlite3.connect(path)) as conn:
        with conn:
            conn.execute(
                "INSERT INTO messages (session_id, role, content, created_at) VALUES (?, ?, ?, ?)",
                (session_id, role, content, created_at),
            )


def get_messages(path: str, session_id: str, limit: int) -> list[dict[str, str]]:
    """Return the last limit messages for one session, oldest first."""
    with closing(sqlite3.connect(path)) as conn:
        rows = conn.execute(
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
    return [{"role": row[0], "content": row[1]} for row in rows]


class SQLiteStore:
    """Thread-safe parameterized SQLite persistence for chat messages and timers."""

    def __init__(self, db_path: str = "keerthi.db") -> None:
        self.db_path = db_path
        if db_path != ":memory:":
            parent = os.path.dirname(os.path.abspath(db_path))
            if parent:
                os.makedirs(parent, exist_ok=True)
        self._lock = threading.Lock()
        self._closed = False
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
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS email_drafts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_id TEXT NOT NULL,
                    recipient TEXT NOT NULL,
                    subject TEXT NOT NULL,
                    body TEXT NOT NULL,
                    token_hash TEXT NOT NULL,
                    status INTEGER NOT NULL DEFAULT 0 CHECK (status IN (0, 1, 2, 3)),
                    failed_attempts INTEGER NOT NULL DEFAULT 0,
                    expires_at REAL NOT NULL,
                    created_at REAL NOT NULL
                )
                """
            )
            self._conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_email_drafts_session_status
                ON email_drafts (session_id, status, expires_at)
                """
            )
            self._migrate_schema()
            self._conn.commit()

    def _migrate_schema(self) -> None:
        """Apply idempotent forward schema migrations tracked via PRAGMA user_version."""
        version = self._conn.execute("PRAGMA user_version").fetchone()[0]
        if version < 1:
            columns = {
                row["name"]
                for row in self._conn.execute("PRAGMA table_info(email_drafts)").fetchall()
            }
            if "failed_attempts" not in columns:
                self._conn.execute(
                    "ALTER TABLE email_drafts ADD COLUMN failed_attempts INTEGER NOT NULL DEFAULT 0"
                )
            self._conn.execute(f"PRAGMA user_version = {CURRENT_SCHEMA_VERSION}")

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

    def get_session_summaries(self, session_ids: list[str]) -> list[dict]:
        """Return message count, latest timestamp, and first-user preview for given session_ids."""
        if not session_ids:
            return []
        placeholders = ",".join("?" for _ in session_ids)
        with self._lock:
            rows = self._conn.execute(
                f"""
                SELECT
                    m.session_id,
                    COUNT(*) AS message_count,
                    MAX(m.created_at) AS updated_at,
                    COALESCE(
                        (
                            SELECT m2.content
                            FROM messages m2
                            WHERE m2.session_id = m.session_id AND m2.role = 'user'
                            ORDER BY m2.id ASC
                            LIMIT 1
                        ),
                        (
                            SELECT m3.content
                            FROM messages m3
                            WHERE m3.session_id = m.session_id
                            ORDER BY m3.id ASC
                            LIMIT 1
                        )
                    ) AS preview
                FROM messages m
                WHERE m.session_id IN ({placeholders})
                GROUP BY m.session_id
                ORDER BY updated_at DESC
                """,
                list(session_ids),
            ).fetchall()
        return [
            {
                "session_id": row["session_id"],
                "message_count": row["message_count"],
                "updated_at": row["updated_at"],
                "preview": (row["preview"] or "")[:80],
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

    def create_email_draft(
        self,
        session_id: str,
        recipient: str,
        subject: str,
        body: str,
        token_hash: str,
        expires_at: float,
        created_at: float | None = None,
        max_per_session: int = 10,
    ) -> dict | None:
        """Create a pending email draft scoped to session_id; return None if quota reached."""
        ts = time.time() if created_at is None else created_at
        with self._lock:
            with self._conn:
                pending_count = self._conn.execute(
                    """
                    SELECT COUNT(*) AS cnt
                    FROM email_drafts
                    WHERE session_id = ? AND status = 0 AND expires_at >= ?
                    """,
                    (session_id, ts),
                ).fetchone()["cnt"]
                if pending_count >= max_per_session:
                    return None
                cur = self._conn.execute(
                    """
                    INSERT INTO email_drafts (
                        session_id, recipient, subject, body, token_hash, status, expires_at, created_at
                    )
                    VALUES (?, ?, ?, ?, ?, 0, ?, ?)
                    """,
                    (session_id, recipient, subject, body, token_hash, expires_at, ts),
                )
                draft_id = cur.lastrowid
        return {
            "id": draft_id,
            "recipient": recipient,
            "subject": subject,
            "body": body,
            "status": 0,
            "expires_at": expires_at,
            "created_at": ts,
        }

    def list_email_drafts(
        self, session_id: str, now: float | None = None, limit: int = 20
    ) -> list[dict]:
        """List active unconfirmed email drafts for session_id (never exposes token_hash)."""
        current = time.time() if now is None else now
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT id, recipient, subject, body, status, expires_at, created_at
                FROM email_drafts
                WHERE session_id = ? AND status = 0 AND expires_at >= ?
                ORDER BY id DESC
                LIMIT ?
                """,
                (session_id, current, limit),
            ).fetchall()
        return [dict(row) for row in rows]

    def claim_email_draft(
        self,
        session_id: str,
        draft_id: int,
        token_hash: str,
        now: float | None = None,
        max_attempts: int = 5,
    ) -> tuple[dict | None, str | None]:
        """Verify token & ownership, enforce attempt lockout, and claim draft (status=3)."""
        current = time.time() if now is None else now
        with self._lock:
            with self._conn:
                row = self._conn.execute(
                    """
                    SELECT id, recipient, subject, body, token_hash, status, failed_attempts, expires_at, created_at
                    FROM email_drafts
                    WHERE id = ? AND session_id = ?
                    """,
                    (draft_id, session_id),
                ).fetchone()
                if row is None:
                    return None, "not_found"
                if row["status"] != 0:
                    return None, "already_processed"
                if row["expires_at"] < current:
                    return None, "expired"
                if not hmac.compare_digest(row["token_hash"], token_hash):
                    attempts = row["failed_attempts"] + 1
                    if attempts >= max_attempts:
                        self._conn.execute(
                            """
                            UPDATE email_drafts
                            SET failed_attempts = ?, status = 2
                            WHERE id = ? AND session_id = ? AND status = 0
                            """,
                            (attempts, draft_id, session_id),
                        )
                        return None, "draft_locked"
                    self._conn.execute(
                        """
                        UPDATE email_drafts
                        SET failed_attempts = ?
                        WHERE id = ? AND session_id = ? AND status = 0
                        """,
                        (attempts, draft_id, session_id),
                    )
                    return None, "invalid_token"
                self._conn.execute(
                    "UPDATE email_drafts SET status = 3 WHERE id = ? AND session_id = ? AND status = 0",
                    (draft_id, session_id),
                )
        return (
            {
                "id": row["id"],
                "recipient": row["recipient"],
                "subject": row["subject"],
                "body": row["body"],
                "expires_at": row["expires_at"],
                "created_at": row["created_at"],
            },
            None,
        )

    def finalize_email_draft(
        self, session_id: str, draft_id: int, status: int
    ) -> None:
        """Update email draft status after send attempt (1=sent, 0=reverted)."""
        with self._lock:
            with self._conn:
                self._conn.execute(
                    "UPDATE email_drafts SET status = ? WHERE id = ? AND session_id = ?",
                    (status, draft_id, session_id),
                )

    def cancel_email_draft(self, session_id: str, draft_id: int) -> bool:
        """Cancel a pending email draft scoped to session_id."""
        with self._lock:
            with self._conn:
                cur = self._conn.execute(
                    "UPDATE email_drafts SET status = 2 WHERE id = ? AND session_id = ? AND status = 0",
                    (draft_id, session_id),
                )
                return cur.rowcount > 0

    def delete_session_messages(self, session_id: str) -> int:
        """Delete all persisted messages scoped to session_id."""
        with self._lock:
            with self._conn:
                cur = self._conn.execute(
                    "DELETE FROM messages WHERE session_id = ?",
                    (session_id,),
                )
                return cur.rowcount

    def purge_stale_records(
        self,
        now: float | None = None,
        retention_seconds: float = 7 * 86400,
    ) -> dict[str, int]:
        """Remove expired email drafts and old acknowledged timers."""
        current = time.time() if now is None else now
        cutoff = current - retention_seconds
        with self._lock:
            with self._conn:
                drafts_cur = self._conn.execute(
                    """
                    DELETE FROM email_drafts
                    WHERE (status = 0 AND expires_at < ?)
                       OR (status IN (1, 2, 3) AND created_at < ?)
                    """,
                    (current, cutoff),
                )
                timers_cur = self._conn.execute(
                    """
                    DELETE FROM timers
                    WHERE status = 1 AND acknowledged = 1 AND due_at < ?
                    """,
                    (cutoff,),
                )
                return {
                    "drafts_deleted": drafts_cur.rowcount,
                    "timers_deleted": timers_cur.rowcount,
                }

    def clear_all(self) -> None:
        """Remove all messages, timers, and email drafts (intended for tests)."""
        with self._lock:
            with self._conn:
                self._conn.execute("DELETE FROM messages")
                self._conn.execute("DELETE FROM timers")
                self._conn.execute("DELETE FROM email_drafts")

    def ping(self) -> bool:
        """Return True if the SQLite connection responds to a lightweight read query."""
        with self._lock:
            if self._closed:
                return False
            try:
                self._conn.execute("SELECT 1").fetchone()
                return True
            except sqlite3.Error:
                return False

    def close(self) -> None:
        """Close the SQLite connection idempotently."""
        with self._lock:
            if not self._closed:
                self._conn.close()
                self._closed = True


class TimerWatcher:
    """Periodic background checker that marks due timers as fired every interval."""

    def __init__(
        self,
        db_store: SQLiteStore,
        interval_seconds: float = 15.0,
        retention_seconds: float = 7 * 86400,
    ) -> None:
        self.db_store = db_store
        self.interval_seconds = interval_seconds
        self.retention_seconds = retention_seconds
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None

    def run_once(self, now: float | None = None) -> int:
        """Execute a single due-timer check."""
        return self.db_store.fire_due_timers(now=now)

    def _loop(self) -> None:
        ticks = 0
        while not self._stop_event.wait(self.interval_seconds):
            try:
                self.run_once()
                ticks += 1
                if ticks >= 240:
                    ticks = 0
                    self.db_store.purge_stale_records(
                        retention_seconds=self.retention_seconds
                    )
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
