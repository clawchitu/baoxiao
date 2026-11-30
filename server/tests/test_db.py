"""CI 里 pytest 必须真的连上 Postgres 16（REVIEW.md 12.6）。本机没设 TEST_DATABASE_URL 时跳过，CI 上缺了就失败。"""

import os

import psycopg
import pytest


def test_postgres_reachable():
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        if os.environ.get("CI"):
            pytest.fail("CI 上必须设 TEST_DATABASE_URL")
        pytest.skip("没设 TEST_DATABASE_URL")
    with psycopg.connect(url.replace("postgresql+psycopg://", "postgresql://")) as conn:
        assert conn.execute("select 1").fetchone() == (1,)
        assert conn.execute("select current_setting('server_version_num')::int / 10000").fetchone() == (16,)
