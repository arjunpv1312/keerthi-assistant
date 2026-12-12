# Phase 2 design

## Messages (`messages` table)

Implemented in [db.py](../db.py) with index `idx_messages_session_id_id (session_id, id)`:

| Column | Type | Purpose |
| --- | --- | --- |
| id | Integer primary key | Unique message |
| session_id | Text (not null) | Conversation session |
| role | Text (`user` or `assistant`) | Message author role |
| content | Text (not null) | Message text |
| created_at | Real (Unix timestamp) | Creation time |

## Timers (`timers` table)

Implemented in [db.py](../db.py) with indexes `idx_timers_status_due (status, due_at)` and `idx_timers_session_status (session_id, status, due_at)`:

| Column | Type | Purpose |
| --- | --- | --- |
| id | Integer primary key | Unique timer |
| session_id | Text (not null) | Owning conversation session |
| label | Text (not null) | Timer description |
| due_at | Real (Unix timestamp) | Absolute time when the timer is due |
| status | Integer (`0` or `1`) | `0` for pending, `1` for fired |
| acknowledged | Integer (`0` or `1`) | `0` until delivered to client, `1` once polled |
| created_at | Real (Unix timestamp) | Creation time |

`TimerWatcher` runs every 15 seconds and marks rows where `due_at <= now` and `status = 0` as fired (`status = 1`).

## Planned (Not Yet Implemented)

- The email tool will prepare a draft action with an explicit server-side confirmation token and require user confirmation before sending.
