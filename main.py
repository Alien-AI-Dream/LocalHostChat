""" 局域网互传助手 - 简化版 (手机浏览器直连) 运行: python main.py """
import socket, json, time, uuid, webbrowser, threading, os, sys
from contextlib import asynccontextmanager
from fastapi import FastAPI, UploadFile, WebSocket, WebSocketDisconnect, Request, HTTPException
from typing import List
from fastapi.responses import HTMLResponse, FileResponse, JSONResponse, Response
from fastapi.middleware.cors import CORSMiddleware
import uvicorn
import qrcode, qrcode.image.svg


#== == == == == == == == = 配置区 == == == == == == == == =
MY_PORT = 8080
CHAT_HISTORY = []  # 聊天记录 [{sender, text, timestamp}]
RECEIVED_FILES = {} # 接收的文件 {id: {path, name, sender, timestamp}}
WS_CLIENTS = set() # WebSocket 客户端集合
MY_IP = "127.0.0.1"
UPLOAD_DIR = "received"  # 接收文件专用目录，避免污染工作目录
MAX_UPLOAD = 1024 * 1024 * 1024  # 单文件上限 1GB，流式写盘防内存耗尽

import random
NICKNAMES_POOL = ["青柠", "海盐", "星野", "晚风", "山雾", "晨光", "岛屿", "汽水", "薄荷", "云杉", "拾光", "南屿", "白泽", "青鸟", "木棉", "潮汐", "萤火", "松果", "岚风", "北落"]

def generate_nickname():
    return random.choice(NICKNAMES_POOL) + str(random.randint(10, 99))


#== == == == == == == == = 网络工具 == == == == == == == == =

def get_local_ip():
    """选择可供局域网设备访问的地址，避免被 WSL/虚拟机/代理网卡覆盖。"""
    if sys.platform == "win32":
        try:
            import subprocess
            cmd = (
                "Get-NetAdapter -Physical -ErrorAction SilentlyContinue | "
                "Where-Object { $_.Status -eq 'Up' } | ForEach-Object { "
                "$a=$_; Get-NetIPAddress -AddressFamily IPv4 -InterfaceIndex $a.ifIndex "
                "-ErrorAction SilentlyContinue | Where-Object { $_.SkipAsSource -eq $false } | "
                "ForEach-Object { [pscustomobject]@{Alias=$a.Name; IP=$_.IPAddress} } } | ConvertTo-Json -Compress"
            )
            r = subprocess.run(["powershell", "-NoProfile", "-Command", cmd],
                               capture_output=True, text=True, timeout=5)
            if r.returncode == 0 and r.stdout.strip():
                data = json.loads(r.stdout)
                if isinstance(data, dict):
                    data = [data]
                candidates = [(str(item.get("Alias", "")), str(item.get("IP", "")))
                              for item in (data if isinstance(data, list) else [])]

                # 手机通常与主机通过 Wi-Fi 连接：优先 WLAN，再选以太网。
                for needle in ("wlan", "wi-fi", "wifi", "无线", "ethernet", "以太网"):
                    for alias, ip in candidates:
                        if needle in alias.lower() and _is_lan_ipv4(ip):
                            return ip

                for alias, ip in candidates:
                    if _is_lan_ipv4(ip) and not any(x in alias.lower() for x in
                            ("virtual", "vethernet", "hyper-v", "wsl", "vpn",
                             "bluetooth", "vmware", "vbox", "web3", "tap", "tun")):
                        return ip
        except Exception:
            pass

    # macOS / Linux（及 Windows 的兜底）：枚举本机地址，排除链路本地和代理网段。
    try:
        for ip in socket.gethostbyname_ex(socket.gethostname())[2]:
            if _is_lan_ipv4(ip):
                return ip
    except Exception:
        pass

    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        return ip if _is_lan_ipv4(ip) else "127.0.0.1"
    except Exception:
        return "127.0.0.1"
    finally:
        s.close()


def _is_lan_ipv4(ip):
    """仅接受常见私有局域网 IPv4，排除 169.254、虚拟代理及环回地址。"""
    try:
        parts = [int(p) for p in ip.split(".")]
        if len(parts) != 4 or any(p < 0 or p > 255 for p in parts):
            return False
        a, b = parts[0], parts[1]
        if ip.startswith("127.") or ip.startswith("169.254."):
            return False
        return (a == 10 or (a == 172 and 16 <= b <= 31) or (a == 192 and b == 168))
    except (AttributeError, ValueError):
        return False


def pick_port(preferred, tries=10):
    """端口被占用时自动顺延，避免直接崩溃（例如旧实例仍在运行）"""
    for p in range(preferred, preferred + tries):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind(("0.0.0.0", p))
                return p
            except OSError:
                continue
    return preferred

# == == == == == == == == = FastAPI 服务 == == == == == == == == =
@asynccontextmanager
async def lifespan(app):
    global MY_IP
    ci = bool(os.environ.get("CI"))
    if not ci:
        register_firewall_rule()
    MY_IP = get_local_ip()

    def open_browser():
        import time as _t
        _t.sleep(1.5)
        webbrowser.open(f"http://127.0.0.1:{MY_PORT}")

    if not ci:
        threading.Thread(target=open_browser, daemon=True).start()

    def warm_icons():
        for s in (180, 192, 512):
            if s not in ICON_CACHE:
                ICON_CACHE[s] = make_icon_png(s)

    threading.Thread(target=warm_icons, daemon=True).start()

    print(f"[OK] 服务已启动 | 本机IP: {MY_IP} | 端口: {MY_PORT}")
    print("手机/电脑浏览器访问: http://{}:{}".format(MY_IP, MY_PORT))
    print("提示：所有设备访问同一个地址即可互相通信")
    yield


app = FastAPI(title="局域网互传", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])

# 广播消息给所有连接的客户端
async def broadcast_to_all(message: dict):
    if WS_CLIENTS:
        msg_str = json.dumps(message)
        disconnected = set()
        for client in WS_CLIENTS:
            try:
                await client.send_text(msg_str)
            except:
                disconnected.add(client)
        # 清理断开的连接
        WS_CLIENTS.difference_update(disconnected)


def _firewall_ports():
    """读取已存在的 LocalHostChat 放行规则覆盖的端口（只读）"""
    import subprocess
    cmd = ('Get-NetFirewallRule -DisplayName "LocalHostChat Server" -ErrorAction SilentlyContinue | '
           'Where-Object { $_.Enabled -eq "True" -and $_.Action -eq "Allow" -and $_.Direction -eq "Inbound" } | '
           'ForEach-Object { ($_ | Get-NetFirewallPortFilter).LocalPort }')
    r = subprocess.run(["powershell", "-NoProfile", "-Command", cmd], capture_output=True, text=True)
    return set(r.stdout.split())


def register_firewall_rule():
    """Add Windows Firewall rule so other LAN devices can connect (idempotent)"""
    if sys.platform != "win32":
        return
    import subprocess
    rule_name = "LocalHostChat Server"
    # 已有覆盖本端口的启用放行规则则复用，避免每次启动重复建规则
    if str(MY_PORT) in _firewall_ports():
        print(f"[FW] Firewall rule active for port {MY_PORT}")
        return
    cmd = f'New-NetFirewallRule -DisplayName "{rule_name}" -Direction Inbound -Protocol TCP -LocalPort {MY_PORT} -Action Allow -ErrorAction Stop'
    result = subprocess.run(["powershell", "-NoProfile", "-Command", cmd], capture_output=True, text=True)
    if result.returncode == 0 and str(MY_PORT) in _firewall_ports():
        print(f"[FW] Firewall rule active for port {MY_PORT}")
    else:
        # 非管理员无法建规则：明确告警，否则局域网设备会被防火墙静默拦截
        print(f"[!] 无法自动添加端口 {MY_PORT} 的防火墙入站规则（需要管理员权限）。")
        print("[!] 局域网设备可能无法连接。请以管理员身份运行一次，或手动执行：")
        print(f'    New-NetFirewallRule -DisplayName "{rule_name}" -Direction Inbound -Protocol TCP -LocalPort {MY_PORT} -Action Allow')

@app.get("/", response_class=HTMLResponse)
def index(): return generate_html()


@app.get("/api/history")
def get_history(): return {
    "chat": CHAT_HISTORY[-100:],  # 最近100条消息
    "files": list(RECEIVED_FILES.values())[-20:] # 最近20个文件
    }

@app.post("/api/upload")
async def upload(files: List[UploadFile], request: Request):
    results = []
    for file in files:
        fid = uuid.uuid4().hex[:8]
        # 只取文件名部分，剥离任何路径成分，防目录穿越；统一落入专用目录
        safe_name = os.path.basename((file.filename or "file").replace("\\", "/")).strip() or "file"
        path = os.path.join(UPLOAD_DIR, f"{fid}_{safe_name}")
        os.makedirs(UPLOAD_DIR, exist_ok=True)
        size = 0
        try:
            with open(path, "wb") as f:
                while True:
                    chunk = await file.read(1024 * 1024)
                    if not chunk:
                        break
                    size += len(chunk)
                    if size > MAX_UPLOAD:
                        raise HTTPException(413, "File too large")
                    f.write(chunk)
        except HTTPException:
            if os.path.exists(path):
                os.remove(path)
            raise
        except OSError:
            if os.path.exists(path):
                os.remove(path)
            raise HTTPException(500, "Write failed")

        # 获取客户端 IP
        client_ip = request.client.host if request.client else "unknown"

        file_info = {
            "id": fid,
            "name": safe_name,
            "path": path,
            "sender": client_ip,
            "size": size,
            "timestamp": time.time()
        }
        RECEIVED_FILES[fid] = file_info
        results.append({"file_id": fid, "name": safe_name})

        # 广播文件通知
        notification = {
            "type": "file",
            "data": file_info
        }
        await broadcast_to_all(notification)

    return {"files": results}


@app.get("/api/files/{file_id}")
async def download(file_id: str):
    if file_id not in RECEIVED_FILES:
        raise HTTPException(404, "File not found")
    return FileResponse(
        RECEIVED_FILES[file_id]["path"],
        filename=RECEIVED_FILES[file_id]["name"]
    )


@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket):
    await websocket.accept()
    WS_CLIENTS.add(websocket)
    try:
        while True:
            data = await websocket.receive_text()
            msg = json.loads(data)

            # 处理聊天消息
            if msg.get("type") == "chat":
                chat_msg = {
                    "type": "chat",
                    "data": {
                        "text": msg["text"],
                        "sender": msg.get("sender", "匿名"),
                        "timestamp": time.time()
                    }
                }
                CHAT_HISTORY.append(chat_msg["data"])
                await broadcast_to_all(chat_msg)

    except WebSocketDisconnect:
        WS_CLIENTS.discard(websocket)
    except Exception as e:
        print(f"WebSocket 错误: {e}")
        WS_CLIENTS.discard(websocket)


#== == == == == == == == = PWA 支持 == == == == == == == == =
import struct, zlib, math

ICON_CACHE = {}

def make_icon_png(size):
    """纯标准库绘制应用图标：青色渐变底 + 白色电波符号（无需 Pillow，2x 超采样抗锯齿）"""
    S = size * 2
    c1, c2, glyph = (34, 211, 238), (7, 89, 115), (255, 255, 255)
    cx = cy = S / 2.0
    r_dot = 0.052 * S
    bands = ((0.16 * S, 0.026 * S), (0.27 * S, 0.026 * S))
    rows = []
    for y in range(size):
        row = bytearray()
        for x in range(size):
            acc = [0.0, 0.0, 0.0]
            for sy in (0, 1):
                for sx in (0, 1):
                    px, py = x * 2 + sx + 0.5, y * 2 + sy + 0.5
                    t = (px + py) / (2.0 * S)
                    cr = c1[0] + (c2[0] - c1[0]) * t
                    cg = c1[1] + (c2[1] - c1[1]) * t
                    cb = c1[2] + (c2[2] - c1[2]) * t
                    dx, dy = px - cx, py - cy
                    d = math.hypot(dx, dy)
                    white = d < r_dot
                    if not white:
                        for R, T in bands:
                            if abs(d - R) < T:
                                ang = math.degrees(math.atan2(dy, dx))
                                if -50 <= ang <= 50 or 130 <= ang <= 230:
                                    white = True
                                break
                    if white:
                        cr, cg, cb = glyph
                    acc[0] += cr; acc[1] += cg; acc[2] += cb
            row.extend((int(acc[0] / 4), int(acc[1] / 4), int(acc[2] / 4)))
        rows.append(b"\x00" + bytes(row))
    raw = b"".join(rows)
    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xffffffff)
    ihdr = struct.pack(">IIBBBBB", size, size, 8, 2, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr)
            + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))


@app.get("/icons/{size}.png")
def app_icon(size: int):
    if size not in (180, 192, 512):
        raise HTTPException(404, "Icon size not available")
    if size not in ICON_CACHE:
        ICON_CACHE[size] = make_icon_png(size)
    return Response(ICON_CACHE[size], media_type="image/png",
                    headers={"Cache-Control": "public, max-age=86400"})


@app.get("/manifest.webmanifest")
def manifest():
    return JSONResponse({
        "id": "/",
        "name": "局域网互传助手",
        "short_name": "局域网互传",
        "description": "同一 WiFi 下扫码即用的文件互传与实时聊天工具",
        "lang": "zh-CN",
        "dir": "ltr",
        "start_url": "/",
        "scope": "/",
        "display": "standalone",
        "orientation": "any",
        "background_color": "#06141b",
        "theme_color": "#06141b",
        "categories": ["utilities", "productivity"],
        "icons": [
            {"src": "/icons/192.png", "sizes": "192x192", "type": "image/png", "purpose": "any"},
            {"src": "/icons/512.png", "sizes": "512x512", "type": "image/png", "purpose": "any"},
            {"src": "/icons/512.png", "sizes": "512x512", "type": "image/png", "purpose": "maskable"},
        ],
    }, media_type="application/manifest+json", headers={"Cache-Control": "no-cache"})


SW_JS = """const CACHE = 'lanlink-v1';
const SHELL = ['/', '/manifest.webmanifest', '/icons/180.png', '/icons/192.png', '/icons/512.png'];
self.addEventListener('install', e => {
  e.waitUntil(caches.open(CACHE).then(c => c.addAll(SHELL)).then(() => self.skipWaiting()));
});
self.addEventListener('activate', e => {
  e.waitUntil(caches.keys().then(ks => Promise.all(ks.filter(k => k !== CACHE).map(k => caches.delete(k)))).then(() => self.clients.claim()));
});
self.addEventListener('fetch', e => {
  const url = new URL(e.request.url);
  if (e.request.method !== 'GET' || url.origin !== self.location.origin) return;
  if (url.pathname.startsWith('/api/') || url.pathname === '/ws') return;
  if (e.request.mode === 'navigate') {
    e.respondWith(fetch(e.request).then(res => {
      const copy = res.clone();
      caches.open(CACHE).then(c => c.put('/', copy));
      return res;
    }).catch(() => caches.match('/').then(hit => hit || new Response(
      '<!DOCTYPE html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>局域网互传</title><body style="margin:0;min-height:100vh;display:flex;align-items:center;justify-content:center;background:#06141b;color:#d9f1f7;font-family:sans-serif"><div style="text-align:center"><div style="font-size:18px;font-weight:700;margin-bottom:8px">服务未运行</div><div style="font-size:13px;opacity:.7">请先在电脑上启动局域网互传，再刷新本页</div></div></body>',
      { headers: { 'Content-Type': 'text/html;charset=utf-8' } }))));
    return;
  }
  e.respondWith(caches.match(e.request).then(hit => hit || fetch(e.request).then(res => {
    if (res.ok && (url.pathname.startsWith('/icons/') || url.pathname === '/manifest.webmanifest')) {
      const copy = res.clone();
      caches.open(CACHE).then(c => c.put(e.request, copy));
    }
    return res;
  })));
});
"""

@app.get("/sw.js")
def service_worker():
    return Response(SW_JS, media_type="application/javascript",
                    headers={"Cache-Control": "no-cache", "Service-Worker-Allowed": "/"})


#== == == == == == == == = 前端 HTML == == == == == == == == =



def get_qr_svg(url):
    img = qrcode.make(url, image_factory=qrcode.image.svg.SvgPathImage, box_size=10, border=2)
    svg = img.to_string().decode("utf-8")
    svg = svg.replace('width="29mm"', 'width="100%"').replace('height="29mm"', 'height="100%"')
    svg = svg.replace('<path d=', '<path fill="#1a1a1a" d=')
    return svg


def generate_html():
    init_nick = generate_nickname()
    return """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover,interactive-widget=resizes-content">
<meta name="theme-color" content="#e8f1f2" media="(prefers-color-scheme: light)">
<meta name="theme-color" content="#06141b" media="(prefers-color-scheme: dark)">
<link rel="manifest" href="/manifest.webmanifest">
<link rel="apple-touch-icon" href="/icons/180.png">
<meta name="mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-status-bar-style" content="black-translucent">
<meta name="apple-mobile-web-app-title" content="局域网互传">
<title>局域网互传</title>
<link rel="icon" href="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24'%3E%3Crect width='24' height='24' rx='6' fill='%230891b2'/%3E%3Ccircle cx='12' cy='12' r='2' fill='white'/%3E%3Cpath d='M7.5 7.5a6.4 6.4 0 0 0 0 9M16.5 7.5a6.4 6.4 0 0 1 0 9' stroke='white' stroke-width='2' fill='none' stroke-linecap='round'/%3E%3C/svg%3E">
<style>
:root{
  --bg:#e8f1f2; --glow1:rgba(6,182,212,.16); --glow2:rgba(245,158,11,.10);
  --surface:#ffffff; --surface2:#f1f7f8; --line:rgba(8,145,178,.16); --line2:rgba(8,145,178,.32);
  --ink:#0b2530; --ink2:#42606b; --ink3:#52707b;
  --accent:#0891b2; --accent2:#06b6d4; --accent-text:#0e7490; --accent-ink:#ffffff;
  --self1:#0e7490; --self2:#155e75; --self-ink:#ffffff;
  --amber:#d97706; --badge-ink:#ffffff; --green:#059669; --red:#dc2626;
  --grid:rgba(8,145,178,.07); --shadow:0 8px 28px rgba(11,37,48,.12);
  --mono:'Cascadia Code','JetBrains Mono','SF Mono',Consolas,'Courier New',monospace;
}
@media (prefers-color-scheme: dark){
  :root{
    --bg:#06141b; --glow1:rgba(34,211,238,.09); --glow2:rgba(251,191,36,.05);
    --surface:#0c222c; --surface2:#102b37; --line:rgba(34,211,238,.14); --line2:rgba(34,211,238,.34);
    --ink:#d9f1f7; --ink2:#9dbcc6; --ink3:#6f93a0;
    --accent:#22d3ee; --accent2:#67e8f9; --accent-text:#67e8f9; --accent-ink:#04252e;
    --self1:#155e75; --self2:#0e7490; --self-ink:#e8fbff;
    --amber:#fbbf24; --badge-ink:#06141b; --green:#34d399; --red:#f87171;
    --grid:rgba(34,211,238,.055); --shadow:0 10px 32px rgba(0,0,0,.4);
  }
}
*{margin:0;padding:0;box-sizing:border-box;-webkit-tap-highlight-color:transparent}
[hidden]{display:none !important}
html,body{height:100%}
body{
  position:fixed; inset:0; overflow:hidden; color:var(--ink);
  font-family:'PingFang SC','HarmonyOS Sans SC','MiSans','Microsoft YaHei','Segoe UI',system-ui,sans-serif;
  font-size:15px; line-height:1.5;
  background:radial-gradient(900px 520px at 8% -10%,var(--glow1),transparent 60%),
             radial-gradient(820px 520px at 100% 110%,var(--glow2),transparent 60%),var(--bg);
}
::-webkit-scrollbar{width:8px;height:8px}
::-webkit-scrollbar-track{background:transparent}
::-webkit-scrollbar-thumb{background:var(--line2);border-radius:8px}
::-webkit-scrollbar-thumb:hover{background:var(--accent)}
*{scrollbar-width:thin;scrollbar-color:var(--line2) transparent}
button{font-family:inherit;cursor:pointer;border:none;background:none;color:inherit;-webkit-user-select:none;user-select:none}
button:focus-visible,input:focus-visible,textarea:focus-visible,a:focus-visible{outline:2px solid var(--accent);outline-offset:2px}
.ic{width:20px;height:20px;fill:none;stroke:currentColor;stroke-width:2;stroke-linecap:round;stroke-linejoin:round;flex-shrink:0}
.mono{font-family:var(--mono)}
.app{height:var(--app-h,100dvh);display:flex;flex-direction:column}

/* ===== 顶栏 ===== */
header{display:flex;align-items:center;gap:12px;padding:10px 16px;padding-top:calc(10px + env(safe-area-inset-top,0px));background:var(--surface);border-bottom:1px solid var(--line);animation:fadeDown .35s ease-out both}
.brand{display:flex;align-items:center;gap:10px;min-width:0}
.logo{width:36px;height:36px;border-radius:11px;display:flex;align-items:center;justify-content:center;background:linear-gradient(135deg,var(--accent2),var(--accent));color:var(--accent-ink);box-shadow:0 3px 10px rgba(8,145,178,.35)}
.logo .ic{width:22px;height:22px}
.brand-t{display:flex;flex-direction:column;line-height:1.2}
.brand-t b{font-size:15px;letter-spacing:.02em}
.mono-tag{font-family:var(--mono);font-size:9.5px;letter-spacing:.22em;color:var(--ink3);text-transform:uppercase}
.head-right{margin-left:auto;display:flex;align-items:center;gap:8px}
.status-pill{display:flex;align-items:center;gap:6px;padding:5px 10px;border-radius:999px;background:var(--surface2);border:1px solid var(--line);font-family:var(--mono);font-size:11px;color:var(--ink2);white-space:nowrap}
.dot{width:8px;height:8px;border-radius:50%;background:var(--ink3);flex-shrink:0}
.dot.on{background:var(--green);box-shadow:0 0 0 0 rgba(16,185,129,.5);animation:pulse 2.2s infinite}
.dot.retry{background:var(--amber)}
.dot.off{background:var(--red)}
.nick-chip{display:flex;align-items:center;gap:7px;padding:4px 10px 4px 4px;border-radius:999px;background:var(--surface2);border:1px solid var(--line);font-size:13px;font-weight:600;color:var(--ink);transition:border-color .15s;max-width:160px}
.nick-chip:hover{border-color:var(--line2)}
.nick-chip .ic{width:13px;height:13px;color:var(--ink3)}
.nick-chip span{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.avatar{width:26px;height:26px;border-radius:50%;background:linear-gradient(135deg,var(--self1),var(--self2));color:var(--self-ink);display:flex;align-items:center;justify-content:center;font-size:13px;font-weight:700;flex-shrink:0}

/* ===== 移动端标签栏 ===== */
.tabs{display:none;gap:6px;padding:8px 12px 4px}
.tab{flex:1;display:flex;align-items:center;justify-content:center;gap:6px;padding:9px 4px;border-radius:11px;font-size:13.5px;font-weight:600;color:var(--ink2);border:1px solid transparent;position:relative;transition:all .15s}
.tab .ic{width:17px;height:17px}
.tab.active{background:var(--surface);color:var(--accent-text);border-color:var(--line2);box-shadow:0 2px 8px rgba(8,145,178,.12)}
.badge{min-width:17px;height:17px;padding:0 5px;border-radius:999px;background:var(--amber);color:var(--badge-ink);font-size:10.5px;font-weight:700;display:flex;align-items:center;justify-content:center;font-family:var(--mono)}

/* ===== 主体布局 ===== */
.body{flex:1;min-height:0;display:grid;grid-template-columns:minmax(0,1fr) 340px}
.view{display:flex;flex-direction:column;min-height:0}
.side{display:flex;flex-direction:column;min-height:0;overflow-y:auto;background:var(--surface);border-left:1px solid var(--line)}
.side-sec{padding:16px}
.side-sec + .side-sec{border-top:1px solid var(--line)}
#view-files{flex:1;min-height:280px}
.sec-label{display:flex;align-items:center;gap:7px;font-family:var(--mono);font-size:10px;letter-spacing:.18em;text-transform:uppercase;color:var(--accent-text);margin-bottom:12px;font-weight:600}
.tick{width:4px;height:12px;border-radius:2px;background:linear-gradient(180deg,var(--accent2),var(--accent))}
.count{margin-left:auto;color:var(--ink3);letter-spacing:0}

/* ===== 连接区 ===== */
.qr-wrap{display:flex;justify-content:center;padding:4px 0 12px}
.qr-card{width:176px;padding:10px;background:#fff;border-radius:14px;border:1px solid var(--line2);box-shadow:0 0 0 4px var(--surface2),var(--shadow)}
.qr-card svg{width:100%;height:auto;display:block}
.addr-row{display:flex;align-items:center;gap:6px;background:var(--surface2);border:1px solid var(--line);border-radius:11px;padding:6px 6px 6px 12px}
.addr{flex:1;font-family:var(--mono);font-size:13px;color:var(--ink);overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.icon-btn{width:34px;height:34px;border-radius:9px;display:flex;align-items:center;justify-content:center;color:var(--accent-text);background:var(--surface);border:1px solid var(--line);transition:all .15s;flex-shrink:0}
.icon-btn:hover{border-color:var(--accent);transform:translateY(-1px)}
.icon-btn:active{transform:scale(.94)}
.icon-btn .ic{width:16px;height:16px}
.hint{font-size:12px;color:var(--ink2);margin-top:10px;line-height:1.6}
.conn-line{display:flex;align-items:center;gap:7px;margin-top:10px;font-family:var(--mono);font-size:11px;color:var(--ink2)}

/* ===== 聊天区 ===== */
.chat-view{min-width:0}
.chat-main{flex:1;min-height:0;position:relative;display:flex;flex-direction:column}
.chat-scroll{flex:1;min-height:0;overflow-y:auto;overscroll-behavior:contain;display:flex;flex-direction:column;padding:18px clamp(14px,3vw,40px);background-image:radial-gradient(var(--grid) 1px,transparent 1px);background-size:22px 22px}
.msg{display:flex;flex-direction:column;align-items:flex-start;max-width:min(78%,640px);margin-top:12px}
.msg.anim{animation:msgIn .18s ease-out both}
.msg.self{align-self:flex-end;align-items:flex-end}
.msg:not(.self){align-self:flex-start}
.msg.grouped{margin-top:3px}
.msg.grouped .meta{display:none}
.meta{font-family:var(--mono);font-size:10.5px;color:var(--ink3);margin:0 4px 3px}
.bubble{padding:9px 14px;border-radius:14px;border-bottom-left-radius:4px;background:var(--surface);border:1px solid var(--line);color:var(--ink);font-size:15px;line-height:1.5;word-break:break-word;white-space:pre-wrap;box-shadow:0 1px 3px rgba(11,37,48,.06)}
.self .bubble{background:linear-gradient(135deg,var(--self1),var(--self2));color:var(--self-ink);border:none;border-bottom-left-radius:14px;border-bottom-right-radius:4px}
.sys{align-self:center;margin-top:12px;font-family:var(--mono);font-size:10.5px;color:var(--ink3);background:var(--surface2);border:1px solid var(--line);padding:3px 12px;border-radius:999px;animation:msgIn .18s ease-out both}
.empty{margin:auto;display:flex;flex-direction:column;align-items:center;gap:6px;text-align:center;padding:36px 20px;color:var(--ink3)}
.empty .ic{width:44px;height:44px;opacity:.45;margin-bottom:6px;stroke-width:1.5}
.empty b{font-size:14px;color:var(--ink2);font-weight:600}
.empty span{font-size:12px}
.new-pill{position:absolute;left:50%;transform:translateX(-50%);bottom:12px;display:flex;align-items:center;gap:5px;padding:7px 14px;border-radius:999px;background:var(--surface);border:1px solid var(--line2);box-shadow:var(--shadow);font-family:var(--mono);font-size:11.5px;color:var(--accent-text);font-weight:600;animation:fadeUp .2s ease-out both}
.new-pill .ic{width:14px;height:14px}

/* ===== 输入区 ===== */
.composer{border-top:1px solid var(--line);background:var(--surface);padding:10px 12px;padding-bottom:calc(10px + env(safe-area-inset-bottom,0px))}
.composer-row{display:flex;align-items:flex-end;gap:8px}
.attach{width:46px;height:46px;border-radius:13px;background:var(--surface2)}
.attach .ic{width:19px;height:19px}
#msgInput{flex:1;min-width:0;min-height:46px;max-height:160px;padding:11px 14px;border-radius:13px;border:1.5px solid var(--line);background:var(--surface2);color:var(--ink);font-family:inherit;font-size:16px;line-height:1.45;resize:none;outline:none;overflow-y:auto;transition:border-color .15s,box-shadow .15s}
#msgInput::placeholder{color:var(--ink3)}
#msgInput:focus{border-color:var(--accent);box-shadow:0 0 0 3px rgba(8,145,178,.15);background:var(--surface)}
.send-btn{width:46px;height:46px;border-radius:13px;display:flex;align-items:center;justify-content:center;background:linear-gradient(135deg,var(--accent2),var(--accent));color:var(--accent-ink);box-shadow:0 3px 12px rgba(8,145,178,.35);transition:all .15s;flex-shrink:0}
.send-btn .ic{width:20px;height:20px;margin-left:-2px}
.send-btn:hover:not(:disabled){transform:translateY(-1px);box-shadow:0 5px 16px rgba(8,145,178,.45)}
.send-btn:active:not(:disabled){transform:scale(.93)}
.send-btn:disabled{opacity:.4;box-shadow:none;cursor:default}
.composer-hint{margin-top:7px;text-align:center;font-size:10px;letter-spacing:.06em;color:var(--ink3)}

/* ===== 文件区 ===== */
.dropzone{display:flex;flex-direction:column;align-items:center;gap:3px;width:100%;padding:16px 12px;border-radius:13px;border:1.5px dashed var(--line2);background:var(--surface2);color:var(--accent-text);transition:all .15s;margin-bottom:12px}
.dropzone:hover{border-color:var(--accent);background:var(--surface);transform:translateY(-1px)}
.dz-ic{width:22px;height:22px;margin-bottom:3px}
.dz-t{font-size:13.5px;font-weight:600}
.dz-s{font-size:11px;color:var(--ink3)}
.file-list{flex:1;min-height:100px;overflow-y:auto;overscroll-behavior:contain;display:flex;flex-direction:column;gap:8px}
.file-item{display:flex;align-items:center;gap:10px;padding:9px 10px;border-radius:12px;background:var(--surface2);border:1px solid var(--line);text-decoration:none;color:var(--ink);transition:all .15s;flex-shrink:0}
.file-item:hover{border-color:var(--accent);transform:translateX(2px)}
.ext{width:38px;height:38px;border-radius:10px;background:linear-gradient(135deg,var(--self1),var(--self2));color:var(--self-ink);display:flex;align-items:center;justify-content:center;font-family:var(--mono);font-size:9px;font-weight:700;letter-spacing:.03em;flex-shrink:0;overflow:hidden}
.f-body{flex:1;min-width:0;display:flex;flex-direction:column;gap:1px}
.f-name{font-size:13.5px;font-weight:600;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.f-meta{font-family:var(--mono);font-size:10.5px;color:var(--ink3);overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.f-dl{width:17px;height:17px;color:var(--accent-text)}

/* ===== 通知 / 上传进度 ===== */
.notices{position:fixed;top:calc(64px + env(safe-area-inset-top,0px));left:50%;transform:translateX(-50%);z-index:200;width:min(400px,92vw);display:flex;flex-direction:column;gap:8px;pointer-events:none}
.tray{display:flex;flex-direction:column;gap:6px;background:var(--surface);border:1px solid var(--line2);border-radius:13px;padding:10px 12px;box-shadow:var(--shadow);pointer-events:auto;animation:fadeDown .25s ease-out both}
.up-item{display:flex;flex-direction:column;gap:5px}
.up-row{display:flex;align-items:center;gap:8px;font-size:12.5px}
.up-row .ic{width:14px;height:14px;color:var(--accent-text)}
.up-name{flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;font-weight:600}
.up-pct{font-family:var(--mono);font-size:11px;color:var(--ink3)}
.up-item.done .up-pct{color:var(--green)}
.up-item.done .ic{color:var(--green)}
.up-item.fail .up-pct{color:var(--red)}
.up-item.fail .ic{color:var(--red)}
.up-bar{height:4px;border-radius:4px;background:var(--surface2);overflow:hidden}
.up-fill{height:100%;width:0;border-radius:4px;background:linear-gradient(90deg,var(--accent2),var(--accent));transition:width .15s}
.up-item.done .up-fill{background:var(--green)}
.up-item.fail .up-fill{background:var(--red)}
.toast{display:flex;align-items:center;gap:9px;background:var(--surface);border:1px solid var(--line2);border-radius:12px;padding:10px 14px;box-shadow:var(--shadow);font-size:13px;font-weight:500;pointer-events:auto;animation:fadeDown .25s ease-out both}
.toast .ic{width:16px;height:16px}
.toast.ok .ic{color:var(--green)}
.toast.err .ic{color:var(--red)}
.toast.info .ic{color:var(--accent-text)}
.toast.out{opacity:0;transform:translateY(-8px);transition:all .2s}

/* ===== 昵称弹窗 ===== */
.modal{position:fixed;inset:0;z-index:300;display:flex;align-items:center;justify-content:center;padding:20px}
.modal-scrim{position:absolute;inset:0;background:rgba(4,20,28,.5);backdrop-filter:blur(3px)}
.modal-card{position:relative;width:min(360px,100%);background:var(--surface);border:1px solid var(--line2);border-radius:16px;padding:20px;box-shadow:var(--shadow);animation:popIn .2s ease-out both}
.modal-title{font-size:16px;font-weight:700;margin-bottom:14px}
#nickInput{width:100%;padding:11px 14px;border-radius:11px;border:1.5px solid var(--line);background:var(--surface2);color:var(--ink);font-family:inherit;font-size:16px;outline:none}
#nickInput:focus{border-color:var(--accent);box-shadow:0 0 0 3px rgba(8,145,178,.15)}
.modal-actions{display:flex;gap:8px;margin-top:16px;justify-content:flex-end}
.btn{padding:9px 18px;border-radius:10px;font-size:14px;font-weight:600;transition:all .15s}
.btn.ghost{color:var(--ink2);border:1px solid var(--line)}
.btn.ghost:hover{border-color:var(--line2)}
.btn.primary{background:linear-gradient(135deg,var(--accent2),var(--accent));color:var(--accent-ink);box-shadow:0 3px 10px rgba(8,145,178,.3)}
.btn:active{transform:scale(.96)}

/* ===== 拖放遮罩 ===== */
.drop-overlay{position:fixed;inset:0;z-index:400;display:none;align-items:center;justify-content:center;background:rgba(4,20,28,.55);backdrop-filter:blur(4px);pointer-events:none}
.drop-overlay.show{display:flex}
.drop-box{display:flex;flex-direction:column;align-items:center;gap:8px;padding:44px 60px;border-radius:20px;border:2px dashed var(--accent2);color:#e8fbff;background:rgba(8,145,178,.15);animation:popIn .15s ease-out both}
.drop-box .ic{width:40px;height:40px}
.drop-box b{font-size:17px}
.drop-box span{font-size:12.5px;opacity:.8}

/* ===== 安装应用 ===== */
.install-wrap{margin-top:14px;padding-top:14px;border-top:1px dashed var(--line2)}
.install-btn{width:100%;display:flex;align-items:center;justify-content:center;gap:8px;padding:11px;border-radius:12px;background:linear-gradient(135deg,var(--accent2),var(--accent));color:var(--accent-ink);font-size:14px;font-weight:600;box-shadow:0 3px 12px rgba(8,145,178,.3);transition:all .15s;margin-bottom:9px}
.install-btn:hover{transform:translateY(-1px);box-shadow:0 5px 16px rgba(8,145,178,.45)}
.install-btn:active{transform:scale(.97)}
.install-btn .ic{width:17px;height:17px}
.install-note{display:flex;gap:7px;align-items:flex-start;font-size:12px;color:var(--ink2);line-height:1.6}
.install-note .ic{width:14px;height:14px;margin-top:2px;color:var(--accent-text)}
.install-note.ok .ic{color:var(--green)}
.guide-link{display:flex;align-items:center;gap:6px;margin-top:9px;font-size:12px;font-weight:600;color:var(--accent-text);transition:opacity .15s}
.guide-link:hover{opacity:.75}
.guide-link .ic{width:14px;height:14px}
.head-install{display:flex;align-items:center;gap:6px;padding:6px 12px;border-radius:999px;background:linear-gradient(135deg,var(--accent2),var(--accent));color:var(--accent-ink);font-size:12.5px;font-weight:600;box-shadow:0 2px 8px rgba(8,145,178,.3);transition:all .15s;flex-shrink:0}
.head-install:hover{transform:translateY(-1px)}
.head-install:active{transform:scale(.95)}
.head-install .ic{width:15px;height:15px}
#guideModal .modal-card{width:min(460px,100%);max-height:min(86vh,720px);overflow-y:auto}
.guide-head{display:flex;align-items:center;gap:10px;margin-bottom:8px}
.guide-platform{margin-left:auto;font-family:var(--mono);font-size:10.5px;letter-spacing:.08em;color:var(--accent-text);background:var(--surface2);border:1px solid var(--line);padding:3px 9px;border-radius:999px;white-space:nowrap}
.guide-env{font-family:var(--mono);font-size:10.5px;color:var(--ink3);margin-bottom:14px;display:flex;flex-wrap:wrap;gap:4px 12px}
.guide-env b{color:var(--ink2);font-weight:600}
.guide-steps{display:flex;flex-direction:column;gap:11px;margin-bottom:14px}
.gstep{display:flex;gap:10px;align-items:flex-start}
.gnum{width:22px;height:22px;border-radius:50%;background:linear-gradient(135deg,var(--self1),var(--self2));color:var(--self-ink);font-family:var(--mono);font-size:11px;font-weight:700;display:flex;align-items:center;justify-content:center;flex-shrink:0;margin-top:1px}
.gstep .ic{width:16px;height:16px;color:var(--accent-text);margin-top:3px}
.gtext{font-size:13.5px;color:var(--ink);line-height:1.55}
.guide-note{display:flex;gap:8px;align-items:flex-start;background:var(--surface2);border:1px solid var(--line);border-radius:11px;padding:10px 12px;font-size:12.5px;color:var(--ink2);line-height:1.6;margin-bottom:14px}
.guide-note .ic{width:15px;height:15px;margin-top:2px;color:var(--amber);flex-shrink:0}
.guide-note.ok .ic{color:var(--green)}
.guide-actions{display:flex;gap:8px;flex-wrap:wrap}
.guide-actions .btn{flex:1;display:flex;align-items:center;justify-content:center;gap:7px;white-space:nowrap}
.guide-actions .btn .ic{width:15px;height:15px}

/* ===== 动画 ===== */
@keyframes fadeDown{from{opacity:0;transform:translateY(-8px)}to{opacity:1;transform:translateY(0)}}
@keyframes fadeUp{from{opacity:0;transform:translateY(8px)}to{opacity:1;transform:translateY(0)}}
@keyframes msgIn{from{opacity:0;transform:translateY(6px)}to{opacity:1;transform:translateY(0)}}
@keyframes popIn{from{opacity:0;transform:scale(.94)}to{opacity:1;transform:scale(1)}}
@keyframes pulse{0%{box-shadow:0 0 0 0 rgba(16,185,129,.45)}70%{box-shadow:0 0 0 6px rgba(16,185,129,0)}100%{box-shadow:0 0 0 0 rgba(16,185,129,0)}}
@media (prefers-reduced-motion: reduce){*{animation:none !important;transition:none !important}}

/* ===== 移动端 ===== */
@media (max-width:860px){
  .tabs{display:flex}
  .body{display:block;position:relative}
  .side{display:contents}
  .view{display:none;height:100%}
  .view.active{display:flex}
  .side-sec{background:var(--surface);border-left:none;overflow-y:auto}
  #view-connect{align-items:center;text-align:center;padding:24px 20px}
  #view-connect .sec-label{align-self:flex-start}
  #view-connect .qr-card{width:min(220px,64vw)}
  #view-connect .addr-row{width:100%;max-width:340px}
  #view-connect .hint{max-width:300px}
  #view-connect .install-wrap{width:100%;max-width:340px;text-align:left}
  #view-files{min-height:0;padding:14px 14px calc(14px + env(safe-area-inset-bottom,0px))}
  .composer-hint{display:none}
  .notices{top:calc(106px + env(safe-area-inset-top,0px))}
  .msg{max-width:86%}
  .chat-scroll{padding:14px 12px}
  header{padding:8px 12px;padding-top:calc(8px + env(safe-area-inset-top,0px))}
  .brand-t b{font-size:14px}
  .nick-chip{max-width:120px}
  .head-install span{display:none}
  .head-install{padding:6px 9px}
  .status-pill{padding:5px 8px}
  #statusText{display:none}
  .status-pill{gap:0}
}
</style>
</head>
<body>
<svg style="display:none" xmlns="http://www.w3.org/2000/svg">
  <symbol id="i-wave" viewBox="0 0 24 24"><circle cx="12" cy="12" r="2" fill="currentColor" stroke="none"/><path d="M7.5 7.5a6.4 6.4 0 0 0 0 9M16.5 7.5a6.4 6.4 0 0 1 0 9M4.6 4.6a10.5 10.5 0 0 0 0 14.8M19.4 4.6a10.5 10.5 0 0 1 0 14.8"/></symbol>
  <symbol id="i-chat" viewBox="0 0 24 24"><path d="M21 11.5a8.5 8.5 0 0 1-8.5 8.5H4l2.2-2.9A8.5 8.5 0 1 1 21 11.5z"/></symbol>
  <symbol id="i-folder" viewBox="0 0 24 24"><path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/></symbol>
  <symbol id="i-qr" viewBox="0 0 24 24"><rect x="3" y="3" width="7" height="7" rx="1"/><rect x="14" y="3" width="7" height="7" rx="1"/><rect x="3" y="14" width="7" height="7" rx="1"/><path d="M14 14h3v3h-3zM20 14v.01M14 20v.01M17.5 17.5H21V21h-3.5z"/></symbol>
  <symbol id="i-send" viewBox="0 0 24 24"><path d="M22 2 11 13M22 2 15 22l-4-9-9-4z"/></symbol>
  <symbol id="i-clip" viewBox="0 0 24 24"><path d="M21.4 11.05l-9.19 9.19a6 6 0 0 1-8.49-8.49l9.19-9.19a4 4 0 0 1 5.66 5.66l-9.2 9.19a2 2 0 0 1-2.83-2.83l8.49-8.48"/></symbol>
  <symbol id="i-down" viewBox="0 0 24 24"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4M7 10l5 5 5-5M12 15V3"/></symbol>
  <symbol id="i-copy" viewBox="0 0 24 24"><rect x="9" y="9" width="12" height="12" rx="2"/><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/></symbol>
  <symbol id="i-edit" viewBox="0 0 24 24"><path d="M17 3a2.8 2.8 0 1 1 4 4L7.5 20.5 2 22l1.5-5.5z"/></symbol>
  <symbol id="i-check" viewBox="0 0 24 24"><path d="M20 6 9 17l-5-5"/></symbol>
  <symbol id="i-x" viewBox="0 0 24 24"><path d="M18 6 6 18M6 6l12 12"/></symbol>
  <symbol id="i-arr" viewBox="0 0 24 24"><path d="M12 5v14M5 12l7 7 7-7"/></symbol>
  <symbol id="i-info" viewBox="0 0 24 24"><circle cx="12" cy="12" r="10"/><path d="M12 16v-4M12 8h.01"/></symbol>
  <symbol id="i-install" viewBox="0 0 24 24"><rect x="5" y="2" width="14" height="20" rx="2"/><path d="M12 6v8m0 0 3-3m-3 3-3-3"/></symbol>
  <symbol id="i-share" viewBox="0 0 24 24"><path d="M12 3v12M8 7l4-4 4 4"/><path d="M5 12v7a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2v-7"/></symbol>
</svg>

<div class="app">
  <header>
    <div class="brand">
      <div class="logo"><svg class="ic"><use href="#i-wave"/></svg></div>
      <div class="brand-t"><b>局域网互传</b><span class="mono-tag">LAN LINK · PORT {MY_PORT}</span></div>
    </div>
    <div class="head-right">
      <div class="status-pill"><span class="dot retry" id="statusDot"></span><span id="statusText">连接中…</span></div>
      <button class="head-install" id="installEntry" onclick="openGuide()" title="安装到设备"><svg class="ic"><use href="#i-install"/></svg><span>安装</span></button>
      <button class="nick-chip" onclick="openNick()" title="修改昵称"><span class="avatar" id="avatar"></span><span id="nickLabel"></span><svg class="ic"><use href="#i-edit"/></svg></button>
    </div>
  </header>

  <nav class="tabs">
    <button class="tab active" data-view="view-chat" onclick="switchView('view-chat',this)"><svg class="ic"><use href="#i-chat"/></svg>聊天</button>
    <button class="tab" data-view="view-files" onclick="switchView('view-files',this)"><svg class="ic"><use href="#i-folder"/></svg>文件<span class="badge" id="filesBadge" hidden>0</span></button>
    <button class="tab" data-view="view-connect" onclick="switchView('view-connect',this)"><svg class="ic"><use href="#i-qr"/></svg>连接</button>
  </nav>

  <div class="body">
    <main class="view chat-view active" id="view-chat">
      <div class="chat-main">
        <div class="chat-scroll" id="chatScroll">
          <div class="empty" id="chatEmpty"><svg class="ic"><use href="#i-wave"/></svg><b>还没有消息</b><span>发条消息，或直接把文件拖进来</span></div>
        </div>
        <button class="new-pill" id="newPill" hidden onclick="scrollBottom(true)"><svg class="ic"><use href="#i-arr"/></svg>新消息</button>
      </div>
      <div class="composer">
        <div class="composer-row">
          <button class="icon-btn attach" onclick="pickFiles()" title="发送文件"><svg class="ic"><use href="#i-clip"/></svg></button>
          <textarea id="msgInput" rows="1" placeholder="输入消息…"></textarea>
          <button class="send-btn" id="sendBtn" onclick="sendMsg()" disabled title="发送"><svg class="ic"><use href="#i-send"/></svg></button>
        </div>
        <div class="composer-hint mono" id="composerHint">Enter 发送 · Shift+Enter 换行 · 支持拖入 / 粘贴文件</div>
      </div>
    </main>

    <aside class="side">
      <section class="view side-sec" id="view-connect">
        <div class="sec-label"><span class="tick"></span>扫码加入 · SCAN TO JOIN</div>
        <div class="qr-wrap"><div class="qr-card">{QR_SVG}</div></div>
        <div class="addr-row"><span class="addr" id="addrText">{MY_IP}:{MY_PORT}</span><button class="icon-btn" onclick="copyAddr()" title="复制地址"><svg class="ic"><use href="#i-copy"/></svg></button></div>
        <p class="hint">手机与电脑连接同一 WiFi，扫码或输入地址即可加入互传。</p>
        <div class="conn-line"><span class="dot retry" id="connDot"></span><span id="connText">连接中…</span></div>
        <div class="install-wrap">
          <div class="sec-label"><span class="tick"></span>安装应用 · GET THE APP</div>
          <button class="install-btn" id="installBtn" onclick="doInstall()" hidden><svg class="ic"><use href="#i-install"/></svg><span>安装到桌面</span></button>
          <div class="install-note" id="installNote"><svg class="ic"><use href="#i-info"/></svg><span></span></div>
          <button class="guide-link" id="guideLink" onclick="openGuide()"><svg class="ic"><use href="#i-info"/></svg>查看各设备安装指南</button>
        </div>
      </section>

      <section class="view side-sec" id="view-files">
        <div class="sec-label"><span class="tick"></span>文件中转 · FILES<span class="count" id="filesCount">0 个</span></div>
        <button class="dropzone" onclick="pickFiles()">
          <svg class="ic dz-ic"><use href="#i-clip"/></svg>
          <span class="dz-t">选择或拖入文件</span>
          <span class="dz-s">发送后所有在线设备均可下载</span>
        </button>
        <div class="file-list" id="fileList">
          <div class="empty" id="filesEmpty"><svg class="ic"><use href="#i-folder"/></svg><b>暂无文件</b><span>上传的文件会实时出现在所有设备上</span></div>
        </div>
      </section>
    </aside>
  </div>
</div>

<input type="file" id="fileInput" multiple hidden>

<div class="notices">
  <div class="tray" id="tray" hidden></div>
  <div id="toasts"></div>
</div>

<div class="modal" id="nickModal" hidden>
  <div class="modal-scrim" onclick="closeNick()"></div>
  <div class="modal-card">
    <div class="modal-title">设置昵称</div>
    <input type="text" id="nickInput" maxlength="16" placeholder="输入你的昵称…">
    <div class="modal-actions">
      <button class="btn ghost" onclick="closeNick()">取消</button>
      <button class="btn primary" onclick="saveNick()">保存</button>
    </div>
  </div>
</div>

<div class="modal" id="guideModal" hidden>
  <div class="modal-scrim" onclick="closeGuide()"></div>
  <div class="modal-card">
    <div class="guide-head">
      <div class="modal-title" style="margin-bottom:0">安装到设备</div>
      <span class="guide-platform" id="guidePlatform"></span>
    </div>
    <div class="guide-env" id="guideEnv"></div>
    <div class="guide-note" id="guideNote" hidden><svg class="ic"><use href="#i-info"/></svg><span></span></div>
    <div class="guide-steps" id="guideSteps"></div>
    <div class="guide-actions">
      <button class="btn primary" id="guideInstallBtn" onclick="doInstall()" hidden><svg class="ic"><use href="#i-install"/></svg>立即安装</button>
      <button class="btn ghost" onclick="copyAddr()"><svg class="ic"><use href="#i-copy"/></svg>复制地址</button>
      <button class="btn ghost" onclick="closeGuide()">关闭</button>
    </div>
  </div>
</div>

<div class="drop-overlay" id="dropOverlay">
  <div class="drop-box"><svg class="ic"><use href="#i-down"/></svg><b>松开以发送文件</b><span>文件将发送到所有在线设备</span></div>
</div>

<script>
const $ = id => document.getElementById(id);
const isCoarse = matchMedia('(pointer: coarse)').matches;
let ws = null, reconnectTimer = null, hadConnected = false;
let lastSender = null, lastTs = 0, fileCount = 0, dragDepth = 0;

/* ----- 昵称 ----- */
function getNick(){ return localStorage.getItem('chatNick') || '{INIT_NICK}'; }
function refreshNick(){
  const n = getNick();
  $('nickLabel').textContent = n;
  $('avatar').textContent = n.charAt(0).toUpperCase();
}
function openNick(){ $('nickInput').value = getNick(); $('nickModal').hidden = false; $('nickInput').focus(); $('nickInput').select(); }
function closeNick(){ $('nickModal').hidden = true; }
function saveNick(){
  const name = $('nickInput').value.trim();
  if (!name){ toast('昵称不能为空', 'err'); return; }
  localStorage.setItem('chatNick', name);
  refreshNick(); closeNick(); toast('昵称已更新', 'ok');
}

/* ----- 视图切换（移动端） ----- */
function switchView(id, btn){
  document.querySelectorAll('.view').forEach(v => v.classList.toggle('active', v.id === id));
  document.querySelectorAll('.tab').forEach(t => t.classList.toggle('active', t === btn));
  if (id === 'view-chat') scrollBottom(false);
}

/* ----- 连接状态 ----- */
function setStatus(state){
  const map = { on:['on','已连接'], retry:['retry','重连中…'], off:['off','连接断开'], init:['retry','连接中…'] };
  const [cls, text] = map[state];
  $('statusDot').className = 'dot ' + cls;
  $('connDot').className = 'dot ' + cls;
  $('statusText').textContent = text;
  $('connText').textContent = state === 'on' ? '实时同步中 · 所有设备可见' : text;
}

/* ----- WebSocket ----- */
function connect(){
  setStatus(hadConnected ? 'retry' : 'init');
  ws = new WebSocket((location.protocol === 'https:' ? 'wss://' : 'ws://') + location.host + '/ws');
  ws.onopen = () => {
    setStatus('on');
    if (hadConnected) sysLine('连接已恢复');
    hadConnected = true;
    loadHistory();
  };
  ws.onmessage = e => {
    const msg = JSON.parse(e.data);
    if (msg.type === 'chat') showMsg(msg.data.text, msg.data.sender, msg.data.timestamp, true);
    else if (msg.type === 'file') addFileToList(msg.data);
  };
  ws.onclose = () => {
    setStatus('retry');
    clearTimeout(reconnectTimer);
    reconnectTimer = setTimeout(connect, 2500);
  };
  ws.onerror = () => { setStatus('off'); };
}

/* ----- 聊天 ----- */
function nearBottom(){
  const s = $('chatScroll');
  return s.scrollHeight - s.scrollTop - s.clientHeight < 90;
}
function scrollBottom(smooth){
  const s = $('chatScroll');
  s.scrollTo({ top: s.scrollHeight, behavior: smooth ? 'smooth' : 'auto' });
  $('newPill').hidden = true;
}
function showMsg(text, sender, ts, live){
  const stick = nearBottom();
  const isSelf = sender === getNick();
  const grouped = sender === lastSender && ts - lastTs < 90;
  lastSender = sender; lastTs = ts;
  const div = document.createElement('div');
  div.className = 'msg' + (isSelf ? ' self' : '') + (grouped ? ' grouped' : '') + (live ? ' anim' : '');
  const meta = document.createElement('div');
  meta.className = 'meta';
  meta.textContent = sender + ' · ' + new Date(ts * 1000).toLocaleTimeString('zh-CN', { hour:'2-digit', minute:'2-digit' });
  const bubble = document.createElement('div');
  bubble.className = 'bubble';
  bubble.textContent = text;
  div.appendChild(meta); div.appendChild(bubble);
  $('chatEmpty').hidden = true;
  $('chatScroll').appendChild(div);
  if (isSelf || stick || !live) scrollBottom(false);
  else $('newPill').hidden = false;
}
function sysLine(text){
  const div = document.createElement('div');
  div.className = 'sys';
  div.textContent = text;
  lastSender = null;
  $('chatScroll').appendChild(div);
  if (nearBottom()) scrollBottom(false);
}
function sendMsg(){
  const ta = $('msgInput');
  const text = ta.value.trim();
  if (!text) return;
  if (!ws || ws.readyState !== WebSocket.OPEN){ toast('连接已断开，正在重连…', 'err'); return; }
  ws.send(JSON.stringify({ type:'chat', text:text, sender:getNick() }));
  ta.value = ''; autoGrow(); $('sendBtn').disabled = true; ta.focus();
}
function autoGrow(){
  const ta = $('msgInput');
  ta.style.height = 'auto';
  ta.style.height = Math.min(ta.scrollHeight, 160) + 'px';
}

/* ----- 历史 ----- */
async function loadHistory(){
  try {
    const r = await fetch('/api/history');
    const d = await r.json();
    const sc = $('chatScroll');
    sc.querySelectorAll('.msg,.sys').forEach(n => n.remove());
    lastSender = null; lastTs = 0;
    $('chatEmpty').hidden = d.chat.length > 0;
    d.chat.forEach(m => showMsg(m.text, m.sender, m.timestamp, false));
    $('fileList').querySelectorAll('.file-item').forEach(n => n.remove());
    fileCount = 0;
    d.files.forEach(f => addFileToList(f));
    scrollBottom(false);
  } catch (e) { console.error(e); }
}

/* ----- 文件 ----- */
function pickFiles(){ $('fileInput').click(); }
function fmtSize(b){
  if (b == null) return '';
  if (b < 1024) return b + ' B';
  if (b < 1048576) return (b / 1024).toFixed(1) + ' KB';
  if (b < 1073741824) return (b / 1048576).toFixed(1) + ' MB';
  return (b / 1073741824).toFixed(2) + ' GB';
}
function addFileToList(f){
  if (document.querySelector('[data-fid="' + f.id + '"]')) return;
  const a = document.createElement('a');
  a.className = 'file-item';
  a.dataset.fid = f.id;
  a.href = '/api/files/' + f.id;
  a.setAttribute('download', f.name);
  const parts = f.name.split('.');
  const ext = (parts.length > 1 && parts[parts.length - 1].length <= 5 ? parts[parts.length - 1] : 'FILE').toUpperCase();
  const t = new Date(f.timestamp * 1000).toLocaleString('zh-CN', { month:'2-digit', day:'2-digit', hour:'2-digit', minute:'2-digit' });
  a.innerHTML = '<span class="ext"></span><span class="f-body"><span class="f-name"></span><span class="f-meta"></span></span><svg class="ic f-dl"><use href="#i-down"/></svg>';
  a.querySelector('.ext').textContent = ext;
  a.querySelector('.f-name').textContent = f.name;
  a.querySelector('.f-name').title = f.name;
  a.querySelector('.f-meta').textContent = [fmtSize(f.size), f.sender, t].filter(Boolean).join(' · ');
  $('filesEmpty').hidden = true;
  $('fileList').insertBefore(a, $('fileList').firstChild);
  fileCount++;
  $('filesCount').textContent = fileCount + ' 个';
  $('filesBadge').textContent = fileCount;
  $('filesBadge').hidden = false;
}
function uploadFiles(list){
  const files = Array.from(list);
  if (!files.length) return;
  files.forEach(uploadOne);
}
function uploadOne(file){
  const tray = $('tray');
  tray.hidden = false;
  const item = document.createElement('div');
  item.className = 'up-item';
  item.innerHTML = '<div class="up-row"><svg class="ic"><use href="#i-clip"/></svg><span class="up-name"></span><span class="up-pct">0%</span></div><div class="up-bar"><div class="up-fill"></div></div>';
  item.querySelector('.up-name').textContent = file.name;
  item.querySelector('.up-name').title = file.name;
  tray.appendChild(item);
  const pct = item.querySelector('.up-pct'), fill = item.querySelector('.up-fill');
  const fd = new FormData();
  fd.append('files', file);
  const xhr = new XMLHttpRequest();
  xhr.open('POST', '/api/upload');
  xhr.upload.onprogress = e => {
    if (e.lengthComputable){
      const p = Math.round(e.loaded / e.total * 100);
      pct.textContent = p + '%'; fill.style.width = p + '%';
    }
  };
  const finish = ok => {
    item.classList.add(ok ? 'done' : 'fail');
    fill.style.width = '100%';
    pct.textContent = ok ? '已发送' : '失败';
    item.querySelector('use').setAttribute('href', ok ? '#i-check' : '#i-x');
    if (!ok) toast('「' + file.name + '」发送失败', 'err');
    setTimeout(() => { item.remove(); if (!tray.children.length) tray.hidden = true; }, ok ? 1600 : 4000);
  };
  xhr.onload = () => finish(xhr.status >= 200 && xhr.status < 300);
  xhr.onerror = () => finish(false);
  xhr.send(fd);
}

/* ----- 通知 ----- */
function toast(text, type){
  const icons = { ok:'#i-check', err:'#i-x', info:'#i-info' };
  const div = document.createElement('div');
  div.className = 'toast ' + (type || 'info');
  div.innerHTML = '<svg class="ic"><use href="' + icons[type || 'info'] + '"/></svg><span></span>';
  div.querySelector('span').textContent = text;
  $('toasts').appendChild(div);
  setTimeout(() => { div.classList.add('out'); setTimeout(() => div.remove(), 220); }, 2600);
}
function copyAddr(){
  const text = location.protocol + '//' + $('addrText').textContent;
  const done = () => toast('地址已复制', 'ok');
  const fallback = () => {
    const ta = document.createElement('textarea');
    ta.value = text; ta.style.position = 'fixed'; ta.style.opacity = '0';
    document.body.appendChild(ta); ta.select();
    try { document.execCommand('copy'); done(); } catch (e) { toast('复制失败，请手动复制', 'err'); }
    ta.remove();
  };
  if (navigator.clipboard && navigator.clipboard.writeText) navigator.clipboard.writeText(text).then(done, fallback);
  else fallback();
}

/* ----- 拖放 / 粘贴 ----- */
function hasFiles(e){ return e.dataTransfer && Array.from(e.dataTransfer.types).indexOf('Files') !== -1; }
window.addEventListener('dragenter', e => { if (hasFiles(e)){ dragDepth++; $('dropOverlay').classList.add('show'); } });
window.addEventListener('dragleave', e => { if (hasFiles(e)){ dragDepth = Math.max(0, dragDepth - 1); if (!dragDepth) $('dropOverlay').classList.remove('show'); } });
window.addEventListener('dragover', e => { if (hasFiles(e)) e.preventDefault(); });
window.addEventListener('drop', e => {
  if (!hasFiles(e)) return;
  e.preventDefault();
  dragDepth = 0; $('dropOverlay').classList.remove('show');
  uploadFiles(e.dataTransfer.files);
});
window.addEventListener('paste', e => {
  if (e.clipboardData && e.clipboardData.files.length){ e.preventDefault(); uploadFiles(e.clipboardData.files); }
});

/* ----- 键盘 / 视口适配 ----- */
function fitHeight(){
  const h = window.visualViewport ? window.visualViewport.height : window.innerHeight;
  document.documentElement.style.setProperty('--app-h', h + 'px');
}
if (window.visualViewport) window.visualViewport.addEventListener('resize', () => { fitHeight(); if (nearBottom()) scrollBottom(false); });
window.addEventListener('resize', fitHeight);

/* ----- PWA 安装 ----- */
let deferredPrompt = null;
const isStandalone = matchMedia('(display-mode: standalone)').matches || navigator.standalone === true;
const isIOS = /iphone|ipad|ipod/i.test(navigator.userAgent) || (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1);
const isAndroid = /android/i.test(navigator.userAgent);
function platformLabel(){
  if (isStandalone) return '已安装';
  if (isIOS) return 'iOS';
  if (isAndroid) return 'Android';
  if (/mac/i.test(navigator.platform)) return 'macOS';
  if (/win/i.test(navigator.platform)) return 'Windows';
  return '桌面';
}
function refreshInstall(){
  const btn = $('installBtn'), note = $('installNote');
  const span = note.querySelector('span'), use = note.querySelector('use');
  note.classList.remove('ok');
  $('installEntry').hidden = isStandalone;
  $('guideLink').hidden = isStandalone;
  if (isStandalone){
    btn.hidden = true;
    use.setAttribute('href', '#i-check'); note.classList.add('ok');
    span.textContent = '正在以应用模式运行，无需浏览器标签。';
  } else if (deferredPrompt){
    btn.hidden = false;
    use.setAttribute('href', '#i-install');
    span.textContent = '安装后从桌面直接打开，独立窗口运行。';
  } else {
    btn.hidden = true;
    use.setAttribute('href', '#i-info');
    if (isIOS) span.textContent = 'iPhone / iPad：点浏览器「分享」→「添加到主屏幕」，即可像 App 一样全屏使用。';
    else if (!window.isSecureContext) span.textContent = '当前为局域网 HTTP 访问，此浏览器暂不支持安装。点下方指南查看各设备的安装办法。';
    else span.textContent = '也可在浏览器菜单中选择「安装局域网互传」或「添加到主屏幕」。';
  }
}
function buildGuide(){
  const label = platformLabel();
  const secure = window.isSecureContext;
  $('guidePlatform').textContent = label;
  $('guideEnv').innerHTML = '<span>设备 <b>' + label + '</b></span><span>协议 <b>' + location.protocol.replace(':', '') + '</b></span><span>安全上下文 <b>' + (secure ? '是' : '否') + '</b></span>';
  const steps = [];
  let note = '', noteOk = false;
  if (isStandalone){
    note = '当前已以应用模式运行，无需再次安装。'; noteOk = true;
  } else if (isIOS){
    steps.push(['#i-qr', '用 Safari 打开本页（扫码或输入地址）。']);
    steps.push(['#i-share', '点底部「分享」按钮（方框 + 向上箭头）。']);
    steps.push(['#i-install', '选择「添加到主屏幕」，再点「添加」。']);
    steps.push(['#i-check', '主屏幕出现图标，点击即全屏运行。']);
    note = 'iPhone / iPad 不受 HTTP 限制，按上面步骤即可全屏使用。'; noteOk = true;
  } else if (isAndroid){
    if (secure){
      steps.push(['#i-qr', '用 Chrome 打开本页。']);
      steps.push(['#i-install', '点右上「⋮」菜单 →「安装应用」/「添加到主屏幕」。']);
      steps.push(['#i-check', '确认安装，桌面出现图标，独立窗口运行。']);
    } else {
      note = '安卓通过局域网 HTTP 访问时，浏览器安全策略不允许安装为应用。可先用下面的办法，或请主机启用 HTTPS 后重新扫码安装。';
      steps.push(['#i-install', 'Chrome「⋮」→「添加到主屏幕」可创建快捷方式（仍在浏览器中打开）。']);
      steps.push(['#i-chat', '或直接用浏览器版，聊天 / 传文件功能完全相同。']);
      steps.push(['#i-info', '主机启用 HTTPS 后，安卓即可正常安装为应用。']);
    }
  } else {
    if (secure){
      steps.push(['#i-install', '点下方「立即安装」，或浏览器地址栏右侧的安装图标。']);
      steps.push(['#i-check', '在弹窗中确认「安装」。']);
      steps.push(['#i-wave', '应用出现在桌面 / 开始菜单 / 启动台，独立窗口运行。']);
      if (!deferredPrompt) note = '若「立即安装」未出现：Chrome / Edge 菜单 →「应用」→「安装此站点为应用」。';
    } else {
      note = '当前通过局域网 HTTP 打开，此浏览器禁止安装。请在运行服务的电脑上用 127.0.0.1 打开本页安装，或直接用浏览器版。';
      steps.push(['#i-chat', '直接用浏览器版，功能完全相同。']);
      steps.push(['#i-info', '在主机本机用 http://127.0.0.1:端口 打开，即可一键安装桌面版。']);
    }
  }
  $('guideSteps').innerHTML = steps.map((s, i) => '<div class="gstep"><span class="gnum">' + (i + 1) + '</span><svg class="ic"><use href="' + s[0] + '"/></svg><span class="gtext">' + s[1] + '</span></div>').join('');
  const gn = $('guideNote');
  gn.hidden = !note;
  gn.classList.toggle('ok', noteOk);
  gn.querySelector('use').setAttribute('href', noteOk ? '#i-check' : '#i-info');
  gn.querySelector('span').textContent = note;
  $('guideInstallBtn').hidden = !(deferredPrompt && !isStandalone && !isIOS);
}
function openGuide(){ buildGuide(); $('guideModal').hidden = false; }
function closeGuide(){ $('guideModal').hidden = true; }
window.addEventListener('beforeinstallprompt', e => { e.preventDefault(); deferredPrompt = e; refreshInstall(); if (!$('guideModal').hidden) buildGuide(); });
window.addEventListener('appinstalled', () => { deferredPrompt = null; refreshInstall(); toast('应用已安装', 'ok'); if (!$('guideModal').hidden) buildGuide(); });
async function doInstall(){
  if (!deferredPrompt) return;
  deferredPrompt.prompt();
  const choice = await deferredPrompt.userChoice;
  if (choice && choice.outcome === 'accepted') toast('正在安装…', 'info');
  deferredPrompt = null; refreshInstall();
  if (!$('guideModal').hidden) buildGuide();
}
if ('serviceWorker' in navigator && window.isSecureContext){
  navigator.serviceWorker.register('/sw.js').catch(() => {});
}

/* ----- 初始化 ----- */
document.addEventListener('DOMContentLoaded', () => {
  refreshNick();
  fitHeight();
  const ta = $('msgInput');
  ta.addEventListener('input', () => { autoGrow(); $('sendBtn').disabled = !ta.value.trim(); });
  ta.addEventListener('keydown', e => {
    if (e.key === 'Enter' && !e.shiftKey && !isCoarse){ e.preventDefault(); sendMsg(); }
  });
  $('nickInput').addEventListener('keydown', e => { if (e.key === 'Enter') saveNick(); if (e.key === 'Escape') closeNick(); });
  document.addEventListener('keydown', e => { if (e.key === 'Escape') closeGuide(); });
  $('fileInput').addEventListener('change', () => { uploadFiles($('fileInput').files); $('fileInput').value = ''; });
  $('chatScroll').addEventListener('scroll', () => { if (nearBottom()) $('newPill').hidden = true; });
  if (isCoarse) $('composerHint').hidden = true;
  refreshInstall();
  connect();
});
</script>
</body>
</html>""".replace("{MY_IP}", MY_IP).replace("{MY_PORT}", str(MY_PORT)).replace("{QR_SVG}", get_qr_svg("http://" + MY_IP + ":" + str(MY_PORT))).replace("{INIT_NICK}", init_nick)

if __name__ == "__main__":
    import sys
    # Fix for frozen exe with no console (--noconsole)
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w")
    preferred = MY_PORT
    MY_PORT = pick_port(preferred)
    if MY_PORT != preferred:
        print(f"[!] 端口 {preferred} 已被占用（可能有旧实例在运行），本次改用 {MY_PORT}")
        print(f"[!] 若占用者是旧版程序，建议先退出它再启动，以使用默认端口 {preferred}（防火墙通常已放行）。")
    uvicorn.run(app, host="0.0.0.0", port=MY_PORT, log_level="warning", access_log=False, ws_ping_interval=None, ws_ping_timeout=None)