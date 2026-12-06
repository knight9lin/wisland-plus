"""Provider-reported usage. Only aggregate DeepSeek counts are stored locally."""
from __future__ import annotations

import json
import os
import shutil
import sqlite3
import subprocess
import threading
from contextlib import closing
from datetime import datetime
from pathlib import Path

import httpx
import psutil

from wisland.core.config import DATA_DIR, cfg

DATABASE = DATA_DIR / "usage.sqlite3"
DEEPSEEK = "https://api.deepseek.com"


def _official(base):
    return base.rstrip("/") in (DEEPSEEK, DEEPSEEK + "/v1")


def record_usage(base, usage, database=DATABASE):
    if not _official(base) or not isinstance(usage, dict):
        return
    counts = (usage.get("prompt_tokens"), usage.get("completion_tokens"))
    if not all(type(value) is int and value >= 0 for value in counts):
        return
    try:
        with closing(sqlite3.connect(database)) as conn, conn:
            conn.execute("CREATE TABLE IF NOT EXISTS totals (id INTEGER PRIMARY KEY, input INTEGER, output INTEGER)")
            conn.execute("""INSERT INTO totals VALUES (1, ?, ?) ON CONFLICT(id)
                            DO UPDATE SET input=input+excluded.input, output=output+excluded.output""", counts)
    except sqlite3.Error:
        # Translation should still finish if the data directory is read-only.
        import logging
        logging.getLogger(__name__).warning("无法保存本次翻译的 token 用量")


def token_totals(database=DATABASE):
    if not database.exists():
        return 0, 0
    with closing(sqlite3.connect(database)) as conn:
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE name='totals'").fetchone():
            return 0, 0
        return conn.execute("SELECT input, output FROM totals WHERE id=1").fetchone() or (0, 0)


def balance_text(key, base):
    if not _official(base):
        return "自定义服务地址，请到服务商后台查看余额"
    if not key:
        return "请先在 config.json 的 translate.api_key 填写 DeepSeek 密钥"
    response = httpx.get(DEEPSEEK + "/user/balance", headers={"Authorization": "Bearer " + key},
                         timeout=10, follow_redirects=False)
    response.raise_for_status()
    data = response.json()
    amounts = [f"{item['total_balance']} {item['currency']}" for item in data.get("balance_infos", [])
               if item.get("total_balance") is not None and item.get("currency")]
    return "账户余额  " + " · ".join(amounts) if amounts else "接口未返回账户余额"


def active_agents_summary() -> str:
    """检测本机正在运行的 AI Agent / 编程工具进程。"""
    targets = {
        "antigravity.exe": "Antigravity",
        "codex.exe": "Codex",
        "claude.exe": "Claude",
        "cursor.exe": "Cursor",
        "windsurf.exe": "Windsurf",
        "trae.exe": "Trae",
        "qoder.exe": "Qoder",
    }
    found: list[str] = []
    try:
        names = {(p.info["name"] or "").lower() for p in psutil.process_iter(["name"])}
        for exe, label in targets.items():
            if exe in names and label not in found:
                found.append(label)
    except Exception:  # noqa: BLE001
        pass
    return ("运行中 Agent：" + " · ".join(found)) if found else "当前未检测到运行中的本地 AI Agent"


def relay_balance_summary() -> str:
    """查询 config.json -> usage.relays 中配置的中转站（OpenRouter / New API）余额。"""
    relays = cfg.get("usage.relays") or []
    if not isinstance(relays, list) or not relays:
        return "未配置中转站（可在 config.json 的 usage.relays 添加 OpenRouter / New API）"
    lines: list[str] = []
    for item in relays[:6]:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or item.get("base_url") or "中转站")
        key = str(item.get("api_key") or "").strip()
        rtype = str(item.get("type") or "newapi").lower()
        base = str(item.get("base_url") or "").rstrip("/")
        if not key:
            lines.append(f"{name}：未填 api_key")
            continue
        try:
            if rtype == "openrouter" or "openrouter.ai" in base:
                r = httpx.get("https://openrouter.ai/api/v1/credits",
                              headers={"Authorization": f"Bearer {key}"}, timeout=10)
                r.raise_for_status()
                d = r.json().get("data") or {}
                total = float(d.get("total_credits") or 0)
                used = float(d.get("total_usage") or 0)
                lines.append(f"{name}：剩余 ${max(0.0, total - used):.2f}")
            else:
                if not base:
                    lines.append(f"{name}：缺少 base_url")
                    continue
                r = httpx.get(f"{base}/v1/dashboard/billing/subscription",
                              headers={"Authorization": f"Bearer {key}"}, timeout=10)
                r.raise_for_status()
                d = r.json()
                hard = float(d.get("hard_limit_usd") or 0)
                lines.append(f"{name}：额度上限 ${hard:.2f}")
        except Exception as exc:  # noqa: BLE001
            lines.append(f"{name}：查询失败（{str(exc)[:30]}）")
    return "\n".join(lines) if lines else "未配置有效中转站"


class AgentWatchService:
    """轻量监控本机 AI Agent 启动（10 秒检查一次），新启动时异步拉取对应额度并回调通知。"""
    TARGETS = {
        "antigravity.exe": "Antigravity",
        "codex.exe": "Codex",
        "claude.exe": "Claude",
        "cursor.exe": "Cursor",
        "windsurf.exe": "Windsurf",
        "trae.exe": "Trae",
        "qoder.exe": "Qoder",
    }

    def __init__(self, on_agent_quota):
        from PySide6 import QtCore
        self._cb = on_agent_quota
        self._seen: set[str] | None = None
        self._busy = False
        self._timer = QtCore.QTimer()
        self._timer.setInterval(12_000)
        self._timer.timeout.connect(self._tick)

    def start(self):
        if cfg.get("reminders.agent_quota_toast", True):
            self._timer.start()
            self._tick()

    def stop(self):
        self._timer.stop()

    def _scan_processes(self) -> set[str]:
        running = {(p.info["name"] or "").lower() for p in psutil.process_iter(["name"])}
        return {label for exe, label in self.TARGETS.items() if exe in running}

    def _tick(self):
        if self._busy or not cfg.get("reminders.agent_quota_toast", True):
            return
        self._busy = True
        from wisland.core.bg import run_bg
        run_bg(self._scan_processes, on_done=self._on_scanned,
               on_error=lambda _e: setattr(self, "_busy", False))

    def _on_scanned(self, active: set[str]):
        self._busy = False
        if self._seen is None:
            self._seen = active
            return
        newly = active - self._seen
        self._seen = active
        if not newly:
            return
        from wisland.core.bg import run_bg
        for agent_name in newly:
            def _fetch(name=agent_name):
                if name == "Codex":
                    return gpt_account_status()
                if name == "Antigravity":
                    return gemini_account_status()
                return relay_balance_summary()
            run_bg(_fetch, on_done=lambda txt, n=agent_name: self._cb(n, str(txt)),
                   on_error=lambda _e, n=agent_name: self._cb(n, "已启动，打开用量页可查看详情"))


def latest_session_tokens(sessions=None):
    if sessions is None:
        sessions = Path(os.getenv("CODEX_HOME") or Path.home() / ".codex") / "sessions"
    newest = max(sessions.rglob("rollout-*.jsonl"), key=lambda p: p.stat().st_mtime_ns, default=None)
    if newest is None:
        return None
    # Rollouts can be large. Read backwards and stop at the latest cumulative snapshot.
    with newest.open("rb") as stream:
        end = stream.seek(0, os.SEEK_END)
        tail = b""
        while end:
            start = max(0, end - 65536)
            stream.seek(start)
            lines = (stream.read(end - start) + tail).split(b"\n")
            tail = lines.pop(0) if start else b""
            end = start
            for line in reversed(lines):
                if b'"token_count"' not in line:
                    continue
                try:
                    event = json.loads(line)
                except ValueError:
                    continue
                payload = event.get("payload") or {}
                if event.get("type") == "event_msg" and payload.get("type") == "token_count":
                    count = ((payload.get("info") or {}).get("total_token_usage") or {}).get("total_tokens")
                    if isinstance(count, int):
                        return count
    return None


def _reset(timestamp):
    return datetime.fromtimestamp(timestamp).strftime(" · %m-%d %H:%M 重置") if timestamp else ""


def format_limits(result):
    buckets = result.get("rateLimitsByLimitId") or {"codex": result.get("rateLimits") or {}}
    rows = []
    if result.get("ordinaryUsageAllowed") is False:
        rows.append("当前账户的套餐用量受限")
    for name, limits in buckets.items():
        if not limits:
            continue
        prefix = limits.get("limitName") or name
        plan = limits.get("planType")
        rows.append(f"{prefix} · {plan}" if plan else prefix)
        details = []
        for slot, fallback in (("primary", "主窗口"), ("secondary", "次窗口")):
            window = limits.get(slot) or {}
            used = window.get("usedPercent")
            if used is None:
                continue
            minutes = window.get("windowDurationMins")
            label = fallback
            if minutes:
                label = (f"{minutes // 1440} 天" if minutes % 1440 == 0 else
                         f"{minutes // 60} 小时" if minutes % 60 == 0 else f"{minutes} 分钟")
            details.append(f"{label}额度剩余 {max(0, 100 - used):g}%" + _reset(window.get("resetsAt")))
        spend = limits.get("individualLimit") or {}
        if spend.get("remainingPercent") is not None:
            details.append(f"个人额度剩余 {spend['remainingPercent']:g}%" + _reset(spend.get("resetsAt")))
        credits = limits.get("credits") or {}
        if credits.get("unlimited"):
            details.append("点数不限")
        elif credits.get("balance") is not None:
            details.append(f"剩余点数 {credits['balance']}")
        rows.extend(details or ["账户未返回剩余额度"])
    return "\n".join(rows) or "账户未返回剩余额度"


def _codex_executable():
    exe = shutil.which("codex")
    if exe or os.name != "nt":
        return exe
    powershell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    query = ("[Console]::OutputEncoding = [Text.Encoding]::UTF8; "
             "(Get-AppxPackage -Name OpenAI.Codex | Select-Object -First 1).InstallLocation")
    try:
        result = subprocess.run([str(powershell), "-NoProfile", "-NonInteractive", "-Command", query],
                                capture_output=True, encoding="utf-8-sig", errors="replace", timeout=8,
                                creationflags=subprocess.CREATE_NO_WINDOW)
    except (OSError, subprocess.TimeoutExpired):
        return None
    location = result.stdout.strip()
    if result.returncode == 0 and location:
        binary = Path(location) / "app/resources/codex.exe"
        if binary.is_file():
            return str(binary)
    return None


def codex_limits():
    exe = _codex_executable()
    if not exe:
        raise RuntimeError("找不到 Codex CLI，请安装并登录后刷新")
    with subprocess.Popen([exe, "app-server"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, encoding="utf-8",
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)) as proc:
        def stop():
            if proc.poll() is not None:
                return
            # npm 的 .cmd 会启动 Node 和原生 CLI，两者都可能继承 stdout 管道。
            if os.name == "nt" and Path(exe).suffix.lower() in (".cmd", ".bat"):
                try:
                    children = psutil.Process(proc.pid).children(recursive=True)
                except psutil.NoSuchProcess:
                    children = []
                for child in reversed(children):
                    try:
                        child.kill()
                    except psutil.NoSuchProcess:
                        pass
            proc.kill()

        timeout = threading.Timer(20, stop)
        timeout.start()
        def send(message):
            proc.stdin.write(json.dumps(message) + "\n")
            proc.stdin.flush()
        try:
            send({"id": 1, "method": "initialize", "params": {"clientInfo": {"name": "wisland", "version": "1"}}})
            for line in proc.stdout:
                msg = json.loads(line)
                if msg.get("id") not in (1, 2):
                    continue
                if "error" in msg:
                    raise RuntimeError("额度查询失败，请检查 Codex 登录状态和网络")
                if msg["id"] == 2:
                    return format_limits(msg["result"])
                send({"method": "initialized"})
                send({"id": 2, "method": "account/rateLimits/read", "params": {}})
            raise RuntimeError("Codex 查询超时或进程已退出")
        finally:
            timeout.cancel()
            timeout.join()
            stop()


def _session_tokens_of(path: Path) -> int | None:
    """从单个 Codex rollout-*.jsonl 文件末尾逆向读取最新 cumulative total_tokens。"""
    try:
        with path.open("rb") as stream:
            end = stream.seek(0, os.SEEK_END)
            tail = b""
            while end:
                start = max(0, end - 65536)
                stream.seek(start)
                lines = (stream.read(end - start) + tail).split(b"\n")
                tail = lines.pop(0) if start else b""
                end = start
                for line in reversed(lines):
                    if b'"token_count"' not in line:
                        continue
                    try:
                        event = json.loads(line)
                    except ValueError:
                        continue
                    payload = event.get("payload") or {}
                    if event.get("type") == "event_msg" and payload.get("type") == "token_count":
                        count = ((payload.get("info") or {}).get("total_token_usage") or {}).get("total_tokens")
                        if isinstance(count, int):
                            return count
    except OSError:
        pass
    return None


def gpt_account_status() -> str:
    """GPT / Codex 关联账号用量（优先 Codex 登录额度，回退 OpenAI API Key 检测）。"""
    try:
        return codex_limits()
    except Exception as codex_err:  # noqa: BLE001
        api_key = (cfg.get("usage.openai_api_key") or os.getenv("OPENAI_API_KEY") or "").strip()
        if not api_key:
            return f"未获取到 Codex 额度（{codex_err}）\n可在 config.json → usage.openai_api_key 填 OpenAI Key"
        try:
            r = httpx.get("https://api.openai.com/v1/models",
                          headers={"Authorization": f"Bearer {api_key}"}, timeout=10)
            if r.status_code == 401:
                return "OpenAI API Key 无效（HTTP 401）"
            r.raise_for_status()
            n = len((r.json() or {}).get("data") or [])
            return f"已关联 OpenAI API 账号（可用模型 {n} 个）"
        except Exception as e:  # noqa: BLE001
            return f"OpenAI API 连接失败：{str(e)[:60]}"


def gpt_local_summary() -> str:
    """GPT / Codex 本机数据总结：今日 / 近 7 天 / 累计会话与 token 数。"""
    sessions_dir = Path(os.getenv("CODEX_HOME") or Path.home() / ".codex") / "sessions"
    if not sessions_dir.is_dir():
        return "本机总结：未发现 Codex / GPT 本地会话记录"
    files = sorted(sessions_dir.rglob("rollout-*.jsonl"), key=lambda p: p.stat().st_mtime, reverse=True)
    if not files:
        return "本机总结：暂无本地会话记录"
    now = datetime.now()
    today_start = now.replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
    week_start = today_start - 6 * 86400
    today_cnt = today_tok = week_cnt = week_tok = total_cnt = total_tok = 0
    latest_tok = None
    for p in files[:200]:
        try:
            mtime = p.stat().st_mtime
        except OSError:
            continue
        tok = _session_tokens_of(p)
        total_cnt += 1
        if tok is not None:
            if latest_tok is None:
                latest_tok = tok
            total_tok += tok
            if mtime >= today_start:
                today_cnt += 1
                today_tok += tok
            if mtime >= week_start:
                week_cnt += 1
                week_tok += tok
        else:
            if mtime >= today_start:
                today_cnt += 1
            if mtime >= week_start:
                week_cnt += 1
    parts = [f"今日 {today_cnt} 次 · {today_tok:,} tokens",
             f"近7天 {week_cnt} 次 · {week_tok:,} tokens",
             f"累计 {total_cnt} 次 · {total_tok:,} tokens"]
    if latest_tok is not None:
        parts.append(f"最近会话 {latest_tok:,} tokens")
    return "本机总结：" + " | ".join(parts[:2]) + "\n" + " · ".join(parts[2:])


def gemini_account_status() -> str:
    """Gemini 关联账号状态（本机 Google 账号 + 可选 Gemini API Key 检测）。"""
    lines = []
    acc_file = Path.home() / ".gemini" / "google_accounts.json"
    if acc_file.is_file():
        try:
            data = json.loads(acc_file.read_text(encoding="utf-8"))
            active = data.get("active")
            old = data.get("old") or []
            if active:
                lines.append(f"已关联 Google 账号：{active}")
            elif old:
                lines.append(f"本机记录 Google 账号：{old[0]}（当前未激活 CLI 会话）")
        except Exception:  # noqa: BLE001
            pass
    api_key = (cfg.get("usage.gemini_api_key") or os.getenv("GEMINI_API_KEY") or "").strip()
    if api_key:
        try:
            r = httpx.get("https://generativelanguage.googleapis.com/v1beta/models",
                          params={"key": api_key}, timeout=10)
            if r.status_code in (400, 401, 403):
                lines.append(f"Gemini API Key 无效（HTTP {r.status_code}）")
            else:
                r.raise_for_status()
                n = len((r.json() or {}).get("models") or [])
                lines.append(f"已关联 Gemini API Key（可用模型 {n} 个）")
        except Exception as e:  # noqa: BLE001
            lines.append(f"Gemini API 连接失败：{str(e)[:60]}")
    elif not lines:
        lines.append("未关联账号（可在 config.json → usage.gemini_api_key 填写 API Key）")
    else:
        lines.append("可在 config.json → usage.gemini_api_key 填写 API Key 查在线配额")
    return "\n".join(lines)


def gemini_local_summary() -> str:
    """Gemini 本机数据总结：汇总 Antigravity 与 Gemini CLI 本地对话轮次与估算 token。"""
    gemini_dir = Path.home() / ".gemini"
    now = datetime.now()
    today_start = now.replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
    week_start = today_start - 6 * 86400
    today_conv = week_conv = total_conv = 0
    today_turns = week_turns = total_turns = 0
    today_tok = week_tok = total_tok = 0

    # 1. Antigravity 本地对话日志
    brain_dir = gemini_dir / "antigravity" / "brain"
    if brain_dir.is_dir():
        for p in brain_dir.glob("*/.system_generated/logs/transcript.jsonl"):
            try:
                st = p.stat()
                mtime = st.st_mtime
                raw = p.read_bytes()
            except OSError:
                continue
            turns = raw.count(b"\n")
            est_tok = max(0, len(raw) // 3)   # 中英混合 JSONL 约 3 字节 ≈ 1 token
            total_conv += 1
            total_turns += turns
            total_tok += est_tok
            if mtime >= today_start:
                today_conv += 1
                today_turns += turns
                today_tok += est_tok
            if mtime >= week_start:
                week_conv += 1
                week_turns += turns
                week_tok += est_tok

    # 2. Gemini CLI 本地聊天记录
    tmp_dir = gemini_dir / "tmp"
    if tmp_dir.is_dir():
        for p in tmp_dir.glob("*/chats/*.json"):
            try:
                st = p.stat()
                mtime = st.st_mtime
                est_tok = max(0, st.st_size // 3)
            except OSError:
                continue
            total_conv += 1
            total_tok += est_tok
            if mtime >= today_start:
                today_conv += 1
                today_tok += est_tok
            if mtime >= week_start:
                week_conv += 1
                week_tok += est_tok

    if not total_conv:
        return "本机总结：暂无 Gemini 本地对话记录"
    return (f"本机总结：今日 {today_conv} 对话 · ~{today_tok:,} tokens | 近7天 {week_conv} 对话 · ~{week_tok:,} tokens\n"
            f"累计 {total_conv} 对话 · {total_turns:,} 条记录 · 估算 ~{total_tok:,} tokens")
