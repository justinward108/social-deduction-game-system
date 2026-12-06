import logging

import pytest


@pytest.fixture(autouse=True)
def fail_on_logged_exceptions(caplog):
    """Any exception the bot logs (e.g. inside a command or button) fails the test."""
    caplog.set_level(logging.WARNING, logger="sdgsystem")
    yield
    bad = [r for r in caplog.records if r.name.startswith("sdgsystem") and r.exc_info]
    assert not bad, "\n".join(f"{r.getMessage()}: {r.exc_info[1]!r}" for r in bad)
