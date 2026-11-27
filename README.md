# LocalHostChat — 局域网互传助手

[![CI](https://github.com/Alien-AI-Dream/LocalHostChat/actions/workflows/ci.yml/badge.svg)](https://github.com/Alien-AI-Dream/LocalHostChat/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![Python](https://img.shields.io/badge/python-3.10%2B-blue.svg)](https://www.python.org/)

一个轻量级的局域网文件共享 + 实时聊天工具。启动后在同一 WiFi 下的任何设备（手机 / 电脑）扫码即可互传文件、文字聊天，无需安装任何客户端，也可作为 PWA 安装到桌面 / 主屏幕。

## 界面预览

| 桌面 · 浅色 | 桌面 · 深色 |
|---|---|
| ![桌面浅色](docs/screenshots/desktop-light.png) | ![桌面深色](docs/screenshots/desktop-dark.png) |

| 手机 · 聊天 | 手机 · 文件 | 手机 · 扫码连接 |
|---|---|---|
| ![手机聊天](docs/screenshots/mobile-chat.png) | ![手机文件](docs/screenshots/mobile-files.png) | ![手机连接](docs/screenshots/mobile-connect.png) |

## 功能

- **文件互传** — 任意设备上传，其他设备一键下载；支持多文件、拖拽 / 粘贴发送、上传进度与大小显示
- **实时聊天** — 基于 WebSocket 的文字聊天，自动昵称、消息分组、断线自动重连
- **二维码扫码即用** — 手机扫二维码直接进入，无需手动输 IP
- **响应式界面** — 桌面双栏工作台 / 移动标签页布局，多行自适应输入框，深浅色主题跟随系统
- **可安装为应用（PWA）** — manifest + Service Worker + 按设备的安装指南；桌面一键安装、iPhone 添加到主屏幕
- **自动防火墙配置** — Windows 启动时自动添加入站规则（其他平台自动跳过）
- **单文件打包** — PyInstaller 打包为独立 exe，无需安装 Python

## 快速开始

### 方式一：直接运行（推荐给用户）

1. 从 [Releases](https://github.com/Alien-AI-Dream/LocalHostChat/releases) 下载对应平台：
   - Windows：`LocalHostChat.exe`
   - macOS Apple Silicon：`LocalHostChat-macOS-arm64.zip`
   - macOS Intel：`LocalHostChat-macOS-x64.zip`
2. Windows 双击 exe；macOS 解压后将 `LocalHostChat.app` 拖入「应用程序」，首次打开如被 Gatekeeper 阻止，可右键选择「打开」。
3. 浏览器会自动打开；同一局域网下的设备扫码或访问显示的地址即可加入

### 方式二：源码运行

```bash
git clone https://github.com/Alien-AI-Dream/LocalHostChat.git
cd LocalHostChat
pip install -r requirements.txt
python main.py
```

> 端口被占用时会自动顺延（8080 → 8081 …）并打印提示，不会崩溃。

## 安装为应用（PWA）

本工具是"一台主机运行服务、其他设备扫码加入"的模式，**没有传统安装包**；"安装"指把网页添加为设备上的应用。页面右上角「安装」按钮（或「连接」区「查看各设备安装指南」）会自动识别当前设备并给出对应步骤：

- **运行服务的电脑（Chrome / Edge）**：本机打开 `http://127.0.0.1:8080`，点「安装到桌面」，即可以独立窗口运行（Windows / macOS 均支持）。
- **iPhone / iPad**：Safari 打开后点「分享」→「添加到主屏幕」，像 App 一样全屏使用（不受 HTTP 限制）。
- **其他电脑 / 安卓（局域网 HTTP）**：浏览器安全策略禁止在非 HTTPS 的局域网地址安装 PWA。可直接用浏览器版（功能相同），或安卓用「添加到主屏幕」建快捷方式；如需真正安装，由主机启用 HTTPS 后重新扫码。
- **说明**：Service Worker 离线缓存仅在本机 localhost 或 HTTPS 下启用；聊天与传文件在所有环境均不受影响。

## 构建与发布

```bash
pip install pyinstaller
pyinstaller LocalHostChat.spec
```

- Windows 输出：`dist/LocalHostChat.exe`
- macOS 输出：`dist/LocalHostChat.app`，可使用 `ditto -c -k --sequesterRsrc --keepParent dist/LocalHostChat.app LocalHostChat-macOS.zip` 打包

> 打包产物（`dist/`、`installer/LocalHostChat.exe`、`installer/LocalHostChat_Setup.bat`）不纳入 git，请通过 **GitHub Releases** 分发安装包。

## 安全说明

- 本工具面向**可信局域网**设计，**无身份鉴权**：同一网络内的任何设备都可读写聊天与文件。请勿暴露到公网或不可信网络。
- 上传文件仅写入专用 `received/` 目录，文件名经过 sanitization（防目录穿越），单文件默认上限 1GB，流式写盘避免内存耗尽。
- 聊天与文件名在前端以纯文本渲染，防 XSS。
- 如需跨网段 / 公网使用，请自行叠加反向代理 + HTTPS + 鉴权。

## 开发

```bash
pip install -r requirements.txt -r requirements-dev.txt
pytest -q          # 运行测试套件
```

CI（GitHub Actions）在 **Ubuntu / Windows / macOS** 三平台运行测试，并验证 Windows exe 与 macOS Apple Silicon / Intel `.app` 构建。Release 工作流会把构建产物上传到对应 GitHub Release；测试通过 `CI=1` 环境变量自动跳过防火墙与自动开浏览器步骤。

## 项目结构

```
LocalHostChat/
├── main.py                  # 主程序（FastAPI 服务 + 内嵌前端 + PWA）
├── requirements.txt         # 运行依赖
├── requirements-dev.txt     # 开发 / 测试依赖
├── LocalHostChat.spec       # PyInstaller 打包配置
├── tests/
│   └── test_app.py          # pytest 测试套件
├── .github/workflows/
│   └── ci.yml               # 三平台测试 + Windows 构建
├── docs/screenshots/        # README 界面截图
├── installer/
│   └── post_install.ps1     # 安装后创建快捷方式脚本
├── 启动服务.bat              # 开发环境启动脚本
└── LICENSE                  # MIT
```

## 技术栈

| 技术 | 用途 |
|------|------|
| FastAPI | HTTP / WebSocket 服务 |
| Uvicorn | ASGI 服务器 |
| qrcode | 连接二维码生成 |
| 原生 HTML/CSS/JS | 内嵌前端（无构建步骤） |
| Service Worker + Manifest | PWA 安装与离线缓存 |
| PyInstaller | 打包为独立 exe |
| pytest + GitHub Actions | 测试与三平台 CI |

## 许可证

[MIT](LICENSE)