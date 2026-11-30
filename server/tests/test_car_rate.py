"""车补标准（「我的 → 车补标准」）：所有人能看，只有管理员能改（plan.md PR9 验收：普通用户改不了）。"""

import pytest

from app import db

from .ledger_helpers import count


def test_default_rate_is_1_5(user_a):
    assert user_a.client.get("/api/settings/car-rate").json()["rate"] == "1.5"


def test_normal_user_cannot_change_rate(user_a):
    r = user_a.client.put("/api/settings/car-rate", json={"rate": "3"})
    assert r.status_code == 403
    assert user_a.client.get("/api/settings/car-rate").json()["rate"] == "1.5"


def test_admin_changes_rate_for_everyone(admin, user_a):
    r = admin.client.put("/api/settings/car-rate", json={"rate": " 1.80 "})
    assert r.status_code == 200 and r.json()["rate"] == "1.8"
    assert user_a.client.get("/api/settings/car-rate").json()["rate"] == "1.8"
    with db.tx() as conn:
        row = conn.execute(db.settings.select()).one()
    assert row.value == "1.8" and row.updated_by == admin.id
    assert count(db.settings) == 1


@pytest.mark.parametrize(
    ("raw", "message"),
    [
        ("0", "车补标准要大于 0"),
        ("0.00", "车补标准要大于 0"),
        ("-1", "车补标准要大于 0"),
        ("1.555", "车补标准最多两位小数"),
        ("abc", "车补标准要填 0.01 到 999.99 之间的数字"),
        ("1000", "车补标准要填 0.01 到 999.99 之间的数字"),
        ("", "车补标准要填 0.01 到 999.99 之间的数字"),
    ],
)
def test_rate_validation(admin, raw, message):
    r = admin.client.put("/api/settings/car-rate", json={"rate": raw})
    assert r.status_code == 422 and r.json()["message"] == message
    assert admin.client.get("/api/settings/car-rate").json()["rate"] == "1.5"


def test_rate_requires_login(client):
    assert client.get("/api/settings/car-rate").status_code == 401
    assert client.put("/api/settings/car-rate", json={"rate": "2"}).status_code == 401
