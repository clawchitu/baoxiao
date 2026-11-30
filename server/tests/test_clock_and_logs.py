import datetime as dt
import logging

import pytest

from app import clock, logredact


def test_now_is_shanghai():
    n = clock.now()
    assert n.utcoffset() == dt.timedelta(hours=8)
    assert clock.today() == n.date()


def test_fake_clock_and_naive_rejected():
    clock.set_now(lambda: dt.datetime(2026, 11, 30, 16, 30, tzinfo=dt.UTC))
    try:
        # UTC 16:30 = 上海次日 00:30：「今天」按上海算
        assert clock.today() == dt.date(2026, 12, 1)
        clock.set_now(lambda: dt.datetime(2026, 11, 30))
        with pytest.raises(ValueError):
            clock.now()
    finally:
        clock.set_now(None)


def test_access_log_redacts_tokens():
    assert logredact.redact("/set-password/abcDEF-_123?x=1") == "/set-password/***?x=1"
    assert logredact.redact("/api/password-links/abcDEF-_123") == "/api/password-links/***"
    assert logredact.redact("/api/me") == "/api/me"
    rec = logging.LogRecord("uvicorn.access", logging.INFO, "", 0, '%s - "%s %s HTTP/%s" %d', None, None)
    rec.args = ("1.2.3.4:5", "GET", "/set-password/SECRET", "1.1", 200)
    logredact.RedactTokens().filter(rec)
    assert "SECRET" not in rec.getMessage()
    # main 导入时装好了
    import app.main  # noqa: F401

    assert any(isinstance(f, logredact.RedactTokens) for f in logging.getLogger("uvicorn.access").filters)
