"""Process logging setup shared by the entrypoints.

Third-party HTTP clients log one INFO line per request, including the full URL. That is noise at INFO
and can carry a query string, so their loggers are held at WARNING. Application loggers keep INFO.
"""

import logging

DEFAULT_FORMAT = "%(asctime)s %(levelname)s %(name)s %(message)s"
QUIET_LOGGERS = ("httpx", "httpcore")


def configure_logging(fmt: str = DEFAULT_FORMAT) -> None:
    logging.basicConfig(level=logging.INFO, format=fmt)
    for name in QUIET_LOGGERS:
        logging.getLogger(name).setLevel(logging.WARNING)
