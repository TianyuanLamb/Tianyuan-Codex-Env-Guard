# -*- coding: utf-8 -*-
"""TianYuan Codex launch network environment check - local service
(formerly "TianYuan Environment Guard").

Listens on 127.0.0.1 only; endpoints:
  GET  /               → web/index.html
  GET  /api/ping        → service identity
  GET  /api/state       → most recent check result
  POST /api/check       → run the check; if it passes and Codex has not been
                          launched during this run, open it automatically
  POST /api/launch      → re-check, then force-open Codex once if it passes
  POST /api/cleanup     → delete local-proxy variables an older version left
                          user-wide (user scope only; never Codex's own env)
All static assets use Cache-Control: no-store, so a reload picks up changes.
"""

from __future__ import annotations

import json
import mimetypes
import os
import sys
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import unquote, urlparse

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
WEB_DIR = os.path.join(ROOT, "web")
DATA_DIR = os.path.join(HERE, "data")
STATE_FILE = os.path.join(DATA_DIR, "latest_check.json")

if HERE not in sys.path:
    sys.path.insert(0, HERE)
import detect  # noqa: E402  detection core in the same directory

APP_TAG = "whale-guard"
APP_NAME = "恬鸢Codex启动网络环境检测"
VERSION = "1.11.0"

CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".png": "image/png",
    ".ico": "image/x-icon",
    ".svg": "image/svg+xml",
    ".webp": "image/webp",
}


# ------------------------------------------------------------------ state

class Guard:
    """Check and launch state for the lifetime of one server run."""

    def __init__(self, dry_run: bool = False):
        self.dry_run = dry_run
        self.lock = threading.Lock()
        self.launched = False   # whether Codex has already been opened during this run
        self.result = None      # most recent check result

    def run_check(self, mode: str = "auto") -> dict:
        """mode='auto': first/repeat check; open Codex automatically if it passes
        and Codex has not been opened during this run yet.
        mode='open': manual "Open Codex" click; force-open it once more if it passes."""
        with self.lock:
            res = detect.check_environment()
            codex = {"state": "blocked", "detail": "环境不通过，已拦下 Codex，没有打开。"}
            if res["pass"]:
                if mode == "open":
                    codex = self._apply_launch(detect.launch_codex(dry_run=self.dry_run))
                elif self.launched:
                    codex = {"state": "opened", "detail": "Codex 已经打开过（同一次启动不重复打开）。"}
                else:
                    codex = self._apply_launch(detect.launch_codex(dry_run=self.dry_run))
            res["codex"] = codex
            res["dry_run"] = self.dry_run
            self.result = res
            _save_result(res)
            return res

    def _apply_launch(self, launch: dict) -> dict:
        if launch.get("ok"):
            if launch.get("dry_run"):
                return {"state": "dry_run", "detail": "演练模式：检测通过，正式运行时会自动打开 Codex。"}
            self.launched = True
            return {"state": "opened", "detail": launch.get("detail") or "Codex 已打开。"}
        return {"state": "error", "detail": launch.get("detail") or "打开 Codex 失败。"}


def _save_result(res: dict) -> None:
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
        tmp = STATE_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(res, f, ensure_ascii=False, indent=2)
        os.replace(tmp, STATE_FILE)
    except OSError:
        pass


# ------------------------------------------------------------------ HTTP

def _host_ok(host: str, port: int) -> bool:
    if not host:
        return False
    name = host.split(":")[0].lower()
    return name in ("127.0.0.1", "localhost")


def _origin_ok(origin: str, port: int) -> bool:
    if not origin:
        return True  # allow CLI tools and requests without an Origin header
    return origin in ("http://127.0.0.1:%d" % port, "http://localhost:%d" % port)


class Handler(BaseHTTPRequestHandler):
    server_version = "TianYuanGuard/" + VERSION

    # ---- send helpers ----
    def _send(self, status: int, content_type: str, body: bytes):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _json(self, status: int, data: dict):
        self._send(status, CONTENT_TYPES[".json"], json.dumps(data, ensure_ascii=False).encode("utf-8"))

    def _reject(self, status: int, message: str):
        self._json(status, {"ok": False, "message": message})

    def log_message(self, fmt, *args):  # keep only a one-line brief log
        try:
            sys.stdout.write("[%s] %s\n" % (time.strftime("%H:%M:%S"), fmt % args))
            sys.stdout.flush()
        except Exception:
            pass

    # ---- routing ----
    def do_GET(self):
        port = self.server.server_address[1]
        if not _host_ok(self.headers.get("Host", ""), port):
            return self._reject(403, "Host 不在本机范围内，拒绝访问。")
        path = urlparse(self.path).path
        if path == "/api/ping":
            return self._json(200, {"app": APP_TAG, "name": APP_NAME, "version": VERSION})
        if path == "/api/state":
            with self.server.guard.lock:
                result = self.server.guard.result
            return self._json(200, {"ok": True, "checked": result is not None, "result": result})
        if path == "/":
            path = "/index.html"
        if path == "/favicon.ico":
            path = "/images/favicon.ico"
        return self._static(path)

    def do_POST(self):
        port = self.server.server_address[1]
        if not _host_ok(self.headers.get("Host", ""), port):
            return self._reject(403, "Host 不在本机范围内，拒绝访问。")
        if not _origin_ok(self.headers.get("Origin", ""), port):
            return self._reject(403, "Origin 不在本机范围内，拒绝访问。")
        path = urlparse(self.path).path
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        if length:
            self.rfile.read(min(length, 65536))

        if path == "/api/check":
            try:
                res = self.server.guard.run_check("auto")
            except Exception as exc:
                return self._reject(500, "检测时出错了：%s" % exc)
            return self._json(200, res)
        if path == "/api/launch":
            try:
                res = self.server.guard.run_check("open")
            except Exception as exc:
                return self._reject(500, "检测时出错了：%s" % exc)
            if not res["pass"]:
                return self._json(409, {"ok": False, "message": "环境不通过，已拦下 Codex。", "result": res})
            return self._json(200, res)
        if path == "/api/cleanup":
            try:
                res = detect.cleanup_global_proxy_env()
            except Exception as exc:
                return self._reject(500, "清理时出错了：%s" % exc)
            return self._json(200, res)
        return self._reject(404, "没有这个接口。")

    # ---- static files ----
    def _static(self, url_path: str):
        rel = unquote(url_path).lstrip("/")
        if not rel or ".." in rel.split("/") or "\\" in rel or "\x00" in rel:
            return self._reject(400, "路径不合法。")
        full = os.path.abspath(os.path.join(WEB_DIR, rel))
        web_abs = os.path.abspath(WEB_DIR)
        if not (full == web_abs or full.startswith(web_abs + os.sep)):
            return self._reject(400, "路径不合法。")
        if not os.path.isfile(full):
            return self._send(404, "text/plain; charset=utf-8", "没有这个文件。".encode("utf-8"))
        ext = os.path.splitext(full)[1].lower()
        ctype = CONTENT_TYPES.get(ext) or mimetypes.guess_type(full)[0] or "application/octet-stream"
        try:
            with open(full, "rb") as f:
                body = f.read()
        except OSError as exc:
            return self._send(500, "text/plain; charset=utf-8", ("读不出来：%s" % exc).encode("utf-8"))
        return self._send(200, ctype, body)


# ------------------------------------------------------------------ main

def main(argv=None):
    import argparse

    argv = list(sys.argv[1:] if argv is None else argv)
    parser = argparse.ArgumentParser(description=APP_NAME)
    parser.add_argument("--port", type=int, default=8790)
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--dry-run", action="store_true", help="演练模式：只检测，不真正打开 Codex")
    args = parser.parse_args(argv)

    guard = Guard(dry_run=args.dry_run)
    httpd = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    httpd.daemon_threads = True
    httpd.guard = guard

    url = "http://127.0.0.1:%d/" % args.port
    print("")
    print("  %s 已启动：%s" % (APP_NAME, url))
    if args.dry_run:
        print("  演练模式：检测通过也不会真正打开 Codex。")
    if not args.no_browser:
        threading.Timer(0.5, lambda: webbrowser.open(url)).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n  收到 Ctrl+C，服务停止。")
    finally:
        httpd.server_close()


if __name__ == "__main__":
    main()
