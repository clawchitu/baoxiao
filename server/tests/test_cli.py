import os

import pytest

from app import cli


def test_usage():
    assert cli.main([]) == 2
    assert cli.main(["nope"]) == 2


def test_migrate_connects(monkeypatch, capsys):
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("没设 TEST_DATABASE_URL")
    monkeypatch.setenv("DATABASE_URL", url)
    assert cli.main(["migrate"]) == 0
    assert "没有新的迁移" in capsys.readouterr().out
