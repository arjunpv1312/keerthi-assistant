from collections import OrderedDict, deque
import math
import threading


class SlidingWindowRateLimiter:
    """Thread-safe, bounded per-key sliding-window rate limiter."""

    def __init__(
        self,
        max_requests: int = 30,
        window_seconds: int = 60,
        max_keys: int = 2000,
    ) -> None:
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self.max_keys = max_keys
        self.buckets: OrderedDict[str, deque[float]] = OrderedDict()
        self.lock = threading.Lock()

    def check(
        self,
        client_key: str,
        now: float,
        max_requests: int | None = None,
        window_seconds: int | None = None,
    ) -> tuple[bool, int]:
        """Record a request if under limit. Returns (allowed, retry_after_seconds)."""
        limit = self.max_requests if max_requests is None else max_requests
        window = self.window_seconds if window_seconds is None else window_seconds
        cutoff = now - window

        with self.lock:
            timestamps = self.buckets.get(client_key)
            if timestamps is None:
                while len(self.buckets) >= self.max_keys:
                    self.buckets.popitem(last=False)
                timestamps = deque()
                self.buckets[client_key] = timestamps
            else:
                self.buckets.move_to_end(client_key)

            while timestamps and timestamps[0] <= cutoff:
                timestamps.popleft()

            if len(timestamps) >= limit:
                retry_after = max(1, math.ceil(window - (now - timestamps[0])))
                return False, retry_after

            timestamps.append(now)
            return True, 0

    def clear(self) -> None:
        """Clear all tracked rate-limit buckets."""
        with self.lock:
            self.buckets.clear()


class SessionStore:
    """Thread-safe, LRU- and TTL-bounded in-memory conversation store."""

    def __init__(
        self,
        max_history: int = 20,
        max_sessions: int = 500,
        ttl_seconds: int = 3600,
        db_store=None,
    ) -> None:
        self.max_history = max_history
        self.max_sessions = max_sessions
        self.ttl_seconds = ttl_seconds
        self.db_store = db_store
        self.histories: OrderedDict[str, list[dict[str, str]]] = OrderedDict()
        self.last_access: dict[str, float] = {}
        self.lock = threading.Lock()

    def _evict_expired(self, now: float, ttl_seconds: int) -> None:
        """Remove expired sessions and stale timestamp entries. Caller holds lock."""
        for sid in list(self.last_access):
            if sid not in self.histories:
                del self.last_access[sid]

        expired = [
            sid
            for sid in self.histories
            if now - self.last_access.get(sid, now) > ttl_seconds
        ]
        for sid in expired:
            del self.histories[sid]
            self.last_access.pop(sid, None)

    def _evict_if_full(self, max_sessions: int) -> None:
        """Evict least-recently-used sessions until below capacity. Caller holds lock."""
        while len(self.histories) >= max_sessions:
            evicted_id, _ = self.histories.popitem(last=False)
            self.last_access.pop(evicted_id, None)

    @staticmethod
    def _trim_history(messages: list[dict[str, str]], max_history: int) -> None:
        """Cap history length and ensure the oldest message is a user turn."""
        del messages[:-max_history]
        if messages and messages[0]["role"] != "user":
            del messages[0]

    def get_snapshot(
        self,
        session_id: str,
        message: str,
        now: float,
        max_history: int | None = None,
        max_sessions: int | None = None,
        ttl_seconds: int | None = None,
    ) -> list[dict[str, str]]:
        """Touch or create a session and return a trimmed message list for the LLM call."""
        history_cap = self.max_history if max_history is None else max_history
        session_cap = self.max_sessions if max_sessions is None else max_sessions
        ttl = self.ttl_seconds if ttl_seconds is None else ttl_seconds

        with self.lock:
            self._evict_expired(now, ttl)
            if session_id in self.histories:
                self.histories.move_to_end(session_id)
            else:
                self._evict_if_full(session_cap)
                if self.db_store is not None:
                    self.histories[session_id] = self.db_store.get_recent_messages(
                        session_id, limit=history_cap
                    )
                else:
                    self.histories[session_id] = []
            self.last_access[session_id] = now

            snapshot = list(self.histories[session_id]) + [
                {"role": "user", "content": message}
            ]
            self._trim_history(snapshot, history_cap)
            return snapshot

    def commit_turn(
        self,
        session_id: str,
        message: str,
        reply: str,
        now: float,
        max_history: int | None = None,
        max_sessions: int | None = None,
    ) -> None:
        """Append a completed user/assistant turn to session history."""
        history_cap = self.max_history if max_history is None else max_history
        session_cap = self.max_sessions if max_sessions is None else max_sessions

        with self.lock:
            if session_id not in self.histories:
                self._evict_if_full(session_cap)
                if self.db_store is not None:
                    self.histories[session_id] = self.db_store.get_recent_messages(
                        session_id, limit=history_cap
                    )
                else:
                    self.histories[session_id] = []
            history = self.histories[session_id]
            history.append({"role": "user", "content": message})
            history.append({"role": "assistant", "content": reply})
            self._trim_history(history, history_cap)
            self.histories.move_to_end(session_id)
            self.last_access[session_id] = now

            if self.db_store is not None:
                self.db_store.append_turn(session_id, message, reply)

    def delete_session(self, session_id: str) -> int:
        """Remove a session from in-memory cache and SQLite persistence."""
        with self.lock:
            self.histories.pop(session_id, None)
            self.last_access.pop(session_id, None)
            if self.db_store is not None:
                return self.db_store.delete_session_messages(session_id)
            return 0

    def clear(self) -> None:
        """Clear all stored sessions and access timestamps."""
        with self.lock:
            self.histories.clear()
            self.last_access.clear()
