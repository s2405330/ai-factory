import logging
import os

LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO").upper()
DISPATCH_LEASE_SECONDS = int(os.getenv("DISPATCH_LEASE_SECONDS", "1200"))


def setup_logging():
    logging.basicConfig(
        level=getattr(logging, LOG_LEVEL, logging.INFO),
        format='%(asctime)s %(levelname)s %(name)s %(message)s',
    )
