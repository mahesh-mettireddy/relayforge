"""Entrypoint logging: HTTP client libraries stay at WARNING (their INFO lines carry full request URLs)."""
import logging

import pytest

from relayforge.entrypoints.logs import QUIET_LOGGERS, configure_logging


@pytest.fixture(autouse=True)
def _restore_loggers():
    saved = {n: logging.getLogger(n).level for n in QUIET_LOGGERS}
    root, root_level = logging.getLogger(), logging.getLogger().level
    yield
    root.setLevel(root_level)
    for n, level in saved.items():
        logging.getLogger(n).setLevel(level)


def _configure() -> None:
    logging.getLogger().handlers.clear()  # basicConfig is a no-op while the root logger has handlers
    configure_logging()


def test_http_client_loggers_do_not_emit_info():
    _configure()
    for name in QUIET_LOGGERS:
        assert not logging.getLogger(name).isEnabledFor(logging.INFO)
        assert logging.getLogger(name).isEnabledFor(logging.WARNING)


def test_application_loggers_still_emit_info():
    _configure()
    assert logging.getLogger("relayforge.api").isEnabledFor(logging.INFO)
    assert logging.getLogger("relayforge.worker").isEnabledFor(logging.INFO)
