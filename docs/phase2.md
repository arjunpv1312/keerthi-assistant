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

## Email Drafts (`email_drafts` table)

Implemented in [db.py](../db.py) and [email_service.py](../email_service.py) with index `idx_email_drafts_session_status (session_id, status, expires_at)`:

| Column | Type | Purpose |
| --- | --- | --- |
| id | Integer primary key | Unique draft |
| session_id | Text (not null) | Owning conversation session |
| recipient | Text (not null) | Validated single recipient email |
| subject | Text (not null) | Validated subject line (no CR/LF) |
| body | Text (not null) | Plain-text body |
| token_hash | Text (not null) | SHA-256 hash of single-use confirmation token |
| status | Integer (`0`–`3`) | `0` pending, `1` sent, `2` cancelled, `3` sending |
| expires_at | Real (Unix timestamp) | Draft expiration timestamp (10-minute TTL) |
| created_at | Real (Unix timestamp) | Creation time |

The `prepare_email_draft` tool only creates a pending draft and never sees `confirm_token` or sends email directly; sending requires `POST /api/emails/confirm` with the matching `session_id` and `confirm_token`.
