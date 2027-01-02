# -*- coding: utf-8 -*-
"""TianYuan Codex startup network environment check - detection core
(formerly "TianYuan Environment Guard").

Uses only the Python 3.9+ standard library; no third-party packages.
Before probing, the active local proxy port is detected and Codex's proxy
environment variables (HTTP_PROXY / HTTPS_PROXY / ALL_PROXY / NO_PROXY, both
cases) are prepared. They are injected ONLY into the Codex process tree when
launching it (first login or re-login included) - never written to the user or
system environment, so DSH, the proxy client and other programs are not
affected. Persistent local-proxy variables left user-wide by older versions are
reported as a reminder item (never blocks) and can be cleaned up. The item is
reported as a reminder that never blocks.
Checks (the first four decide whether Codex may launch; the last three are
informational and never change the verdict):
  1. Exit IP lookup (queries ipwho.is / ipapi.co / ip-api.com in order)
  2. Whether the exit region is supported by OpenAI (known-blocked list first;
     the official supported-country list is authoritative)
  3. OpenAI auth endpoint reachability (auth.openai.com)
  4. OpenAI API endpoint reachability (api.openai.com; a 401 without a key
     still counts as reachable)
  5. Codex login state (read-only from %USERPROFILE%\\.codex\\auth.json)
  6. Whether the system time zone matches the exit region (informational only)
  7. Exit stability, compared with the last successfully looked-up exit
     (informational only)

Data layout: source mode keeps exit_history.json in server/data; the packaged
build writes to %LOCALAPPDATA%\\TianYuanEnvGuard\\data. The legacy
Chinese-named history file from the old layout (LEGACY_HISTORY_PATH) is read
as a fallback for backward compatibility.
"""

from __future__ import annotations

import base64
import json
import os
import re
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

import proxy_env

CODEX_HOME = os.environ.get("CODEX_HOME") or os.path.join(os.path.expanduser("~"), ".codex")

# Exit history is stored on this machine only, for comparison with the last
# successfully looked-up exit.
def _data_dir() -> str:
    """Return the data directory.

    Source mode uses server/data (which holds exit_history.json). The packaged
    exe writes to %LOCALAPPDATA%\\TianYuanEnvGuard\\data instead, never into the
    install directory. The legacy Chinese-named history file from the old
    layout (LEGACY_HISTORY_PATH) is read as a fallback for backward compatibility.
    """
    if getattr(sys, "frozen", False):
        base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
        return os.path.join(base, "TianYuanEnvGuard", "data")
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")


DATA_DIR = _data_dir()
HISTORY_PATH = os.path.join(DATA_DIR, "exit_history.json")
LEGACY_HISTORY_PATH = os.path.join(os.path.dirname(DATA_DIR), "数据", "出口历史.json")
HISTORY_LIMIT = 30
_HISTORY_LOCK = threading.Lock()

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
TIMEOUT = 6.0

# OpenAI's officially published list of unsupported countries/regions (the
# official supported list is authoritative)
UNSUPPORTED = {
    "AF": "阿富汗",
    "BY": "白俄罗斯",
    "CN": "中国大陆",
    "HK": "中国香港",
    "MO": "中国澳门",
    "CU": "古巴",
    "IR": "伊朗",
    "KP": "朝鲜",
    "RU": "俄罗斯",
    "SY": "叙利亚",
}

AUTH_URL = "https://auth.openai.com/.well-known/openid-configuration"
API_URL = "https://api.openai.com/v1/models"

# AppID used to launch the Codex desktop app (Windows Store package OpenAI.Codex)
CODEX_AUMID = r"shell:AppsFolder\OpenAI.Codex_2p2nqsd0c76g0!App"


# ------------------------------------------------------------------ helpers

def _fetch(url: str, timeout: float = TIMEOUT) -> dict:
    """GET a URL without raising; always return a uniform status dict."""
    req = urllib.request.Request(
        url, headers={"User-Agent": USER_AGENT, "Accept": "application/json, */*"}
    )
    t0 = time.time()
    try:
        # Build a fresh opener each call so proxy variables synced at run time
        # (HTTP_PROXY / HTTPS_PROXY / NO_PROXY) are picked up immediately.
        opener = urllib.request.build_opener()
        with opener.open(req, timeout=timeout) as resp:
            body = resp.read(65536)
            return {
                "status": resp.status,
                "body": body,
                "error": None,
                "elapsed": round(time.time() - t0, 2),
            }
    except urllib.error.HTTPError as exc:
        try:
            body = exc.read(8192)
        except Exception:
            body = b""
        return {
            "status": exc.code,
            "body": body,
            "error": "HTTP %s" % exc.code,
            "elapsed": round(time.time() - t0, 2),
        }
    except Exception as exc:  # timeouts, DNS, TLS and connection resets all land here
        return {
            "status": None,
            "body": b"",
            "error": "%s: %s" % (type(exc).__name__, exc),
            "elapsed": round(time.time() - t0, 2),
        }


def _offset_minutes(value) -> int | None:
    """Normalize +08:00 / +0800 / seconds into minutes."""
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return int(round(value / 60))
    match = re.match(r"^([+-])(\d{1,2}):?(\d{2})?$", str(value).strip())
    if not match:
        return None
    sign = -1 if match.group(1) == "-" else 1
    return sign * (int(match.group(2)) * 60 + int(match.group(3) or 0))


def _local_offset_minutes() -> int | None:
    return _offset_minutes(time.strftime("%z"))


def _fmt_offset(minutes: int | None) -> str:
    if minutes is None:
        return "未知"
    sign = "+" if minutes >= 0 else "-"
    minutes = abs(minutes)
    return "UTC%s%02d:%02d" % (sign, minutes // 60, minutes % 60)


def _json_body(body: bytes) -> dict:
    data = json.loads(body.decode("utf-8", "replace"))
    if not isinstance(data, dict):
        raise ValueError("返回的不是 JSON 对象")
    return data


# ------------------------------------------------------------------ IP geolocation

def _parse_ipwho(body: bytes) -> dict:
    data = _json_body(body)
    if not data.get("success"):
        raise ValueError(data.get("message") or "ipwho.is 查询失败")
    tz = data.get("timezone") or {}
    conn = data.get("connection") or {}
    return {
        "ip": data.get("ip") or "",
        "country_code": (data.get("country_code") or "").upper(),
        "country": data.get("country") or "",
        "region": data.get("region") or "",
        "city": data.get("city") or "",
        "isp": conn.get("isp") or conn.get("org") or "",
        "tz_id": tz.get("id") or "",
        # ipwho.is names this field utc ("+08:00"); some versions return
        # utc_offset / offset (seconds)
        "tz_offset": _offset_minutes(tz.get("utc_offset") or tz.get("utc") or tz.get("offset")),
    }


def _parse_ipapico(body: bytes) -> dict:
    data = _json_body(body)
    if data.get("error"):
        raise ValueError(str(data.get("reason") or "ipapi.co 查询失败"))
    return {
        "ip": data.get("ip") or "",
        "country_code": (data.get("country_code") or "").upper(),
        "country": data.get("country_name") or "",
        "region": data.get("region") or "",
        "city": data.get("city") or "",
        "isp": data.get("org") or "",
        "tz_id": data.get("timezone") or "",
        "tz_offset": _offset_minutes(data.get("utc_offset")),
    }


def _parse_ipapi(body: bytes) -> dict:
    data = _json_body(body)
    if data.get("status") != "success":
        raise ValueError(data.get("message") or "ip-api.com 查询失败")
    return {
        "ip": data.get("query") or "",
        "country_code": (data.get("countryCode") or "").upper(),
        "country": data.get("country") or "",
        "region": data.get("regionName") or "",
        "city": data.get("city") or "",
        "isp": data.get("isp") or "",
        "tz_id": data.get("timezone") or "",
        "tz_offset": _offset_minutes(data.get("offset")),
    }


IP_SOURCES = [
    ("ipwho.is", "https://ipwho.is/", _parse_ipwho),
    ("ipapi.co", "https://ipapi.co/json/", _parse_ipapico),
    (
        "ip-api.com",
        "http://ip-api.com/json/?lang=zh-CN&fields=status,message,country,countryCode,"
        "regionName,city,timezone,offset,isp,query",
        _parse_ipapi,
    ),
]


def lookup_ip() -> dict:
    """Query the IP geolocation services in turn; use the first success."""
    errors = []
    for name, url, parser in IP_SOURCES:
        res = _fetch(url)
        if res["status"] and 200 <= res["status"] < 300:
            try:
                data = parser(res["body"])
                if not data.get("ip"):
                    raise ValueError("没有返回 IP")
                data["source"] = name
                return {"ok": True, "data": data, "errors": errors}
            except Exception as exc:
                errors.append("%s: %s" % (name, exc))
        else:
            errors.append("%s: %s" % (name, res["error"] or ("HTTP %s" % res["status"])))
    return {"ok": False, "data": None, "errors": errors}


# ------------------------------------------------------------------ exit stability (history comparison)

def _load_history():
    for path in (HISTORY_PATH, LEGACY_HISTORY_PATH):
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                data = data.get("entries") or []
            if not isinstance(data, list):
                continue
            return [e for e in data if isinstance(e, dict) and e.get("ip")]
        except Exception:
            continue
    return []


def _save_history(entries):
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
        tmp = HISTORY_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"entries": entries[-HISTORY_LIMIT:]}, f, ensure_ascii=False, indent=2)
        os.replace(tmp, HISTORY_PATH)
    except OSError:
        pass


def compare_and_record_ip(geo: dict) -> dict:
    """Record this exit and compare it with the last entry that had a different IP.

    The same exit IP only updates its timestamp and is not appended again, so
    the history cannot be filled up by one exit. Returns a hint item for local
    display only; any exception here never affects the detection verdict.
    """
    snap = {
        "checked_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "ip": geo.get("ip") or "",
        "country_code": (geo.get("country_code") or "").upper(),
        "country": geo.get("country") or "",
        "region": geo.get("region") or "",
        "city": geo.get("city") or "",
        "isp": geo.get("isp") or "",
    }
    if not snap["ip"]:
        return {
            "key": "ip_history",
            "title": "出口稳定性",
            "status": "warn",
            "label": "未知",
            "detail": "这次没拿到出口 IP，没法对比历史；下次查到后再记录",
        }

    prev = None
    prev_time = ""
    try:
        with _HISTORY_LOCK:
            entries = _load_history()
            if entries:
                prev = dict(entries[-1])
                prev_time = prev.get("checked_at") or ""
            if prev and prev.get("ip") == snap["ip"]:
                prev.update(snap)
                entries[-1] = prev
            else:
                entries.append(snap)
            _save_history(entries[-HISTORY_LIMIT:])
    except Exception:
        return {
            "key": "ip_history",
            "title": "出口稳定性",
            "status": "warn",
            "label": "未记录",
            "detail": "本机历史文件读写出错，这次不做对比；不影响前面的检测结论",
        }

    title = "出口稳定性"
    if prev is None:
        return {
            "key": "ip_history",
            "title": title,
            "status": "ok",
            "label": "首次记录",
            "detail": "已记下本次出口 %s；下次检测会自动对比是否变化（只在本机记录）" % snap["ip"],
        }

    if prev.get("ip") == snap["ip"]:
        return {
            "key": "ip_history",
            "title": title,
            "status": "ok",
            "label": "与上次一致",
            "detail": "出口 IP 没变（%s）；上次记录于 %s" % (snap["ip"], prev_time or "上次"),
        }

    changed = []
    prev_country = prev.get("country_code") or ""
    if prev_country and prev_country != snap["country_code"]:
        return {
            "key": "ip_history",
            "title": title,
            "status": "warn",
            "label": "地区变化",
            "detail": "上次是 %s（%s），这次是 %s（%s）；跨地区切换风险更高，尽量固定在一个支持地区"
                      % (prev.get("ip") or "?", prev_country or "?",
                         snap["ip"], snap["country_code"] or "?"),
        }

    prev_isp, cur_isp = prev.get("isp") or "", snap.get("isp") or ""
    prev_region, cur_region = prev.get("region") or "", snap.get("region") or ""
    prev_city, cur_city = prev.get("city") or "", snap.get("city") or ""
    same_isp = bool(prev_isp) and prev_isp == cur_isp
    same_area = (bool(prev_region) and prev_region == cur_region) or (
        bool(prev_city) and prev_city == cur_city
    )
    if prev_isp and not same_isp:
        changed.append("运营商 %s → %s" % (prev_isp, cur_isp or "未知"))
    if prev_region and prev_region != cur_region:
        changed.append("地区 %s → %s" % (prev_region, cur_region or "未知"))
    if prev_city and prev_city != cur_city and cur_city:
        changed.append("城市 %s → %s" % (prev_city, cur_city))

    if same_isp and same_area:
        return {
            "key": "ip_history",
            "title": title,
            "status": "ok",
            "label": "同地区内变动",
            "detail": "出口 IP 变了（%s → %s），但还在同一地区、同一家运营商（%s）；住宅动态 IP 属于常见情况"
                      % (prev.get("ip") or "?", snap["ip"], cur_isp or "未知"),
        }

    what = "；".join(changed) if changed else "地区与运营商信息不全"
    return {
        "key": "ip_history",
        "title": title,
        "status": "warn",
        "label": "同地区内变动",
        "detail": "出口 IP 变了（%s → %s）；同国家/地区但换了线路：%s。频繁更换可能触发验证码，尽量固定常用出口"
                  % (prev.get("ip") or "?", snap["ip"], what),
    }


# ------------------------------------------------------------------ Codex login

def _jwt_payload(token: str) -> dict:
    try:
        part = token.split(".")[1]
        part += "=" * (-len(part) % 4)
        data = json.loads(base64.urlsafe_b64decode(part).decode("utf-8", "replace"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def inspect_codex_login() -> dict:
    """Read ~/.codex/auth.json to determine the Codex login state (read-only)."""
    path = os.path.join(CODEX_HOME, "auth.json")
    if not os.path.isfile(path):
        return {
            "state": "signed_out",
            "ok": False,
            "label": "未登录",
            "detail": "没有找到 auth.json，先打开一次 Codex 登录",
        }
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            raise ValueError("不是对象")
    except Exception as exc:
        return {
            "state": "error",
            "ok": False,
            "label": "读取失败",
            "detail": "auth.json 读不出来：%s" % exc,
        }

    tokens = data.get("tokens") or {}
    access = tokens.get("access_token") or ""
    refresh = tokens.get("refresh_token") or ""
    mode = data.get("auth_mode") or ""

    if not access and not refresh:
        if data.get("OPENAI_API_KEY"):
            return {
                "state": "api_key",
                "ok": True,
                "label": "API Key",
                "detail": "API Key 模式：走 platform.openai.com 的额度，和网页订阅分开算",
            }
        return {
            "state": "signed_out",
            "ok": False,
            "label": "未登录",
            "detail": "auth.json 里没有令牌，先打开一次 Codex 登录",
        }

    exp = _jwt_payload(access).get("exp") or _jwt_payload(tokens.get("id_token") or "").get("exp")
    now = time.time()
    expired = bool(exp) and exp < now
    when = datetime.fromtimestamp(exp).strftime("%m-%d %H:%M") if exp else ""
    mode_text = "ChatGPT 账号" if mode == "chatgpt" else (mode or "ChatGPT 账号")

    if expired:
        return {
            "state": "expired",
            "ok": False,
            "label": "已过期",
            "detail": "%s · 访问令牌 %s 已过期，打开 Codex 时会自动刷新；刷新失败就要重新登录" % (mode_text, when),
        }

    left = ""
    if exp:
        minutes = int((exp - now) // 60)
        if minutes >= 2880:
            left = "（还有约 %d 天）" % (minutes // 1440)
        elif minutes >= 120:
            left = "（还有约 %d 小时）" % (minutes // 60)
        elif minutes >= 0:
            left = "（还有 %d 分钟）" % minutes
    return {
        "state": "signed_in",
        "ok": True,
        "label": "已登录",
        "detail": "%s 已授权 · 访问令牌 %s 到期%s" % (mode_text, when, left),
    }


# ------------------------------------------------------------------ endpoint checks

def probe_auth_endpoint() -> dict:
    res = _fetch(AUTH_URL)
    status = res["status"]
    if status == 200:
        return {"status": "ok", "label": "可达", "detail": "auth.openai.com/.well-known/openid-configuration → HTTP 200 · %.1f 秒" % res["elapsed"]}
    if status == 403:
        return {"status": "fail", "label": "被拒绝", "detail": "auth.openai.com 返回 403，像是从被限制的地区访问"}
    if status:
        return {"status": "fail", "label": "异常", "detail": "auth.openai.com 返回 HTTP %s" % status}
    return {"status": "fail", "label": "不可达", "detail": "连不上 auth.openai.com：%s" % res["error"]}


def probe_api_endpoint() -> dict:
    res = _fetch(API_URL)
    status = res["status"]
    if status in (200, 401):
        note = "（未带密钥返回 401，属正常，说明端点可达）" if status == 401 else ""
        return {"status": "ok", "label": "可达", "detail": "api.openai.com/v1/models → HTTP %s%s · %.1f 秒" % (status, note, res["elapsed"])}
    if status == 403:
        return {"status": "fail", "label": "被拒绝", "detail": "api.openai.com 返回 403，像是从被限制的地区访问"}
    if status:
        return {"status": "fail", "label": "异常", "detail": "api.openai.com 返回 HTTP %s" % status}
    return {"status": "fail", "label": "不可达", "detail": "连不上 api.openai.com：%s" % res["error"]}


# ------------------------------------------------------------------ summary

def _pick_icon(passed: bool, login_ok: bool) -> str:
    if passed:
        return "happy" if login_ok else "confused"
    return "sorry" if login_ok else "crying"


def check_environment() -> dict:
    """Run all checks and return the result dict consumed by the frontend."""
    # Detect the current local proxy port and apply it to THIS process only
    # (the guard's own probes need it). Nothing is written to the user or
    # system environment; Codex gets the variables when the guard launches it.
    proxy_sync = proxy_env.prepare_proxy_env()
    global_env = proxy_env.check_global_environment()
    polluted = list(global_env.get("polluted") or [])

    with ThreadPoolExecutor(max_workers=3) as pool:
        fut_ip = pool.submit(lookup_ip)
        fut_auth = pool.submit(probe_auth_endpoint)
        fut_api = pool.submit(probe_api_endpoint)
        ip_result = fut_ip.result()
        auth_res = fut_auth.result()
        api_res = fut_api.result()

    items = []

    # 0. Proxy env isolation (informational; reminder only, never blocks)
    if not global_env.get("checked"):
        why = "；".join(global_env.get("errors") or []) or "读不到用户环境变量"
        proxy_item = {
            "key": "proxy_env",
            "title": "代理环境变量隔离",
            "status": "warn",
            "label": "检查失败",
            "detail": "无法确认用户级环境变量里有没有代理残留：%s。可以点「清理全局代理变量」手动清一次。" % why,
        }
    elif polluted:
        pairs = []
        polluted_scopes = global_env.get("scopes") or {}
        for name in polluted:
            value = global_env.get("entries", {}).get(name.upper(), "")
            if len(value) > 60:
                value = value[:57] + "..."
            scope = "系统级 " if polluted_scopes.get(name.upper()) == "系统" else ""
            pairs.append("%s%s=%s" % (scope, name, value))
        proxy_item = {
            "key": "proxy_env",
            "title": "代理环境变量隔离",
            "status": "warn",
            "label": "发现全局残留",
            "detail": ("环境变量里发现指向本机代理的变量（%s）：它们会被 DSH、代理软件和其他新程序一起继承，"
                       "代理不可用时会把这些程序一起带进死端口。点「清理全局代理变量」只删除用户级的这类变量；"
                       "标注「系统级」的需管理员手动删除。" % "、".join(pairs)),
        }
    elif proxy_sync["found"]:
        proxy_item = {
            "key": "proxy_env",
            "title": "代理环境变量隔离",
            "status": "ok",
            "label": "全局干净",
            "detail": ("用户/系统环境变量里没有本机代理变量，不影响 DSH 等程序；启动 Codex 时才单独注入进程环境。"
                       "%s" % proxy_sync["detail"]),
        }
    else:
        proxy_item = {
            "key": "proxy_env",
            "title": "代理环境变量隔离",
            "status": "warn",
            "label": "未检测到端口",
            "detail": proxy_sync["detail"],
        }
    items.append(proxy_item)

    # 1. Exit IP
    geo = ip_result["data"] if ip_result["ok"] else None
    if geo:
        detail = "出口 IP %s · 来源 %s" % (geo["ip"], geo.get("source") or "?")
        ip_item = {"key": "ip_lookup", "title": "出口 IP 查询", "status": "ok", "label": "正常", "detail": detail}
    else:
        reason = "；".join(ip_result["errors"])[:200] or "三个查询源都没回答"
        geo = {"ip": "", "country_code": "", "country": "", "region": "", "city": "", "isp": "",
               "tz_id": "", "tz_offset": None}
        ip_item = {"key": "ip_lookup", "title": "出口 IP 查询", "status": "fail", "label": "失败",
                   "detail": "查不到出口 IP：%s" % reason}
    items.append(ip_item)

    # 2. Exit region
    code = (geo.get("country_code") or "").upper()
    region_parts = [p for p in (geo.get("country"), geo.get("region"), geo.get("isp")) if p]
    if not code:
        region_item = {"key": "region", "title": "出口地区支持", "status": "fail", "label": "未知",
                       "detail": "拿不到出口地区，没法判断是否在支持范围"}
    elif code in UNSUPPORTED:
        region_item = {"key": "region", "title": "出口地区支持", "status": "fail", "label": "不支持",
                       "detail": "%s（%s）不在 OpenAI 支持地区内；已知不支持地区：%s"
                                 % (" · ".join(region_parts), code, UNSUPPORTED[code])}
    else:
        region_item = {"key": "region", "title": "出口地区支持", "status": "ok", "label": "支持",
                       "detail": "%s（%s）不在已知不支持名单里；最终以 OpenAI 官方支持列表为准"
                                 % (" · ".join(region_parts), code)}
    items.append(region_item)

    # 3 / 4. OpenAI endpoints
    items.append({"key": "auth_endpoint", "title": "OpenAI 认证端点", **auth_res})
    items.append({"key": "api_endpoint", "title": "OpenAI API 端点", **api_res})

    # 5. Codex login
    login = inspect_codex_login()
    login_item = {
        "key": "codex_login",
        "title": "Codex 登录状态",
        "status": "ok" if login["ok"] else "warn",
        "label": login["label"],
        "detail": login["detail"],
    }
    items.append(login_item)

    # 6. Time zone consistency (informational only, never blocks)
    local_min = _local_offset_minutes()
    ip_min = geo.get("tz_offset")
    if ip_min is None:
        tz_item = {"key": "timezone", "title": "系统时区与出口一致", "status": "warn", "label": "未知",
                   "detail": "系统 %s · 出口时区未知（%s）" % (_fmt_offset(local_min), geo.get("tz_id") or "没查出来")}
    elif local_min is not None and local_min == ip_min:
        tz_item = {"key": "timezone", "title": "系统时区与出口一致", "status": "ok", "label": "一致",
                   "detail": "系统 %s · 出口 %s · %s" % (_fmt_offset(local_min), _fmt_offset(ip_min), geo.get("tz_id") or "")}
    else:
        tz_item = {"key": "timezone", "title": "系统时区与出口一致", "status": "warn", "label": "不一致",
                   "detail": "系统 %s · 出口 %s（%s）；时区对不上容易被风控盯上，能改就改" %
                             (_fmt_offset(local_min), _fmt_offset(ip_min), geo.get("tz_id") or "")}
    items.append(tz_item)

    # 7. Exit stability (compared with the previous run; informational only,
    #    never blocks)
    history_item = compare_and_record_ip(geo)
    items.append(history_item)

    blocking = [it for it in items if it["key"] in ("ip_lookup", "region", "auth_endpoint", "api_endpoint")]
    passed = all(it["status"] == "ok" for it in blocking)
    icon = _pick_icon(passed, login["ok"])

    # User-facing copy
    advice_parts = []
    if not passed:
        for it in blocking:
            if it["status"] != "ok":
                if it["key"] == "ip_lookup":
                    advice_parts.append("查不到出口 IP：先确认网络能正常上网。")
                elif it["key"] == "region":
                    advice_parts.append("出口地区不在支持范围：把网络切到支持地区（登录和每次使用时都要保持），再点「重新检测」。")
                elif it["key"] == "auth_endpoint":
                    advice_parts.append("认证端点不通或被 403 拒绝：检查网络出口与 DNS，确认能访问 auth.openai.com。")
                elif it["key"] == "api_endpoint":
                    advice_parts.append("API 端点不通或被 403 拒绝：检查网络出口与 DNS，确认能访问 api.openai.com。")
    if not login["ok"] and passed:
        advice_parts.append("环境放行后打开 Codex，用 ChatGPT 账号登录一次就行。")
    if history_item["status"] == "warn" and geo.get("ip"):
        advice_parts.append("出口有变化：尽量固定常用出口，别在短时间内频繁切换。")
    if polluted:
        scopes = global_env.get("scopes") or {}
        user_names = [n for n in polluted if scopes.get(n.upper()) != "系统"]
        system_names = [n for n in polluted if scopes.get(n.upper()) == "系统"]
        if user_names:
            advice_parts.append("发现用户级全局代理变量（%s）：会把 DSH 等程序一起带进代理，点「清理全局代理变量」清掉。"
                                % "、".join(user_names))
        if system_names:
            advice_parts.append("发现系统级全局代理变量（%s）：需要管理员手动删除，否则仍会影响新程序。"
                                % "、".join(system_names))
    elif not global_env.get("checked"):
        advice_parts.append("读不了用户环境变量，没法确认有没有全局代理残留，可以点「清理全局代理变量」试一次。")
    elif not proxy_sync["found"]:
        advice_parts.append("没检测到本机代理端口：Codex 启动时不会注入代理（TUN/全局模式可忽略）；"
                            "用本地端口代理的先打开代理软件再检测。")

    if passed and login["ok"]:
        title = "环境正常，已放行"
        desc = "出口在支持地区，OpenAI 端点都能通。Codex 已放行。"
    elif passed:
        title = "环境正常，但还没登录"
        desc = "出口没问题，Codex 已放行；打开后用 ChatGPT 账号登录一次。"
    else:
        title = "环境有问题，已拦下 Codex"
        desc = "出口不满足要求，这次没有打开 Codex。处理完后点「重新检测」。"
    advice = " ".join(advice_parts)

    return {
        "checked_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "pass": passed,
        "icon": icon,
        "verdict": {"title": title, "desc": desc, "advice": advice},
        "ip_info": geo,
        "login": login,
        "proxy": dict(proxy_sync, **{"global": global_env}),
        "items": items,
    }


# ------------------------------------------------------------------ launch Codex

def _find_codex_aumid() -> str:
    """Fallback: find the OpenAI.Codex AppID from the Start menu (the default constant usually suffices)."""
    try:
        cmd = [
            "powershell", "-NoProfile", "-Command",
            "(Get-StartApps | Where-Object { $_.AppID -like '*OpenAI.Codex*' } | "
            "Select-Object -First 1).AppID",
        ]
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=8, check=False)
        appid = (out.stdout or "").strip()
        if appid:
            return "shell:AppsFolder\\" + appid
    except Exception:
        pass
    return CODEX_AUMID


_CODEX_CACHE = {"dir_tried": False, "dir": None, "exe_tried": False, "exe": None}
_CODEX_EXE_NAMES = ("ChatGPT.exe", "Codex.exe", "OpenAI Codex.exe", "OpenAI.Codex.exe")
_CODEX_EXE_SKIP = ("update", "unins", "crash", "helper", "ffmpeg", "webview", "elevate",
                   "squirrel", "setup", "install")
_LAUNCH_SETTLE = 1.0


def _codex_install_dir():
    """Locate the OpenAI.Codex MSIX package folder (cached; None if not found)."""
    if _CODEX_CACHE["dir_tried"]:
        return _CODEX_CACHE["dir"]
    _CODEX_CACHE["dir_tried"] = True
    folder = ""
    # 1. Current-user AppModel package repository (fast, no subprocess).
    try:
        import winreg
        base = (r"Software\Classes\Local Settings\Software\Microsoft\Windows"
                r"\CurrentVersion\AppModel\Repository\Packages")
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, base)
        try:
            index = 0
            while True:
                try:
                    sub = winreg.EnumKey(key, index)
                except OSError:
                    break
                index += 1
                if not sub.startswith("OpenAI.Codex_"):
                    continue
                try:
                    sk = winreg.OpenKey(key, sub)
                    try:
                        value = winreg.QueryValueEx(sk, "PackageRootFolder")[0]
                    finally:
                        sk.Close()
                except OSError:
                    value = ""
                if isinstance(value, str) and value:
                    folder = value
                    break
        finally:
            key.Close()
    except Exception:
        folder = ""
    # 2. PowerShell Get-AppxPackage as a fallback.
    if not folder:
        try:
            cmd = ["powershell", "-NoProfile", "-Command",
                   "(Get-AppxPackage -Name 'OpenAI.Codex' | Select-Object -First 1).InstallLocation"]
            out = subprocess.run(cmd, capture_output=True, text=True, timeout=10, check=False)
            value = (out.stdout or "").strip()
            if value and os.path.isdir(value):
                folder = value
        except Exception:
            pass
    _CODEX_CACHE["dir"] = folder or None
    return _CODEX_CACHE["dir"]


def _find_codex_exe():
    """Find the Codex desktop executable inside the MSIX package folder."""
    if _CODEX_CACHE["exe_tried"]:
        return _CODEX_CACHE["exe"]
    _CODEX_CACHE["exe_tried"] = True
    folder = _codex_install_dir()
    exe = None
    if folder:
        # Prefer the known executable names, at the package root and one level down.
        for name in _CODEX_EXE_NAMES:
            path = os.path.join(folder, name)
            try:
                if os.path.isfile(path):
                    exe = path
                    break
            except OSError:
                pass
        if not exe:
            try:
                for entry in sorted(os.listdir(folder)):
                    sub = os.path.join(folder, entry)
                    if not os.path.isdir(sub):
                        continue
                    for name in _CODEX_EXE_NAMES:
                        path = os.path.join(sub, name)
                        if os.path.isfile(path):
                            exe = path
                            break
                    if exe:
                        break
            except OSError:
                pass
        if not exe:
            # Last resort: the largest-looking non-helper .exe directly in the package.
            try:
                found = []
                for entry in os.listdir(folder):
                    if not entry.lower().endswith(".exe"):
                        continue
                    low = entry.lower()
                    if any(token in low for token in _CODEX_EXE_SKIP):
                        continue
                    path = os.path.join(folder, entry)
                    if os.path.isfile(path):
                        found.append(path)
                if found:
                    exe = sorted(found)[0]
            except OSError:
                pass
    _CODEX_CACHE["exe"] = exe
    return exe


def _running_codex_exe():
    """Return the exe path of a running Codex package process ('' if none/unknown)."""
    try:
        cmd = ["powershell", "-NoProfile", "-Command",
               "Get-CimInstance Win32_Process -ErrorAction SilentlyContinue | "
               "Where-Object { $_.ExecutablePath -and $_.ExecutablePath -match 'OpenAI\\.Codex' } | "
               "Select-Object -First 1 -ExpandProperty ExecutablePath"]
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=10, check=False)
        return (out.stdout or "").strip()
    except Exception:
        return ""


def cleanup_global_proxy_env() -> dict:
    """Delete legacy user-wide proxy variables pointing at local proxies."""
    return proxy_env.clean_global_environment()


def launch_codex(dry_run: bool = False) -> dict:
    """Launch the Codex desktop app with proxy variables injected into Codex only.

    dry_run only simulates the launch. The proxy port is re-detected right
    before the launch (first login / re-login included) and the eight variables
    are passed only to the Codex child process tree. The user/system
    environment is never written here, so DSH and other apps stay unaffected.
    """
    if dry_run:
        return {"ok": True, "dry_run": True, "detail": "演练模式：这次不真正打开 Codex"}

    proxy = proxy_env.prepare_proxy_env()
    env = proxy_env.build_child_env(proxy["values"])
    if proxy["found"]:
        note = "已只向 Codex 进程注入代理 127.0.0.1:%d" % proxy["port"]
    else:
        note = "没检测到本机代理端口，未注入代理（TUN/全局模式可忽略）"

    # A running instance keeps the environment it was started with. Do not
    # silently write user-wide variables to work around that.
    if _running_codex_exe():
        try:
            subprocess.Popen(["explorer.exe", CODEX_AUMID], close_fds=True)
        except Exception:
            pass
        return {
            "ok": True,
            "dry_run": False,
            "detail": "Codex 已在运行（窗口已唤起）；它的代理环境在启动时已固定，"
                      "要换成当前端口请完全退出 Codex 后再由守卫打开（%s）" % note,
        }

    exe = _find_codex_exe()
    launch_error = ""
    if exe:
        try:
            proc = subprocess.Popen(
                [exe], env=env, cwd=os.path.dirname(exe), close_fds=True
            )
        except Exception as exc:
            launch_error = "直接启动 Codex 失败：%s" % exc
        else:
            time.sleep(_LAUNCH_SETTLE)
            if proc.poll() is None:
                return {"ok": True, "dry_run": False,
                        "detail": "Codex 已打开（%s；不写全局环境变量）" % note}
            launch_error = "Codex 直接启动后立刻退出（返回码 %s）" % proc.returncode
    else:
        launch_error = "找不到 Codex 的安装位置"

    # Fallback: activate the MSIX app via Explorer. Explorer does not receive
    # our injected environment, so Codex gets no proxy variables this way; we
    # tell the user honestly instead of writing global variables.
    try:
        subprocess.Popen(["explorer.exe", CODEX_AUMID], close_fds=True)
        return {"ok": True, "dry_run": False,
                "detail": "已通过系统激活器打开 Codex（%s）；这种方式无法注入代理环境变量，"
                          "若 Codex 连不上请检查代理或改用 TUN/系统代理" % launch_error}
    except Exception as exc:
        try:
            subprocess.Popen(["explorer.exe", _find_codex_aumid()], close_fds=True)
            return {"ok": True, "dry_run": False,
                    "detail": "已通过系统激活器打开 Codex（兜底 AppID；%s）；未能注入代理环境变量"
                              % launch_error}
        except Exception:
            return {"ok": False, "dry_run": False, "detail": "打不开 Codex：%s" % exc}
