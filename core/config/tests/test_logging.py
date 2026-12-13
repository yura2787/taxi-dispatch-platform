"""Logging of the real settings: our INFO lines reach the console, where
`docker compose logs` reads them.

The test settings keep base.LOGGING, and Django applied it at startup; these tests
read what it writes rather than configure logging again (dictConfig would close the
handlers of the whole process, pytest's included).
"""

import io
import logging

import pytest


@pytest.fixture
def console():
    """What the console handler of ``apps`` writes, caught in a buffer meanwhile."""
    handlers = [
        handler
        for handler in logging.getLogger("apps").handlers
        if isinstance(handler, logging.StreamHandler)
    ]
    assert len(handlers) == 1, "LOGGING gives the apps logger one console handler"
    buffer = io.StringIO()
    previous = handlers[0].setStream(buffer)
    yield buffer
    handlers[0].setStream(previous)


class TestAppLogs:
    def test_info_of_our_code_reaches_the_console(self, console):
        logging.getLogger("apps.accounts.tokens").info("Token refused: %s", "expired")

        assert console.getvalue() == "INFO apps.accounts.tokens: Token refused: expired\n"

    def test_debug_of_our_code_stays_out(self, console):
        logging.getLogger("apps.accounts.tokens").debug("noise")

        assert console.getvalue() == ""

    def test_other_loggers_do_not_write_through_it(self, console):
        # Only apps.* is ours to configure: a library's INFO is not let out by this.
        logging.getLogger("some.library").info("library detail")

        assert console.getvalue() == ""
