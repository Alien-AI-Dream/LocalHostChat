# LocalHostChat — 局域网互传助手

一个轻量级的局域网文件共享 + 实时聊天工具。启动后在同一 WiFi 下的任何设备（手机/电脑）扫码即可互传文件、文字聊天。

## 功能

- **文件互传** — 任意设备上传文件，其他设备一键下载
- **实时聊天** — 基于 WebSocket 的文字聊天，支持自动昵称
- **二维码扫码即用** — 手机扫二维码直接进入，无需手动输 IP
- **自动防火墙配置** — 启动时自动添加 Windows 防火墙入站规则
- **单文件打包** — PyInstaller 打包为独立 exe，无需安装 Python
- **可安装为应用（PWA）** — 桌面一键安装为独立窗口应用，iPhone 可添加到主屏幕全屏使用

## 快速开始

### 方式一：直接运行（推荐给用户）

1. 下载最新的 `LocalHostChat.exe`
2. 双击运行，浏览器会自动打开
3. 同一局域网下的设备扫码或访问显示的地址即可加入

### 方式二：源码运行

```bash
git clone https://github.com/Alien-AI-Dream/LocalHostChat.git
cd LocalHostChat
pip install -r requirements.txt
python main.py
```

## 构建

```bash
pip install pyinstaller
pyinstaller LocalHostChat.spec
# 输出在 dist/LocalHostChat.exe
```

> 打包产物（`dist/`、`installer/LocalHostChat.exe`、`installer/LocalHostChat_Setup.bat`）不纳入 git，请通过 **GitHub Releases** 分发安装包。

## 技术栈

| 技术 | 用途 |
|------|------|
| FastAPI | HTTP/WebSocket 服务 |
| Uvicorn | ASGI 服务器 |
| PyInstaller | 打包为独立 exe |

## 项目结构

```
LocalHostChat/
├── main.py              # 主程序（FastAPI 服务 + 内嵌前端页面）
├── requirements.txt      # Python 依赖
├── LocalHostChat.spec    # PyInstaller 打包配置
├── 启动服务.bat           # 开发环境启动脚本
└── installer/
    ├── LocalHostChat_Setup.bat  # 自解压安装包
    └── post_install.ps1         # 安装后创建快捷方式的脚本
```

## 使用说明

1. 启动程序后，浏览器自动打开 `http://127.0.0.1:8080`
2. 页面显示本次服务的局域网地址和二维码
3. 其他设备（手机/电脑）在同一 WiFi 下扫码或直接访问该地址
4. 在聊天框发送文字，或点击上传按钮发送文件
5. 所有在线设备实时同步聊天记录和文件列表

### 安装为应用（PWA）

本工具是"一台主机运行服务、其他设备扫码加入"的模式，**没有传统安装包**；"安装"指把网页添加为设备上的应用。页面右上角「安装」按钮（或「连接」区「查看各设备安装指南」）会自动识别当前设备并给出对应步骤：

- **运行服务的电脑（Chrome / Edge）**：本机打开 `http://127.0.0.1:8080`，点「安装到桌面」，即可以独立窗口运行（Windows / macOS 均支持）。
- **iPhone / iPad**：Safari 打开后点「分享」→「添加到主屏幕」，像 App 一样全屏使用（不受 HTTP 限制）。
- **其他电脑 / 安卓（局域网 HTTP）**：浏览器安全策略禁止在非 HTTPS 的局域网地址安装 PWA。可直接用浏览器版（功能相同），或安卓用「添加到主屏幕」建快捷方式；如需真正安装，由主机启用 HTTPS 后重新扫码。
- **说明**：Service Worker 离线缓存仅在本机 localhost 或 HTTPS 下启用；聊天与传文件在所有环境均不受影响。

## 许可证

MIT License
