# Phase 2 design

## Messages

| Column | Type | Purpose |
| --- | --- | --- |
| id | Integer primary key | Unique message |
| session_id | Text | Conversation session |
| role | Text | `user` or `assistant` |
| content | Text | Message text |
| created_at | Timestamp | Creation time |

## Timers

| Column | Type | Purpose |
| --- | --- | --- |
| id | Integer primary key | Unique timer |
| label | Text | Timer description |
| due_at | Timestamp | Absolute time when the timer is due |
| status | Integer | `0` for pending, `1` for fired |

A timer checker runs every 15 seconds and selects rows where `due_at <= now` and `status = 0`.

The email tool will prepare an action and ask the user for confirmation before sending it.
