# -*- coding: utf-8 -*-
"""TianYuan Codex launch network environment check - launcher bootstrap
(formerly "TianYuan Environment Guard").

Run directly from this directory with `python start.py`.

1. The default port is 8790; if another program occupies it, the port is
   advanced automatically (up to 12 ports). The final port is written to
   `server/data/run_port.txt`.
2. If a guard is already running, point the browser at it and do not start
   a second one.
3. Errors do not flash and exit: exceptions are written to
   `logs/startup_YYYYMMDD_HHMMSS.txt`, with a human-readable hint shown in
   the console.

Usage:
  python start.py                 default 8790, open the browser automatically
  python start.py --port 9000     fixed port (error if busy, never silently changed)
  python start.py --no-browser    do not open the browser
  python start.py --dry-run       dry run: detect only, do not actually open Codex
"""

from __future__ import annotations

import importlib.util
import json
import os
import socket
import sys
import time
import traceback
import urllib.request
import webbrowser

ROOT = os.path.dirname(os.path.abspath(__file__))
SERVER_PATH = os.path.join(ROOT, "server", "server.py")
LOG_DIR = os.path.join(ROOT, "logs")
DATA_DIR = os.path.join(ROOT, "server", "data")
PORT_FILE = os.path.join(DATA_DIR, "run_port.txt")

DEFAULT_PORT = 8790
PORT_WINDOW = 12
MIN_PY = (3, 9)
TITLE = "恬鸢Codex启动网络环境检测"
APP_TAG = "whale-guard"

SILENT = False


# ---------------------------------------------------------------- output / logging

def _init_streams():
    global SILENT
    wants_silent = any(a in ("--silent", "--quiet", "--background") for a in sys.argv[1:])
    if sys.stdout is None or sys.stderr is None or wants_silent:
        SILENT = True
        try:
            os.makedirs(LOG_DIR, exist_ok=True)
            path = os.path.join(LOG_DIR, time.strftime("run_%Y%m%d.txt"))
            handle = open(path, "a", encoding="utf-8", buffering=1)
        except OSError:
            handle = None
        if handle is not None:
            if sys.stdout is None or wants_silent:
                sys.stdout = handle
            if sys.stderr is None or wants_silent:
                sys.stderr = handle

    for stream in (sys.stdout, sys.stderr):
        try:
            enc = (getattr(stream, "encoding", "") or "").lower().replace("-", "")
            if enc != "utf8":
                stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def say(text: str = ""):
    if sys.stdout is None:
        return
    try:
        print(text, flush=True)
    except (OSError, ValueError):
        pass


def set_console_title(text: str):
    if os.name != "nt":
        return
    try:
        import ctypes
        ctypes.windll.kernel32.SetConsoleTitleW(text)
    except Exception:
        pass


def write_log(text: str):
    try:
        os.makedirs(LOG_DIR, exist_ok=True)
        path = os.path.join(LOG_DIR, time.strftime("startup_%Y%m%d_%H%M%S.txt"))
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        return path
    except OSError:
        return None


def report_crash(exc_text: str, headline: str) -> int:
    say("")
    say("[!] %s" % headline)
    say("-" * 60)
    say(exc_text.rstrip())
    say("-" * 60)
    path = write_log(exc_text)
    if path:
        say("完整日志：%s" % path)
    else:
        say("（日志目录写不进去，上面的内容请截图保存。）")
    return 1


# ---------------------------------------------------------------- environment

def version_text() -> str:
    return ".".join(str(x) for x in sys.version_info[:3])


def check_python() -> bool:
    if sys.version_info >= MIN_PY:
        return True
    need = ".".join(str(x) for x in MIN_PY)
    say("[!] 当前 Python 是 %s，本工具需要 %s 或更高。" % (version_text(), need))
    say("    到 https://www.python.org/downloads/ 装一个，安装时勾上 Add python.exe to PATH。")
    return False


def write_port_file(port: int):
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
        with open(PORT_FILE, "w", encoding="utf-8") as f:
            f.write(str(port))
    except OSError:
        pass


def read_port_file() -> int:
    try:
        with open(PORT_FILE, "r", encoding="utf-8") as f:
            return int(f.read().strip())
    except (OSError, ValueError):
        return DEFAULT_PORT


# ---------------------------------------------------------------- ports

def _tcp_open(port: int, timeout: float = 0.7) -> bool:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.settimeout(timeout)
    try:
        return sock.connect_ex(("127.0.0.1", port)) == 0
    finally:
        try:
            sock.close()
        except OSError:
            pass


def _is_our_service(port: int) -> bool:
    try:
        with urllib.request.urlopen("http://127.0.0.1:%d/api/ping" % port, timeout=1.5) as r:
            data = json.loads(r.read().decode("utf-8"))
        return isinstance(data, dict) and data.get("app") == APP_TAG
    except Exception:
        return False


def port_state(port: int) -> str:
    """free / ours / busy"""
    if not _tcp_open(port):
        return "free"
    return "ours" if _is_our_service(port) else "busy"


def resolve_port(wanted: int, fixed: bool):
    state = port_state(wanted)
    if state == "free":
        return wanted, "free"
    if state == "ours":
        return wanted, "running"
    if fixed:
        return wanted, "busy"
    last = min(wanted + PORT_WINDOW, 65535)
    for port in range(wanted + 1, last + 1):
        if port_state(port) == "free":
            return port, "moved"
    return wanted, "none"


# ---------------------------------------------------------------- load the server

def load_server_module():
    if not os.path.isfile(SERVER_PATH):
        raise FileNotFoundError("找不到服务端文件：%s" % SERVER_PATH)
    spec = importlib.util.spec_from_file_location("whale_guard_server", SERVER_PATH)
    if spec is None or spec.loader is None:
        raise ImportError("无法加载服务端模块：%s" % SERVER_PATH)
    module = importlib.util.module_from_spec(spec)
    sys.modules["whale_guard_server"] = module
    spec.loader.exec_module(module)
    return module


# ---------------------------------------------------------------- arguments

HELP = """\
%s · 启动器

用法：
  python start.py [选项]

选项：
  --port <端口>     指定端口，默认 %d
  --no-browser      启动后不自动打开浏览器
  --dry-run         演练模式：只检测，不真正打开 Codex
  --silent          静默模式：不开浏览器、不等回车，输出写进 logs/run_YYYYMMDD.txt
  -h, --help        显示这段帮助

也可以直接运行 python start.py，参数会原样传进来。
""" % (TITLE, DEFAULT_PORT)


def parse_args(argv):
    port = DEFAULT_PORT
    fixed = False
    open_browser = True
    silent = False
    dry_run = False
    i = 0
    while i < len(argv):
        arg = argv[i]
        if arg in ("-h", "--help", "/?", "/help"):
            say(HELP)
            raise SystemExit(0)
        if arg == "--port":
            if i + 1 >= len(argv):
                say("[!] --port 后面要跟一个端口号")
                raise SystemExit(2)
            raw = argv[i + 1].strip()
            i += 2
            try:
                port = int(raw)
            except ValueError:
                say("[!] 端口号不合法：%r" % raw)
                raise SystemExit(2)
            if not 1 <= port <= 65535:
                say("[!] 端口号超出范围：%d" % port)
                raise SystemExit(2)
            fixed = True
            continue
        if arg.startswith("--port="):
            raw = arg.split("=", 1)[1].strip()
            try:
                port = int(raw)
            except ValueError:
                say("[!] 端口号不合法：%r" % raw)
                raise SystemExit(2)
            fixed = True
            i += 1
            continue
        if arg in ("--no-browser", "--no-open"):
            open_browser = False
            i += 1
            continue
        if arg == "--dry-run":
            dry_run = True
            i += 1
            continue
        if arg in ("--silent", "--quiet", "--background"):
            silent = True
            open_browser = False
            i += 1
            continue
        say("[!] 不认识的参数：%s" % arg)
        raise SystemExit(2)
    return port, fixed, open_browser, silent, dry_run


# ---------------------------------------------------------------- main flow

def main(argv=None) -> int:
    global SILENT
    argv = list(sys.argv[1:] if argv is None else argv)
    port_wanted, fixed_port, open_browser, silent, dry_run = parse_args(argv)
    if silent:
        SILENT = True

    port, state = resolve_port(port_wanted, fixed_port)
    url = "http://127.0.0.1:%d/" % port
    set_console_title("%s · 127.0.0.1:%d" % (TITLE, port))

    if state == "running":
        write_port_file(port)
        say("✓ %s已经在运行了：%s" % (TITLE, url))
        if open_browser:
            webbrowser.open(url)
        say("  这个窗口可以直接关掉。")
        return 0

    if state == "busy":
        say("[!] 端口 %d 被其他程序占用了（不是本工具）。" % port_wanted)
        say("    换个端口：python start.py --port %d" % (port_wanted + 1))
        return 3

    if state == "none":
        say("[!] 从 %d 往上试了 %d 个端口，全都被占着。" % (port_wanted, PORT_WINDOW))
        return 3

    if state == "moved":
        say("  端口 %d 已被占用，自动改用 %d。" % (port_wanted, port))

    try:
        module = load_server_module()
    except Exception:
        return report_crash(traceback.format_exc(), "服务端加载失败（可能是文件缺失或被改坏了）")

    write_port_file(port)
    sys.argv = [SERVER_PATH, "--port", str(port)]
    if not open_browser:
        sys.argv.append("--no-browser")
    if dry_run:
        sys.argv.append("--dry-run")

    try:
        module.main()
    except SystemExit as exc:
        code = exc.code
        if isinstance(code, str):
            say(code)
            return 1
        return int(code or 0)
    except KeyboardInterrupt:
        return 0
    except Exception:
        return report_crash(traceback.format_exc(), "服务启动后意外退出")

    say("✓ 服务已停止。")
    return 0


def entry() -> int:
    _init_streams()
    set_console_title("%s · 正在启动" % TITLE)
    try:
        os.chdir(ROOT)
    except OSError:
        pass
    say("")
    say("=" * 56)
    say("  %s  启动" % time.strftime("%Y-%m-%d %H:%M:%S"))
    say("  %s · 正在启动…" % TITLE)
    say("  Python %s  (%s)" % (version_text(), sys.executable))
    if not check_python():
        return 1
    return main()


if __name__ == "__main__":
    try:
        raise SystemExit(entry())
    except KeyboardInterrupt:
        raise SystemExit(0)
