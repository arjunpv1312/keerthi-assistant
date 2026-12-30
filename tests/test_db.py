import sqlite3

from db import add_message, get_messages, init_db


def test_init_db_creates_messages_table(tmp_path):
    db_path = tmp_path / "chat.db"

    init_db(db_path)

    with sqlite3.connect(db_path) as conn:
        columns = {
            row[1]: row
            for row in conn.execute("PRAGMA table_info(messages)").fetchall()
        }

    assert set(columns) == {"id", "session_id", "role", "content", "created_at"}


def test_add_then_get_returns_messages_in_order(tmp_path):
    db_path = tmp_path / "chat.db"
    init_db(db_path)

    add_message(db_path, "session-a", "user", "Hello")
    add_message(db_path, "session-a", "assistant", "Hi!")

    assert get_messages(db_path, "session-a", 20) == [
        {"role": "user", "content": "Hello"},
        {"role": "assistant", "content": "Hi!"},
    ]


def test_limit_returns_only_last_n_messages(tmp_path):
    db_path = tmp_path / "chat.db"
    init_db(db_path)

    for number in range(1, 5):
        add_message(db_path, "session-a", "user", f"Message {number}")

    assert get_messages(db_path, "session-a", 2) == [
        {"role": "user", "content": "Message 3"},
        {"role": "user", "content": "Message 4"},
    ]


def test_sessions_do_not_mix(tmp_path):
    db_path = tmp_path / "chat.db"
    init_db(db_path)

    add_message(db_path, "session-a", "user", "A")
    add_message(db_path, "session-b", "user", "B")

    assert get_messages(db_path, "session-a", 20) == [
        {"role": "user", "content": "A"}
    ]
