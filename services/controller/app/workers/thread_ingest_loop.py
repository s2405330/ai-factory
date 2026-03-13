import os
import time

from app.repositories.worker_sessions import list_active_worker_sessions
from app.services.result_collector import collect_thread_events

POLL_INTERVAL = int(os.getenv("THREAD_INGEST_INTERVAL_SECONDS", "10"))


def loop_forever():
    while True:
        for worker_session in list_active_worker_sessions():
            collect_thread_events(worker_session)
        time.sleep(POLL_INTERVAL)
