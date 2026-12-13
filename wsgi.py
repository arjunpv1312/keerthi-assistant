import atexit

from app import app, db_store
from config import RETENTION_PURGE_SECONDS, TIMER_CHECK_INTERVAL_SECONDS
from db import TimerWatcher

watcher = TimerWatcher(
    db_store,
    interval_seconds=TIMER_CHECK_INTERVAL_SECONDS,
    retention_seconds=RETENTION_PURGE_SECONDS,
)
watcher.start()
atexit.register(watcher.stop)

application = app
