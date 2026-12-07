<div align="center">

# Wisland Plus · Windows 10/11 液态毛玻璃灵动岛增强版

**基于 Python + PySide6 + Win32 / UI Automation 的低占用桌面效率中枢**

[![Platform](https://img.shields.io/badge/Platform-Windows%2010%20%2F%2011%20x64-0078D6?logo=windows11&logoColor=white)](#快速安装与运行)
[![Python](https://img.shields.io/badge/Python-3.10%2B%20%7C%20PySide6-3776AB?logo=python&logoColor=white)](#技术架构与核心工程实现)
[![Tests](https://img.shields.io/badge/Unit%20Tests-29%20Passed-10B981)](#测试与质量保障)
[![License](https://img.shields.io/badge/License-MIT-F59E0B)](LICENSE)

> 基于开源项目 [AsamiAkito/wisland](https://github.com/AsamiAkito/wisland)（MIT License）深度二次开发（修改 24 个核心文件、新增 13 个功能模块、净增 2,793 行代码与单元测试）。
>
> 配套桌面端：👉 **[ClearDesk Plus](https://github.com/knight9lin/ClearDesk-Plus)** ｜ 套装总览：👉 **[WinDesk-Suite](https://github.com/knight9lin/WinDesk-Suite)**

</div>

<p align="center"><img src="docs/desktop-showcase.jpg" width="880" alt="Wisland Plus 与 ClearDesk Plus 联用实机桌面效果：顶部液态灵动岛实时歌词"></p>
<p align="center"><em>实机桌面效果（顶部居中为 Wisland Plus 液态灵动岛，正在显示专辑封面、实时滚动歌词与频谱动效）</em></p>

<p align="center"><img src="docs/home.png" width="720" alt="Wisland Plus 展开态预览"></p>

---

## 相比原版的核心增强与工程亮点

### 1. 全屏 / 网页最大化 Z 序自动隐藏与渲染休眠
- **精准判定**：在 [wisland/services/system.py](wisland/services/system.py) 新增 `should_hide_island()`，按当前所在显示器的 Win32 窗口 Z 序检测桌面图标层之上是否存在最大化或全屏窗口（覆盖浏览器网页最大化、办公/IDE 最大化、无边框视频与全屏游戏），自动排除透明穿透层与系统浮窗。
- **低功耗休眠**：轮询响应缩短至 `200ms`，命中后仅调用 `hide()` 隐藏视觉呈现并同步暂停毛玻璃截屏与高刷动画定时器，后台消息、提醒、歌词与字幕服务持续在线，切回桌面瞬间无感恢复。

### 2. 冷启动提速与节能渲染架构
- **两阶段异步启动**：重构 [wisland/app.py](wisland/app.py) 初始化路径，核心重型模块延迟导入、非首屏服务分批异步拉起，配合直连无窗口自启配置显著缩短开机冷启动延迟。
- **双档节能模式**：新增 `eco_mode`（静止状态休眠重绘、动态降低轮询与背景截取频率）和 `simple_glass`（纯磨砂背景免截屏模式），大幅降低轻薄本与核显设备空闲功耗。

### 3. DotIsle 风格个人效率与事件驱动智能提醒生态
围绕“高频信息一眼可见、不打断当前焦点”的交互原则，新增完整模块化提醒体系：
- **专注计时 & 轻量待办**（[focus.py](wisland/services/focus.py) · [ui/pages/focus.py](wisland/ui/pages/focus.py)）：番茄钟 / 倒计时 / 秒表 + 本地待办管理，空闲状态**零定时器开销**；
- **纯标准库轻柔提示音**（[sound.py](wisland/services/sound.py)）：使用纯 Python 标准库在内存中生成短正弦波 WAV 缓冲播放，零外部音频文件、零额外依赖，全屏场景自动静音；
- **左下角不抢焦点轻提醒浮窗**（[corner_toast.py](wisland/ui/corner_toast.py)）：支持常驻点击消除或自动淡出，内嵌快捷操作按钮（一键复制验证码、打卡喝水、稍后提醒）；
- **多维度智能提醒**（[reminders.py](wisland/services/reminders.py)）：通知/邮件验证码自动提取、蓝牙外设连接与低电量预警、喝水/久坐健康提醒、未来 3 小时降雨/降雪预警；
- **系统级事件驱动 OSD**（[osd.py](wisland/services/osd.py)）：CapsLock / NumLock 切换提示与 USB 外设插拔提醒（事件驱动零轮询）；
- **本地用机时长 & 数据插件积木**（[screentime.py](wisland/services/screentime.py) · [plugins.py](wisland/services/plugins.py)）：每 5 秒记录活跃进程（闲置超 2 分钟自动暂停，纯本地 JSON）；支持监听 `data/plugins/*/state.json` 接入第三方自定义卡片，目录为空时零开销。

### 4. 免本地大模型实时字幕 & 多中转站 AI 额度监控
- **混合实时字幕流水线**：在保留原本地语音识别方案的同时，新增 [cloud_live.py](wisland/live/cloud_live.py)（通过 Windows UI Automation 实时读取 Win11 原生 `LiveCaptions.exe` 字幕 + DeepSeek 流式翻译，**零本地大模型、极低内存占用**）与 [gemini_live.py](wisland/live/gemini_live.py)（Gemini 多模态英/日实时语音识别翻译）。
- **AI 额度聚合监控**：扩展 [usage.py](wisland/services/usage.py)，除原版 DeepSeek / Codex 用量外，支持 **OpenRouter / New API / One API** 中转站余额监控、低余额阈值告警及 AI Agent 启动自动左下角额度播报。

### 5. 视觉交互、音乐与全应用消息增强
- **任务栏歌词悬浮条**（[taskbar_lyrics.py](wisland/ui/taskbar_lyrics.py)）：完全鼠标穿透、不抢焦点，仅在开启且播放音乐时更新；
- **自适应视觉细节**：听歌时强调色跟随专辑封面动态取色（`album_accent`）、展开自动切换全四角圆角浮卡（`float_rounded`）、默认锁定位置需按住 `Alt` 拖动防误触（`lock_position`）；
- **更广的生态适配**：媒体优先队列扩展至网易云 / QQ 音乐 / 酷狗 / 汽水音乐 / Apple Music / B 站 / 主流浏览器；通知中心支持全应用聚合提醒，新增**飞书 / 钉钉**点击直达窗口。

---

## 技术架构与核心工程实现

```mermaid
flowchart LR
    subgraph Core["核心调度层 (app.py / config.py)"]
        Boot["两阶段异步启动\n延迟导入 + 节能调度"]
        Cfg["分层配置中心\nconfig.json / 热重载"]
    end

    subgraph Svc["后台服务层 (wisland/services & live)"]
        ZWin["Z 序窗口监测\nsystem.py"]
        Media["媒体/歌词/任务栏歌词\nmedia.py · lyrics.py"]
        Remind["智能提醒 & OSD\nreminders.py · osd.py · focus.py"]
        Sub["混合实时字幕\nLiveCaptions+DeepSeek / Gemini"]
        Usage["AI 用量与中转站监控\nusage.py"]
        Ext["本地插件 & 用机统计\nplugins.py · screentime.py"]
    end

    subgraph UI["表现层 (PySide6 / Win32)"]
        Island["液态毛玻璃灵动岛\nisland.py · compact.py · glass.py"]
        Toast["左下角交互浮窗\ncorner_toast.py"]
        LyricsBar["鼠标穿透任务栏歌词\ntaskbar_lyrics.py"]
    end

    Boot --> Svc
    ZWin -- "全屏/最大化休眠信号" --> Island
    Media --> Island & LyricsBar
    Remind --> Island & Toast
    Sub --> Island
    Usage --> Island & Toast
    Ext --> Island
```

---

## 快速安装与运行

### 方式一：下载 Release 源码运行包（推荐）

1. 前往本仓库右侧 **[Releases](https://github.com/knight9lin/wisland-plus/releases)** 下载最新版 `wisland-plus-v*.zip` 并解压至不含特殊字符的目录。
2. 安装 **Python 3.10+**（<https://www.python.org/downloads/windows/>，安装时勾选 **Add python.exe to PATH**）。
3. 双击 **`setup.bat`**：自动创建隔离 `.venv` 并安装依赖（自动回退清华镜像源）。
4. 双击 **`wisland.vbs`** 无黑框后台启动。

### 方式二：Git 克隆运行

```powershell
git clone https://github.com/knight9lin/wisland-plus.git
cd wisland-plus
.\setup.bat
wscript .\wisland.vbs
```

> 开机自启：右键灵动岛或托盘图标 → 勾选「开机自启」。

---

## 关键配置项速查

首次运行会在根目录生成 `config.json`（完整结构见 [config.example.json](config.example.json)，个人密钥与历史记录已全部纳入 `.gitignore`）。右键灵动岛 →「编辑配置」，保存后右键 →「重新加载配置」即时生效：

| 功能 | 配置键 | 默认值 / 说明 |
| :--- | :--- | :--- |
| 全屏/网页最大化隐藏 | `island.hide_fullscreen` | `true`（命中自动隐藏并暂停高刷渲染） |
| 节能模式 / 纯磨砂省电 | `island.eco_mode` / `island.simple_glass` | `true` / `false` |
| 锁定位置 / 封面取色 / 圆角浮卡 | `island.lock_position` / `album_accent` / `float_rounded` | `true`（按 `Alt` 拖动）/ `true` / `true` |
| 任务栏歌词 | `media.taskbar_lyrics` | `false`（可随时切换开启） |
| 智能提醒与浮窗 | `reminders.*` | 验证码提取、蓝牙低电、喝水/久坐、降雨预警、USB/OSD、用机时长 |
| 翻译 & 实时字幕 | `translate.api_key` | 填入 DeepSeek API Key 即可联动翻译 |
| 中转站余额监控 | `usage.relays` / `usage.low_balance_usd` | 支持 `openrouter`、`newapi`（One API 兼容） |

---

## 测试与质量保障

仓库包含覆盖桌面跨屏拖动、渲染休眠定时器、歌词重试、Codex/API 用量统计与 DotIsle 增强模块（焦点计时、待办 CRUD、中英文验证码提取、音频 WAV 生成、用机时长格式化、USB 盘符解析）的自动化单元测试套件：

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

当前全量 **29 项单元测试全部通过**（`Ran 29 tests ... OK`）。

---

## 效果图

<p align="center">
<img src="docs/compact_clock.png" height="56" alt="收起态时钟">&nbsp;
<img src="docs/compact_music.png" height="56" alt="收起态音乐">&nbsp;
<img src="docs/compact_pet.png" height="56" alt="收起态小形象">
</p>

<p align="center"><img src="docs/expressions.png" width="860" alt="小形象表情"></p>

<p align="center">
<img src="docs/theme_light.png" width="280" alt="浅色主题">
<img src="docs/theme_rouge.png" width="280" alt="胭脂主题">
<img src="docs/theme_sky.png" width="280" alt="晴空主题">
</p>

---

## 致谢与开源协议

- 原项目：**[AsamiAkito/wisland](https://github.com/AsamiAkito/wisland)**（MIT License）
- 实时字幕与单词本流水线来源：**[kayson-39/YishengTranslator-White](https://github.com/kayson-39/YishengTranslator-White)**（MIT License）
- 本仓库完整保留原 [LICENSE](LICENSE)（MIT License）。欢迎搭配 **[ClearDesk Plus](https://github.com/knight9lin/ClearDesk-Plus)** 组成完整 Windows 桌面效率套件！
