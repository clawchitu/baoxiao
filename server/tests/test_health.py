from pathlib import Path

from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


def test_healthz():
    r = client.get("/healthz")
    assert r.status_code == 200
    assert r.json() == {"ok": True}


def test_unknown_api_is_json_404():
    r = client.get("/api/nope")
    assert r.status_code == 404
    assert r.json() == {"error": "not_found"}


def test_spa_fallback_and_static(tmp_path, monkeypatch):
    import app.main as m

    (tmp_path / "index.html").write_text("<html>INDEX</html>", encoding="utf-8")
    (tmp_path / "icon-180.png").write_bytes(b"PNG")
    monkeypatch.setattr(m, "WEB_DIST", tmp_path)
    c = TestClient(m.app)
    assert c.get("/").text == "<html>INDEX</html>"
    assert c.get("/settle/2026-11").text == "<html>INDEX</html>"
    assert c.get("/icon-180.png").content == b"PNG"
    (tmp_path / "manifest.webmanifest").write_text('{"display": "standalone"}', encoding="utf-8")
    r = c.get("/manifest.webmanifest")
    assert r.headers["content-type"] == "application/manifest+json" and r.json()["display"] == "standalone"
    # 穿越、NUL、超长路径段都回落到首页，不 500、不读到 WEB_DIST 以外的文件
    assert c.get("/%2e%2e/%2e%2e/etc/passwd").text == "<html>INDEX</html>"
    assert c.get("/%00").status_code == 200
    assert c.get("/" + "a" * 5000).status_code == 200
    # /api 本身也不回落到首页
    assert c.get("/api").status_code == 404


def test_security_headers():
    r = client.get("/healthz")
    assert "frame-ancestors 'none'" in r.headers["content-security-policy"]
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["x-frame-options"] == "DENY"


def test_real_manifest_and_index_meta():
    """加到主屏全屏打开（黄总 12/1）：manifest 是 standalone，名字、主题色、180/512 图标都在；
    index.html 有 iOS 的全屏标记。"""
    import json

    web = Path(__file__).resolve().parents[2] / "web"
    man = json.loads((web / "public" / "manifest.webmanifest").read_text(encoding="utf-8"))
    assert man["display"] == "standalone" and man["start_url"] == "/" and man["scope"] == "/"
    assert man["name"] == man["short_name"] == "报销小助手" and man["theme_color"] == "#0F7B64"
    sizes = {i["sizes"] for i in man["icons"]}
    assert {"180x180", "512x512"} <= sizes
    for i in man["icons"]:
        assert (web / "public" / i["src"].lstrip("/")).is_file()
    html = (web / "index.html").read_text(encoding="utf-8")
    for needle in (
        'name="apple-mobile-web-app-capable" content="yes"',
        'name="apple-mobile-web-app-title" content="报销小助手"',
        'name="apple-mobile-web-app-status-bar-style"',
        'rel="apple-touch-icon"',
        'rel="manifest" href="/manifest.webmanifest"',
        "viewport-fit=cover",
    ):
        assert needle in html, needle
