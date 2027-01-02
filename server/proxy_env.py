# -*- coding: utf-8 -*-
"""Codex-only proxy environment injection.

The Codex desktop app (and CLI) does not follow Windows PAC / system proxy
settings on its own, so it has to be given explicit HTTP_PROXY / HTTPS_PROXY
(and ALL_PROXY) values. Many proxy clients change their local port between
runs; this module always reads the port that is active *right now*.

Scope: these variables are injected into the Codex process tree only (see
detect.launch_codex). They are NEVER written to HKCU\\Environment or the system
environment. Writing them user-wide poisoned every later process (DSH, the
proxy client itself, terminals...): when the proxy client was unavailable the
dead local port made all of them fail. The only registry write in this module
is *deleting* the variables an older version of this guard wrote user-wide, so
that leftovers can be cleaned up.

    HTTP_PROXY / http_proxy    = http://127.0.0.1:<port>
    HTTPS_PROXY / https_proxy  = http://127.0.0.1:<port>
    ALL_PROXY / all_proxy      = socks5://127.0.0.1:<port>   (http:// if no SOCKS5)
    NO_PROXY / no_proxy        = localhost,127.0.0.1,::1

Port discovery order (first one that is actually listening on 127.0.0.1 wins):
  1. Windows Internet Settings PAC auto-config URL's local port
     (e.g. http://127.0.0.1:51081/myss.pac -> 51081)
  2. Windows Internet Settings ProxyServer, when ProxyEnable is on
  3. Existing HTTP_PROXY / HTTPS_PROXY / ALL_PROXY environment variables

If nothing is found no proxy variables are injected; TUN/global-mode users
(no local proxy port) are not affected.
"""

from __future__ import annotations

import os
import re
import socket
import threading

NO_PROXY_VALUE = "localhost,127.0.0.1,::1"

PROXY_ENV_KEYS = (
    "HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy",
    "ALL_PROXY", "all_proxy", "NO_PROXY", "no_proxy",
)

# Environment variable names (upper-cased for case-insensitive matching).
_PROXY_UPPER = {
    "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY",
}
_NO_PROXY_UPPER = {"NO_PROXY"}

_LOCAL_HOSTS = ("127.0.0.1", "localhost", "::1")
_LOCK = threading.Lock()
_warned = False


# ------------------------------------------------------------------ port discovery

def _registry_candidates():
    """Return [(source_label, host, port)] from Windows Internet Settings."""
    out = []
    try:
        import winreg
    except Exception:
        return out
    try:
        key = winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Internet Settings",
        )
    except OSError:
        return out
    try:
        try:
            auto = winreg.QueryValueEx(key, "AutoConfigURL")[0]
        except OSError:
            auto = ""
        if isinstance(auto, str) and auto:
            m = re.search(r"([A-Za-z0-9.-]+|\[[0-9a-fA-F:]+\]):(\d{1,5})", auto)
            if m:
                out.append(("PAC 自动配置", m.group(1), int(m.group(2))))
        try:
            enabled = winreg.QueryValueEx(key, "ProxyEnable")[0]
        except OSError:
            enabled = 0
        if enabled:
            try:
                server = winreg.QueryValueEx(key, "ProxyServer")[0]
            except OSError:
                server = ""
            for part in str(server).split(";"):
                part = part.split("=", 1)[-1].strip()
                m = re.match(
                    r"^(?:[A-Za-z0-9+.-]+://)?(\[[0-9a-fA-F:]+\]|[^:/\s]+):(\d{1,5})$",
                    part,
                )
                if m:
                    out.append(("系统代理", m.group(1), int(m.group(2))))
    finally:
        try:
            key.Close()
        except Exception:
            pass
    return out


def _env_candidates():
    """Return [(source_label, host, port)] from existing proxy env variables."""
    out = []
    for name in ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy", "ALL_PROXY", "all_proxy"):
        value = os.environ.get(name, "")
        if not value:
            continue
        m = re.search(r"([A-Za-z0-9.-]+|\[[0-9a-fA-F:]+\]):(\d{1,5})", value)
        if m:
            out.append(("环境变量 " + name, m.group(1), int(m.group(2))))
    return out


def _is_local(host):
    return host.strip("[]").lower() in _LOCAL_HOSTS


def _port_open(port, timeout=0.6):
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.settimeout(timeout)
    try:
        return sock.connect_ex(("127.0.0.1", port)) == 0
    finally:
        try:
            sock.close()
        except OSError:
            pass


def _socks5_supported(port, timeout=0.8):
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.settimeout(timeout)
    try:
        if sock.connect_ex(("127.0.0.1", port)) != 0:
            return False
        sock.sendall(b"\x05\x01\x00")
        return sock.recv(2) == b"\x05\x00"
    except OSError:
        return False
    finally:
        try:
            sock.close()
        except OSError:
            pass


def _http_proxy_supported(port, timeout=1.2):
    """Check that the port really behaves like an HTTP proxy (CONNECT accepted)."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.settimeout(timeout)
    try:
        if sock.connect_ex(("127.0.0.1", port)) != 0:
            return False
        sock.sendall(b"CONNECT chatgpt.com:443 HTTP/1.1\r\nHost: chatgpt.com:443\r\n\r\n")
        head = sock.recv(200)
        return head.startswith(b"HTTP/") and b" 200" in head[:60]
    except OSError:
        return False
    finally:
        try:
            sock.close()
        except OSError:
            pass


def detect_proxy():
    """Find the local proxy port that is active right now.

    Returns a dict: {found, host, port, source, listening, socks5}.
    Only loopback hosts are accepted; the port must be listening and actually
    speak SOCKS5 or HTTP proxy (so a PAC server on another port is not mistaken
    for the proxy).
    """
    seen = set()
    for source, host, port in _registry_candidates() + _env_candidates():
        if not _is_local(host) or not (1 <= port <= 65535):
            continue
        if port in seen:
            continue
        seen.add(port)
        if not _port_open(port):
            continue
        socks5 = _socks5_supported(port)
        if not (socks5 or _http_proxy_supported(port)):
            continue
        return {
            "found": True,
            "host": "127.0.0.1",
            "port": port,
            "source": source,
            "listening": True,
            "socks5": socks5,
        }
    return {
        "found": False,
        "host": "127.0.0.1",
        "port": None,
        "source": None,
        "listening": False,
        "socks5": False,
    }


# ------------------------------------------------------------------ env values / injection

def build_values(port, socks5=True):
    """The eight variables from the 'Codex reconnect' recipe."""
    http_url = "http://127.0.0.1:%d" % port
    socks_url = ("socks5://127.0.0.1:%d" % port) if socks5 else http_url
    return {
        "HTTP_PROXY": http_url,
        "HTTPS_PROXY": http_url,
        "http_proxy": http_url,
        "https_proxy": http_url,
        "ALL_PROXY": socks_url,
        "all_proxy": socks_url,
        "NO_PROXY": NO_PROXY_VALUE,
        "no_proxy": NO_PROXY_VALUE,
    }


def apply_to_process(values):
    """Update only this process's environment (used for the guard's own probes)."""
    for name, value in values.items():
        os.environ[name] = value


def _strip_local_proxy_vars(env):
    """Remove proxy variables that point at a local proxy from an env dict."""
    for name in list(env.keys()):
        if name.upper() in (_PROXY_UPPER | _NO_PROXY_UPPER) and _looks_local_value(
                name, env.get(name, "")):
            env.pop(name, None)
    return env


def build_child_env(values, base=None):
    """Return a fresh environment dict for the Codex child process tree.

    Starts from a copy of the given base (default: this process's environment)
    with stale local-proxy variables removed, then overlays the eight proxy
    variables. Nothing is written to the real user/system environment.
    """
    env = _strip_local_proxy_vars(dict(os.environ if base is None else base))
    env.update(values)
    return env


def prepare_proxy_env():
    """Detect the current local proxy port and prepare the variable values.

    Updates this process's own environment so the guard's detection requests
    (exit IP lookup, OpenAI endpoints) go through the same proxy. Does not
    touch the registry, other processes or the user environment.

    Returns a JSON-serialisable dict; never raises.
    """
    with _LOCK:
        info = detect_proxy()
        if not info["found"]:
            # Drop stale local-proxy values this process applied earlier (e.g. the
            # proxy was closed between two checks) so child processes do not
            # inherit a dead port.
            _strip_local_proxy_vars(os.environ)
            return {
                "ok": True,
                "found": False,
                "port": None,
                "source": None,
                "socks5": False,
                "values": {},
                "detail": "没有检测到本机代理端口（PAC / 系统代理 / 环境变量都没有可用的本地端口）；"
                          "不向 Codex 注入代理变量，也不改任何全局设置",
            }
        values = build_values(info["port"], socks5=info["socks5"])
        apply_to_process(values)
        kind = "socks5" if info["socks5"] else "http"
        detail = ("当前本机代理端口 127.0.0.1:%d（来源：%s，支持 %s）；"
                  "启动 Codex 时仅向 Codex 进程注入：HTTP_PROXY/HTTPS_PROXY=http://127.0.0.1:%d、"
                  "ALL_PROXY=%s://127.0.0.1:%d、NO_PROXY=%s；不写入用户环境变量"
                  % (info["port"], info["source"], kind, info["port"], kind, info["port"],
                     NO_PROXY_VALUE))
        return {
            "ok": True,
            "found": True,
            "port": info["port"],
            "source": info["source"],
            "socks5": info["socks5"],
            "values": values,
            "detail": detail,
        }


# ------------------------------------------------------------------ legacy global variables

def _looks_local_value(name, value):
    """True if this proxy variable value points at a local proxy."""
    if not isinstance(value, str):
        return False
    upper = name.upper()
    if upper in _NO_PROXY_UPPER:
        parts = [p.strip().lower() for p in value.split(",") if p.strip()]
        return bool(parts) and all(_is_local(p) for p in parts)
    if upper in _PROXY_UPPER:
        m = re.search(r"(?:[A-Za-z0-9+.-]+://)?(\[[0-9a-fA-F:]+\]|[A-Za-z0-9.-]+):\d{1,5}", value)
        return bool(m) and _is_local(m.group(1))
    return False


def _read_environment_key(root, label):
    """Read all values under <root>\\Environment.

    Returns (entries, error): entries is [(name, value)] for proxy-related
    names; error is None on success (a missing key is an error too).
    """
    entries = []
    try:
        import winreg
    except Exception as exc:
        return entries, "无法加载 winreg：%s" % exc
    try:
        key = winreg.OpenKey(root, "Environment", 0, winreg.KEY_READ)
    except OSError as exc:
        return entries, "读取%s环境变量失败：%s" % (label, exc)
    try:
        index = 0
        while True:
            try:
                name, value, _value_type = winreg.EnumValue(key, index)
            except OSError:
                break
            index += 1
            if isinstance(name, str) and name.upper() in (_PROXY_UPPER | _NO_PROXY_UPPER):
                entries.append((name, value))
    finally:
        try:
            key.Close()
        except Exception:
            pass
    return entries, None


def check_global_environment():
    """Inspect persistent user/system environments for local-proxy leftovers.

    Detects proxy variables that an older guard version (or anyone else) wrote
    user-wide and that point at a local proxy. Those would also be inherited by
    DSH, the proxy client and other programs, so they are reported (never
    changed here).

    Returns {checked, polluted, entries, scopes, errors}; polluted is the list
    of variable names that should be cleaned and scopes maps each name to the
    scope it was found in ("用户" / "系统").
    """
    polluted = []
    polluted_upper = set()
    entries = {}
    scope_map = {}
    errors = []
    try:
        import winreg
    except Exception as exc:
        return {"checked": False, "polluted": [], "entries": {}, "scopes": {},
                "errors": ["无法加载 winreg：%s" % exc]}
    user_scope_ok = False
    scopes = (("用户", winreg.HKEY_CURRENT_USER), ("系统", winreg.HKEY_LOCAL_MACHINE))
    for label, root in scopes:
        items, error = _read_environment_key(root, label)
        if error:
            # A missing system key is unusual but harmless; the user scope is the one
            # that matters for the guard's legacy writes.
            if label == "用户":
                errors.append(error)
            continue
        if label == "用户":
            user_scope_ok = True
        for name, value in items:
            entries.setdefault(name.upper(), value)
            scope_map.setdefault(name.upper(), label)
            if _looks_local_value(name, value) and name.upper() not in polluted_upper:
                polluted.append(name)
                polluted_upper.add(name.upper())
    return {
        "checked": user_scope_ok,
        "polluted": polluted,
        "entries": entries,
        "scopes": scope_map,
        "errors": errors,
    }


def clean_global_environment():
    """Delete local-proxy variables left in HKCU\\Environment by older versions.

    Only the eight known names are considered, and only when their value points
    at a local proxy (127.0.0.1 / localhost / ::1, or a local-only NO_PROXY);
    values pointing at a remote proxy are left untouched. System-level
    (HKLM) variables are never touched. After deleting, WM_SETTINGCHANGE is
    broadcast so Explorer and newly started programs drop the stale values.

    Returns {ok, removed, errors, detail}; never raises.
    """
    removed = []
    errors = []
    try:
        import winreg
    except Exception as exc:
        return {"ok": False, "removed": [], "errors": ["无法加载 winreg：%s" % exc],
                "detail": "无法清理：%s" % exc}
    try:
        key = winreg.OpenKey(
            winreg.HKEY_CURRENT_USER, "Environment", 0,
            winreg.KEY_READ | winreg.KEY_SET_VALUE,
        )
    except OSError as exc:
        return {"ok": False, "removed": [], "errors": ["打不开注册表 HKCU\\Environment：%s" % exc],
                "detail": "清理失败：打不开 HKCU\\Environment（%s）" % exc}
    try:
        targets = []
        index = 0
        while True:
            try:
                name, value, _value_type = winreg.EnumValue(key, index)
            except OSError:
                break
            index += 1
            if (isinstance(name, str)
                    and name.upper() in (_PROXY_UPPER | _NO_PROXY_UPPER)
                    and _looks_local_value(name, value)):
                targets.append(name)
        for name in targets:
            try:
                winreg.DeleteValue(key, name)
                removed.append(name)
            except OSError as exc:
                errors.append("删除 %s 失败：%s" % (name, exc))
    finally:
        try:
            key.Close()
        except Exception:
            pass

    if removed:
        for name in list(os.environ.keys()):
            upper = name.upper()
            if upper in (_PROXY_UPPER | _NO_PROXY_UPPER) and _looks_local_value(
                    name, os.environ.get(name, "")):
                os.environ.pop(name, None)
        _broadcast_setting_change()

    if removed:
        detail = "已清理用户级全局代理变量：" + "、".join(removed)
        if errors:
            detail += "；另有失败：" + "；".join(errors)
    elif errors:
        detail = "清理失败：" + "；".join(errors)
    else:
        detail = "用户级环境变量里没有需要清理的本地代理变量"
    return {"ok": not errors, "removed": removed, "errors": errors, "detail": detail}


def _broadcast_setting_change():
    """Tell Explorer and other top-level windows the environment changed."""
    try:
        import ctypes
        HWND_BROADCAST = 0xFFFF
        WM_SETTINGCHANGE = 0x001A
        SMTO_ABORTIFHUNG = 0x0002
        result = ctypes.c_ulong()
        ctypes.windll.user32.SendMessageTimeoutW(
            HWND_BROADCAST, WM_SETTINGCHANGE, 0, "Environment",
            SMTO_ABORTIFHUNG, 3000, ctypes.byref(result),
        )
    except Exception:
        pass
