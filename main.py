""" 局域网互传助手 - 简化版 (手机浏览器直连) 运行: python main.py """
import socket, json, time, uuid, webbrowser, threading
from fastapi import FastAPI, UploadFile, WebSocket, WebSocketDisconnect, Request, HTTPException
from fastapi.responses import HTMLResponse, FileResponse
from fastapi.middleware.cors import CORSMiddleware
import uvicorn
import qrcode, qrcode.image.svg


#== == == == == == == == = 配置区 == == == == == == == == =
MY_PORT = 8080
CHAT_HISTORY = []  # 聊天记录 [{sender, text, timestamp}]
RECEIVED_FILES = {} # 接收的文件 {id: {path, name, sender, timestamp}}
WS_CLIENTS = set() # WebSocket 客户端集合
MY_IP = "127.0.0.1"

import random
NICKNAMES_POOL = ["??", "??", "??", "??", "??", "??", "??", "??", "??", "??", "??", "??", "??", "??", "??", "??", "??", "??", "??", "??", "??", "??", "??", "??", "??", "??", "??", "??", "??", "??"]

def generate_nickname():
    return random.choice(NICKNAMES_POOL) + str(random.randint(10, 99))


#== == == == == == == == = 网络工具 == == == == == == == == =

def get_local_ip():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("8.8.8.8", 80))
        return s.getsockname()[0]
    except:
        return "127.0.0.1"
    finally:
        s.close()

# == == == == == == == == = FastAPI 服务 == == == == == == == == =
app = FastAPI(title="局域网互传")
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


def register_firewall_rule():
    """Add Windows Firewall rule so other LAN devices can connect"""
    import subprocess
    rule_name = "LocalHostChat Server"
    # Port-based rule (not program-path-based), survives exe moves/rebuilds
    cmd = f'New-NetFirewallRule -DisplayName "{rule_name}" -Direction Inbound -Protocol TCP -LocalPort {MY_PORT} -Action Allow -ErrorAction SilentlyContinue'
    result = subprocess.run(["powershell", "-Command", cmd], capture_output=True, text=True)
    if result.returncode == 0:
        check = subprocess.run(["powershell", "-Command", f'Get-NetFirewallRule -DisplayName "{rule_name}" -ErrorAction SilentlyContinue | Select-Object -ExpandProperty DisplayName'], capture_output=True, text=True)
        if rule_name in check.stdout:
            print(f"[FW] Firewall rule active for port {MY_PORT}")
    else:
        # Common on first run without admin - rule may need manual setup
        # Pre-created rule during build already covers the user
        pass

@app.on_event("startup")
def startup():
    global MY_IP
    register_firewall_rule()
    MY_IP = get_local_ip()

    def open_browser():
        import time as _t
        _t.sleep(1.5)
        webbrowser.open(f"http://127.0.0.1:{MY_PORT}")

    threading.Thread(target=open_browser, daemon=True).start()

    print(f"[OK] 服务已启动 | 本机IP: {MY_IP} | 端口: {MY_PORT}")
    print("? 手机/电脑浏览器访问: http://{}:{}".format(MY_IP, MY_PORT))
    print("? 提示：所有设备访问同一个地址即可互相通信")


#路由
@app.get("/", response_class=HTMLResponse)
def index(): return generate_html()


@app.get("/api/history")
def get_history(): return {
    "chat": CHAT_HISTORY[-100:],  # 最近100条消息
    "files": list(RECEIVED_FILES.values())[-20:] # 最近20个文件
    }

@app.post("/api/upload")
async def upload(file: UploadFile, request: Request):
    fid = uuid.uuid4().hex[:8]
    path = f"received_{fid}_{file.filename}"
    with open(path, "wb") as f:
        f.write(await file.read())

    # 获取客户端 IP
    client_ip = request.client.host if request.client else "unknown"

    file_info = {
        "id": fid,
        "name": file.filename,
        "path": path,
        "sender": client_ip,
        "timestamp": time.time()
    }
    RECEIVED_FILES[fid] = file_info

    # 广播文件通知
    notification = {
        "type": "file",
        "data": file_info
    }
    await broadcast_to_all(notification)

    return {"file_id": fid, "name": file.filename}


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
<html>
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<title>局域网互传</title>
<style>
* { margin: 0; padding: 0; box-sizing: border-box; -webkit-tap-highlight-color: transparent; }
body { font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif; background: #f0f2f5; padding: 12px; padding-top: env(safe-area-inset-top, 12px); padding-bottom: env(safe-area-inset-bottom, 12px); max-width: 600px; margin: 0 auto; min-height: 100dvh; }
.box { background: #fff; border-radius: 14px; padding: 14px; margin-bottom: 12px; box-shadow: 0 1px 3px rgba(0,0,0,0.06); }
h2 { font-size: 16px; margin-bottom: 10px; color: #1a1a1a; }
button { padding: 12px 16px; border: none; border-radius: 10px; background: #007aff; color: #fff; cursor: pointer; font-size: 15px; font-weight: 500; width: 100%; -webkit-user-select: none; user-select: none; }
button:active { opacity: .7; }
input[type="text"] { padding: 12px; border: 1.5px solid #e5e5ea; border-radius: 10px; width: 100%; font-size: 16px; outline: none; }
input[type="text"]:focus { border-color: #007aff; }
input[type="file"] { width: 100%; padding: 10px; border: 1.5px dashed #d1d1d6; border-radius: 10px; margin-bottom: 8px; font-size: 14px; background: #f8f9fa; }
#chatBox { height: 40vh; min-height: 180px; max-height: 380px; overflow-y: auto; background: #f8f9fa; padding: 10px; border-radius: 10px; margin-bottom: 10px; -webkit-overflow-scrolling: touch; }
.msg { padding: 8px 12px; margin: 5px 0; border-radius: 12px; background: #e9ecef; word-break: break-word; max-width: 85%; line-height: 1.45; font-size: 15px; }
.msg-header { font-size: 11px; color: #8e8e93; margin-bottom: 3px; }
.self { background: #007aff; color: #fff; margin-left: auto; border-bottom-right-radius: 4px; }
.self .msg-header { color: rgba(255,255,255,.7); }
.file-item { padding: 10px; margin: 6px 0; background: #f8f9fa; border-radius: 10px; border: 1px solid #efefef; font-size: 14px; }
.file-item a { color: #007aff; text-decoration: none; font-weight: 500; display: block; }
.info { font-size: 13px; color: #8e8e93; margin-top: 3px; }
.input-group { display: flex; gap: 8px; }
.input-group input { flex: 1; min-width: 0; }
.input-group button { width: auto; padding: 12px 16px; white-space: nowrap; flex-shrink: 0; }
.qr-container { padding: 8px; background: linear-gradient(135deg, #ff0000, #ff7f00, #ffff00, #00ff00, #0000ff, #4b0082, #9400d3); border-radius: 16px; display: inline-block; }
.qr-container svg { width: 180px; height: 180px; display: block; background: #fff; border-radius: 10px; }
@media (prefers-color-scheme: dark) {
  body { background: #000; }
  .box { background: #1c1c1e; box-shadow: none; }
  h2, .info { color: #8e8e93; }
  #chatBox { background: #1c1c1e; }
  .msg { background: #2c2c2e; color: #f5f5f7; }
  .msg-header { color: #636366; }
  .self { background: #0a84ff; }
  input[type="text"] { background: #2c2c2e; border-color: #38383a; color: #f5f5f7; }
  input[type="text"]:focus { border-color: #0a84ff; }
  input[type="file"] { background: #2c2c2e; border-color: #38383a; color: #f5f5f7; }
  .file-item { background: #2c2c2e; border-color: #38383a; }
  .file-item a { color: #0a84ff; }
  button { background: #0a84ff; }
}
</style>
</head>
<body>
<div class="box">
  <h2>? 连接信息</h2>
  <div style="display:flex;justify-content:center;padding:12px 0;"><div class="qr-container">{QR_SVG}</div></div>
  <div class="info" style="margin-top:6px;">服务器: {MY_IP}:{MY_PORT}</div>
  <div class="info" id="status">⚪ 未连接</div>
</div>
<div class="box">
  <h2>⚙️ 我的昵称</h2>
  <div class="input-group">
    <input type="text" id="nickInput" placeholder="输入你的昵称..." maxlength="16">
    <button onclick="saveNick()">保存</button>
  </div>
  <div class="info" id="nickInfo">当前: {INIT_NICK}</div>
</div>
<div class="box">
  <h2>? 聊天</h2>
  <div id="chatBox"></div>
  <div class="input-group">
    <input type="text" id="msgInput" placeholder="输入消息..." onkeypress="if(event.key==='Enter') sendMsg()">
    <button onclick="sendMsg()">发送</button>
  </div>
</div>
<div class="box">
  <h2>? 文件传输</h2>
  <input type="file" id="fileInput">
  <button onclick="sendFile()">上传文件</button>
  <h3 style="margin-top:12px;margin-bottom:8px;font-size:14px;color:#333;">已接收的文件:</h3>
  <div id="fileList"></div>
</div>
<script>
let ws;
function getNick() { return localStorage.getItem("chatNick") || "{INIT_NICK}"; }
function setNick(n) { localStorage.setItem("chatNick", n); }
function saveNick() {
    const inp = document.getElementById("nickInput");
    const name = inp.value.trim();
    if (!name) { alert("昵称不能为空"); return; }
    setNick(name);
    document.getElementById("nickInfo").innerText = "当前: " + name;
    inp.value = "";
}
document.addEventListener("DOMContentLoaded", () => {
    document.getElementById("nickInfo").innerText = "当前: " + getNick();
});
const serverUrl = "ws://"+location.host+"/ws";
function connect() {
    ws = new WebSocket(serverUrl);
    ws.onopen = () => {
        document.getElementById('status').innerHTML = '? 已连接';
        loadHistory();
    };
    ws.onmessage = (event) => {
        const msg = JSON.parse(event.data);
        if (msg.type === 'chat') showMsg(msg.data.text, msg.data.sender, msg.data.timestamp);
        else if (msg.type === 'file') addFileToList(msg.data);
    };
    ws.onclose = () => {
        document.getElementById('status').innerHTML = '? 连接断开，5秒后重连...';
        setTimeout(connect, 5000);
    };
    ws.onerror = () => {
        document.getElementById('status').innerHTML = '❌ 连接错误';
    };
}
function showMsg(text, sender, timestamp) {
    const chatBox = document.getElementById('chatBox');
    const time = new Date(timestamp*1000).toLocaleTimeString();
    const isSelf = sender === getNick();
    const div = document.createElement('div');
    div.className = 'msg' + (isSelf ? ' self' : '');
    div.innerHTML = '<div class="msg-header">'+sender+' '+time+'</div><div>'+text+'</div>';
    chatBox.appendChild(div);
    chatBox.scrollTop = chatBox.scrollHeight;
}
function sendMsg() {
    const input = document.getElementById('msgInput');
    const text = input.value.trim();
    if (!text || !ws || ws.readyState !== WebSocket.OPEN) return;
    ws.send(JSON.stringify({ type:'chat', text:text, sender: getNick() }));
    input.value = '';
}
async function sendFile() {
    const fi = document.getElementById('fileInput');
    const file = fi.files[0];
    if (!file) { alert('请先选择文件'); return; }
    const fd = new FormData();
    fd.append('file', file);
    try {
        await fetch('/api/upload', { method:'POST', body:fd });
        alert('[OK] 文件上传成功: '+file.name);
        fi.value = '';
        loadHistory();
    } catch (e) { alert('❌ 上传失败: '+e.message); }
}
async function loadHistory() {
    try {
        const r = await fetch('/api/history');
        const d = await r.json();
        document.getElementById('chatBox').innerHTML = '';
        d.chat.forEach(m => showMsg(m.text, m.sender, m.timestamp));
        const fl = document.getElementById('fileList');
        fl.innerHTML = '';
        d.files.forEach(f => addFileToList(f));
    } catch (e) { console.error(e); }
}
function addFileToList(file) {
    const div = document.createElement('div');
    div.className = 'file-item';
    const t = new Date(file.timestamp*1000).toLocaleString();
    div.innerHTML = '<a href="/api/files/'+file.id+'" download="'+file.name+'">? '+file.name+'</a><div class="info">来自: '+file.sender+' | '+t+'</div>';
    document.getElementById('fileList').insertBefore(div, document.getElementById('fileList').firstChild);
}
connect();
</script>
</body>
</html>""".replace("{MY_IP}", MY_IP).replace("{MY_PORT}", str(MY_PORT)).replace("{QR_SVG}", get_qr_svg("http://" + MY_IP + ":" + str(MY_PORT))).replace("{INIT_NICK}", init_nick)

if __name__ == "__main__":
    import sys, os
    # Fix for frozen exe with no console (--noconsole)
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w")
    uvicorn.run(app, host="0.0.0.0", port=MY_PORT, log_level="warning", access_log=False, ws_ping_interval=None, ws_ping_timeout=None)
