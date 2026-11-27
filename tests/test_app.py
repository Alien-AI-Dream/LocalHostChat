import os
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest
from fastapi.testclient import TestClient

import main


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("CI", "1")  # 测试中不触发防火墙 / 自动开浏览器
    monkeypatch.setattr(main, "UPLOAD_DIR", str(tmp_path / "received"))
    monkeypatch.setattr(main, "CHAT_HISTORY", [])
    monkeypatch.setattr(main, "RECEIVED_FILES", {})
    with TestClient(main.app) as c:
        yield c


def test_index_replaces_placeholders(client):
    r = client.get("/")
    assert r.status_code == 200
    html = r.text
    for ph in ("{MY_IP}", "{MY_PORT}", "{QR_SVG}", "{INIT_NICK}"):
        assert ph not in html
    assert "view-chat" in html and "manifest.webmanifest" in html


def test_manifest(client):
    r = client.get("/manifest.webmanifest")
    assert r.status_code == 200
    assert "manifest" in r.headers["content-type"]
    data = r.json()
    assert data["display"] == "standalone"
    assert data["start_url"] == "/"
    assert len(data["icons"]) >= 2


def test_service_worker(client):
    r = client.get("/sw.js")
    assert r.status_code == 200
    assert "javascript" in r.headers["content-type"]
    assert "lanlink-v1" in r.text


@pytest.mark.parametrize("size", [180, 192, 512])
def test_icons_png(client, size):
    r = client.get(f"/icons/{size}.png")
    assert r.status_code == 200
    assert r.headers["content-type"] == "image/png"
    body = r.content
    assert body[:8] == b"\x89PNG\r\n\x1a\n"
    w, h = struct.unpack(">II", body[16:24])
    assert (w, h) == (size, size)


def test_upload_and_download(client, tmp_path):
    r = client.post("/api/upload", files={"files": ("hello.txt", b"hello lan", "text/plain")})
    assert r.status_code == 200
    fid = r.json()["files"][0]["file_id"]
    assert r.json()["files"][0]["name"] == "hello.txt"
    dl = client.get(f"/api/files/{fid}")
    assert dl.status_code == 200
    assert dl.content == b"hello lan"
    hist = client.get("/api/history").json()
    assert any(f["id"] == fid for f in hist["files"])
    assert any(n.endswith("hello.txt") for n in os.listdir(tmp_path / "received"))


def test_upload_path_traversal_sanitized(client, tmp_path):
    r = client.post("/api/upload", files={"files": ("../../evil.txt", b"x", "text/plain")})
    assert r.status_code == 200
    assert r.json()["files"][0]["name"] == "evil.txt"
    assert not (tmp_path / "evil.txt").exists()
    assert not (tmp_path.parent / "evil.txt").exists()
    assert any(n.endswith("evil.txt") for n in os.listdir(tmp_path / "received"))


def test_upload_size_limit(client, tmp_path, monkeypatch):
    monkeypatch.setattr(main, "MAX_UPLOAD", 10)
    r = client.post("/api/upload", files={"files": ("big.bin", b"x" * 64, "application/octet-stream")})
    assert r.status_code == 413
    received = tmp_path / "received"
    assert not received.exists() or not list(received.iterdir())


def test_download_unknown_404(client):
    assert client.get("/api/files/deadbeef").status_code == 404


def test_websocket_chat_broadcast(client):
    with client.websocket_connect("/ws") as ws1, client.websocket_connect("/ws") as ws2:
        ws1.send_json({"type": "chat", "text": "hi", "sender": "A"})
        msg = ws2.receive_json()
        assert msg["type"] == "chat"
        assert msg["data"]["text"] == "hi"
        assert msg["data"]["sender"] == "A"
        echo = ws1.receive_json()
        assert echo["data"]["text"] == "hi"
    hist = client.get("/api/history").json()
    assert any(m["text"] == "hi" for m in hist["chat"])


def test_history_shape(client):
    data = client.get("/api/history").json()
    assert isinstance(data["chat"], list)
    assert isinstance(data["files"], list)


def test_firewall_noop_on_non_windows(monkeypatch):
    import subprocess as sp
    monkeypatch.setattr(main.sys, "platform", "linux")

    def boom(*a, **k):
        raise AssertionError("non-Windows must not touch firewall")

    monkeypatch.setattr(sp, "run", boom)
    main.register_firewall_rule()


def test_firewall_idempotent_reuses_existing(monkeypatch, capsys):
    import subprocess as sp
    monkeypatch.setattr(main.sys, "platform", "win32")
    monkeypatch.setattr(main, "MY_PORT", 8080)
    monkeypatch.setattr(main, "_firewall_ports", lambda: {"8080"})

    def boom(*a, **k):
        raise AssertionError("must not create a duplicate rule")

    monkeypatch.setattr(sp, "run", boom)
    main.register_firewall_rule()
    assert "active for port 8080" in capsys.readouterr().out


def test_firewall_warns_when_cannot_create(monkeypatch, capsys):
    import subprocess as sp
    monkeypatch.setattr(main.sys, "platform", "win32")
    monkeypatch.setattr(main, "MY_PORT", 8099)
    monkeypatch.setattr(main, "_firewall_ports", lambda: set())

    class R:
        returncode = 1
        stdout = ""
        stderr = "denied"

    monkeypatch.setattr(sp, "run", lambda *a, **k: R())
    main.register_firewall_rule()
    out = capsys.readouterr().out
    assert "无法自动添加" in out and "8099" in out


def test_lan_ipv4_filter():
    assert main._is_lan_ipv4("192.168.3.22")
    assert main._is_lan_ipv4("10.0.0.8")
    assert main._is_lan_ipv4("172.31.255.2")
    assert not main._is_lan_ipv4("127.0.0.1")
    assert not main._is_lan_ipv4("169.254.98.64")
    assert not main._is_lan_ipv4("198.18.0.1")


def test_get_local_ip_prefers_real_wlan(monkeypatch):
    class R:
        returncode = 0
        stdout = '[{"Alias":"WLAN","IP":"192.168.3.22"},{"Alias":"vEthernet (WSL)","IP":"172.30.240.1"},{"Alias":"Ethernet","IP":"192.168.56.1"}]'

    import subprocess
    monkeypatch.setattr(main.sys, "platform", "win32")
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: R())
    assert main.get_local_ip() == "192.168.3.22"