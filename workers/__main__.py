"""Entry point: ``python -m workers``."""
from __future__ import annotations

import signal
import threading

from container import build_services
from core.config import settings
from services.email.smtp import SmtpEmailSender
from services.logging import configure_logging, get_logger

from .runtime import Worker


def main() -> None:
    configure_logging()
    log = get_logger("workers")

    worker = Worker(build_services(SmtpEmailSender()))
    stop = threading.Event()

    def request_stop(signum: int, _frame: object) -> None:
        log.info("worker.stop_requested", signal=signal.Signals(signum).name)
        stop.set()

    signal.signal(signal.SIGTERM, request_stop)
    signal.signal(signal.SIGINT, request_stop)

    worker.run_forever(stop, settings.worker_poll_interval_seconds)


if __name__ == "__main__":
    main()
