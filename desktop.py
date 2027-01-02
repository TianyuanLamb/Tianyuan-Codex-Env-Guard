# -*- coding: utf-8 -*-
"""TianYuan Codex Startup Network Environment Check - desktop edition (native Tkinter window, no browser needed).

(Formerly "TianYuan Environment Guard", renamed on 2026-12-27.)

Run `python desktop.py` to start.
The detection core is reused from server/detect.py; the window colors and rounded corners
are controlled centrally by the palette constants in this file. Emote images are read from
web/images, and the latest result is saved as latest_check.json.
Only the Python standard library (Tkinter) is required; Pillow is used only to resize
the emote images, and the app still runs without it.
"""

from __future__ import annotations

import json
import os
import sys
import threading
import time

FROZEN = bool(getattr(sys, "frozen", False))
HERE = os.path.dirname(os.path.abspath(__file__))
RESOURCE_ROOT = getattr(sys, "_MEIPASS", HERE)
SERVER_DIR = os.path.join(HERE, "server")
if not FROZEN and SERVER_DIR not in sys.path:
    sys.path.insert(0, SERVER_DIR)

import detect  # noqa: E402  detection core


def safe_print(*args, **kwargs):
    """After packaging as a windowed program, stdout may be None; keep log printing from breaking the flow."""
    try:
        print(*args, **kwargs)
    except Exception:
        pass

try:
    import tkinter as tk
    import tkinter.font as tkfont
except Exception as _exc:  # a few stripped-down Python builds ship without Tkinter
    try:
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, "缺少 Tkinter，没法打开桌面窗口。\n请重装 Python 时勾选 tcl/tk and IDLE。", "恬鸢Codex启动网络环境检测", 0x10)
    except Exception:
        pass
    raise SystemExit(1)

try:
    from PIL import Image, ImageTk
    HAS_PIL = True
except Exception:
    HAS_PIL = False

# ---------------------------------------------------------------- palette
BG = "#fbf8f2"
CARD = "#ffffff"
TEXT = "#3f3a34"
MUTED = "#9c958b"
LINE = "#f0e7dc"
ORANGE = "#f2a06b"
ORANGE_DEEP = "#e8894d"
ORANGE_SOFT = "#fdeade"
GREEN = "#7cc5a4"
GREEN_DEEP = "#5aae8c"
GREEN_SOFT = "#e2f3ea"
RED = "#e07b7b"
RED_SOFT = "#fbe6e6"
RED_TEXT = "#b95353"
BLUE_SOFT = "#e8f0fa"
BLUE_TEXT = "#4a79a8"
NEUTRAL_SOFT = "#f7f3ec"

IMG_DIR = os.path.join(RESOURCE_ROOT, "web", "images")
EMOTE_FILES = {
    "loading": "emote-37-check.png",
    "happy": "emote-02-happy.png",
    "confused": "emote-04-confused.png",
    "sorry": "emote-12-sorry.png",
    "crying": "emote-06-crying.png",
}

CODEX_TEXT = {
    "opened": ("Codex 已打开", "ok"),
    "blocked": ("已拦下 Codex", "bad"),
    "dry_run": ("演练模式", "warn"),
    "error": ("打开失败", "bad"),
}

WIN_WIDTH = 900


# ---------------------------------------------------------------- rounded corners

def _round_rect(canvas, x1, y1, x2, y2, radius, **kwargs):
    radius = max(0, min(radius, (x2 - x1) / 2, (y2 - y1) / 2))
    points = [
        x1 + radius, y1, x2 - radius, y1,
        x2, y1, x2, y1 + radius,
        x2, y2 - radius, x2, y2,
        x2 - radius, y2, x1 + radius, y2,
        x1, y2, x1, y2 - radius,
        x1, y1 + radius, x1, y1,
    ]
    return canvas.create_polygon(points, smooth=True, **kwargs)


# ---------------------------------------------------------------- small widgets

class Pill(tk.Canvas):
    """Pill-shaped label."""

    def __init__(self, master, text, fg=TEXT, fill=NEUTRAL_SOFT, parent_bg=CARD, font=None):
        super().__init__(master, bg=parent_bg, highlightthickness=0, bd=0)
        self._text = text
        self._fg = fg
        self._fill = fill
        self._font = font
        self._render()

    def _render(self):
        f = self._font
        text_w = f.measure(self._text)
        line_h = f.metrics("linespace")
        w = text_w + 22
        h = line_h + 6
        self.configure(width=w, height=h)
        self.delete("all")
        _round_rect(self, 0, 0, w - 1, h - 1, h / 2, fill=self._fill, outline="")
        self.create_text(w / 2, h / 2, text=self._text, fill=self._fg, font=f)


class Chip(tk.Canvas):
    """Pill with a status dot (top bar)."""

    COLORS = {
        "ok": (GREEN_SOFT, GREEN_DEEP, GREEN),
        "warn": (ORANGE_SOFT, ORANGE_DEEP, ORANGE),
        "bad": (RED_SOFT, RED_TEXT, RED),
    }

    def __init__(self, master, parent_bg=BG, font=None):
        super().__init__(master, bg=parent_bg, highlightthickness=0, bd=0)
        self._font = font
        self._kind = "warn"
        self._text = "检测中…"
        self._render()

    def set(self, kind, text):
        self._kind = kind if kind in self.COLORS else "warn"
        self._text = text
        self._render()

    def _render(self):
        fill, fg, dot = self.COLORS[self._kind]
        f = self._font
        w = f.measure(self._text) + 36
        h = f.metrics("linespace") + 8
        self.configure(width=w, height=h)
        self.delete("all")
        _round_rect(self, 0, 0, w - 1, h - 1, h / 2, fill=fill, outline="")
        cy = h / 2
        self.create_oval(11, cy - 3.5, 18, cy + 3.5, fill=dot, outline="")
        self.create_text(24, cy, anchor="w", text=self._text, fill=fg, font=f)


class RoundButton(tk.Canvas):
    """Rounded button: the primary one is orange, the secondary one is green, both fade when disabled."""

    def __init__(self, master, text, command, kind="primary", parent_bg=CARD, font=None,
                 width=120, height=34):
        super().__init__(master, bg=parent_bg, highlightthickness=0, bd=0)
        self._text = text
        self._command = command
        self._kind = kind
        self._font = font
        self._width = width
        self._height = height
        self._enabled = True
        self._hover = False
        self.configure(cursor="hand2")
        self.bind("<Button-1>", self._on_click)
        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)
        self._render()

    def set_enabled(self, enabled):
        if self._enabled != enabled:
            self._enabled = enabled
            self.configure(cursor="hand2" if enabled else "arrow")
            self._render()

    def _on_enter(self, _event):
        if self._enabled:
            self._hover = True
            self._render()

    def _on_leave(self, _event):
        if self._hover:
            self._hover = False
            self._render()

    def _on_click(self, _event):
        if self._enabled and self._command:
            self._command()

    def _render(self):
        f = self._font
        w = max(self._width, f.measure(self._text) + 36)
        h = self._height
        self.configure(width=w, height=h)
        self.delete("all")
        if not self._enabled:
            fill, fg = "#f1ece4", MUTED
        elif self._kind == "primary":
            fill, fg = ("#f6b184" if self._hover else ORANGE), "#ffffff"
        elif self._kind == "green":
            fill, fg = ("#8fd0b2" if self._hover else GREEN), "#ffffff"
        else:
            fill, fg = ("#faf6ef" if self._hover else CARD), TEXT
        _round_rect(self, 0, 0, w - 1, h - 1, 11, fill=fill, outline="")
        self.create_text(w / 2, h / 2, text=self._text, fill=fg, font=f)


class RoundCard(tk.Frame):
    """White rounded card: a Canvas draws the rounded background, content goes into body, and the height grows with the content."""

    def __init__(self, master, pad=22, radius=18, fill=CARD, border=LINE, bg=BG):
        super().__init__(master, bg=bg)
        self._pad = pad
        self._radius = radius
        self._fill = fill
        self._border = border
        self._size = (0, 0)
        self._bg_item = None
        self.canvas = tk.Canvas(self, bg=bg, highlightthickness=0, bd=0, height=60)
        self.canvas.pack(fill="both", expand=True)
        self.body = tk.Frame(self.canvas, bg=fill)
        self._win = self.canvas.create_window(pad, pad, anchor="nw", window=self.body)
        self.canvas.bind("<Configure>", self._on_canvas)
        self.body.bind("<Configure>", self._on_body)

    def _on_body(self, _event):
        height = self.body.winfo_reqheight() + self._pad * 2
        if int(self.canvas.cget("height")) != height:
            self.canvas.configure(height=height)

    def _on_canvas(self, event):
        w, h = event.width, event.height
        if w < 4 or h < 4:
            return
        self.canvas.itemconfigure(self._win, width=max(1, w - self._pad * 2))
        if (w, h) == self._size:
            return
        self._size = (w, h)
        if self._bg_item is not None:
            self.canvas.delete(self._bg_item)
        self._bg_item = _round_rect(
            self.canvas, 1, 1, w - 1, h - 1, self._radius,
            fill=self._fill, outline=self._border, width=1,
        )
        self.canvas.tag_lower(self._bg_item)


# ---------------------------------------------------------------- main window

class GuardApp:
    def __init__(self, root, dry_run=False, shot_path=None):
        self.root = root
        self.dry_run = dry_run
        self.shot_path = shot_path
        self.shot_done = False
        self.launched = False
        self.busy = False
        self.result = None
        self._cleanup_note = ""
        self._images = {}
        self._placed = False
        self._alpha = 0.0
        self._alpha_job = None
        self._smooth_timer = False
        self._transition_token = 0
        self._load_fonts()
        self._build_ui()
        # Build the UI transparent first, then fade in once the first layout settles; the check starts only after the fade-in, so startup does not compete with the first frame.
        self.root.after(80, self._begin_startup)

    # ------------------------------------------------------------ fonts / images
    def _load_fonts(self):
        family = "Microsoft YaHei UI"
        try:
            families = set(tkfont.families(self.root))
            if family not in families:
                family = "Microsoft YaHei" if "Microsoft YaHei" in families else "Segoe UI"
        except Exception:
            pass
        self.font = {
            "body": tkfont.Font(family=family, size=10),
            "title": tkfont.Font(family=family, size=14, weight="bold"),
            "brand": tkfont.Font(family=family, size=12, weight="bold"),
            "small": tkfont.Font(family=family, size=9),
            "tiny": tkfont.Font(family=family, size=9),
            "cardhead": tkfont.Font(family=family, size=11, weight="bold"),
            "item": tkfont.Font(family=family, size=10, weight="bold"),
            "button": tkfont.Font(family=family, size=10, weight="bold"),
        }

    def emote_photo(self, key, size, bg):
        cache_key = (key, size, bg)
        if cache_key in self._images:
            return self._images[cache_key]
        path = os.path.join(IMG_DIR, EMOTE_FILES.get(key, EMOTE_FILES["loading"]))
        photo = None
        try:
            if HAS_PIL:
                src = Image.open(path).convert("RGBA").resize((size, size), Image.LANCZOS)
                base = Image.new("RGBA", (size, size), bg)
                base.alpha_composite(src)
                photo = ImageTk.PhotoImage(base)
            else:
                p = tk.PhotoImage(file=path)
                factor = max(1, int(round(p.width() / float(size))))
                if factor > 1:
                    p = p.subsample(factor)
                photo = p
        except Exception:
            photo = None
        self._images[cache_key] = photo
        return photo

    # ------------------------------------------------------------ building the UI
    def _build_ui(self):
        root = self.root
        root.title("恬鸢Codex启动网络环境检测")
        root.configure(bg=BG)
        self._apply_alpha(0.0)  # hide the window while building the UI so the first frame does not flash
        try:
            root.iconbitmap(os.path.join(IMG_DIR, "favicon.ico"))
        except Exception:
            pass
        root.resizable(False, False)

        main = tk.Frame(root, bg=BG)
        main.pack(fill="both", expand=True, padx=26, pady=22)

        # brand bar
        bar = tk.Frame(main, bg=BG)
        bar.pack(fill="x", pady=(0, 14))
        brand = tk.Frame(bar, bg=BG)
        brand.pack(side="left")
        tk.Label(brand, text="恬鸢Codex启动网络环境检测", bg=BG, fg=TEXT,
                 font=self.font["brand"], anchor="w").pack(anchor="w")
        tk.Label(brand, text="CODEX ENV GUARD", bg=BG, fg=MUTED,
                 font=self.font["tiny"], anchor="w").pack(anchor="w")
        self.top_chip = Chip(bar, parent_bg=BG, font=self.font["small"])
        self.top_chip.pack(side="right")

        # verdict card
        verdict_card = RoundCard(main)
        verdict_card.pack(fill="x")
        body = verdict_card.body
        self.verdict_emote = tk.Label(body, bg=CARD)
        self.verdict_emote.pack(side="left", anchor="n", padx=(0, 16))
        actions = tk.Frame(body, bg=CARD)
        actions.pack(side="right", anchor="n")
        self.btn_check = RoundButton(
            actions, "重新检测", lambda: self.run_check(open_mode=False),
            kind="primary", parent_bg=CARD, font=self.font["button"], width=132,
        )
        self.btn_check.pack(pady=(0, 8))
        self.btn_clean = RoundButton(
            actions, "清理全局代理", self.run_cleanup,
            kind="ghost", parent_bg=CARD, font=self.font["button"], width=132,
        )
        self.btn_clean.pack(pady=(0, 8))
        self.btn_clean.set_enabled(False)
        self.btn_open = RoundButton(
            actions, "打开 Codex", lambda: self.run_check(open_mode=True),
            kind="green", parent_bg=CARD, font=self.font["button"], width=132,
        )
        self.btn_open.pack()
        col = tk.Frame(body, bg=CARD)
        col.pack(side="left", fill="x", expand=True)
        self.verdict_title = tk.Label(col, text="正在体检…", bg=CARD, fg=TEXT,
                                      font=self.font["title"], anchor="w")
        self.verdict_title.pack(fill="x", anchor="w")
        self.verdict_desc = tk.Label(
            col, text="先看看网络出口和 OpenAI 端点通不通。", bg=CARD, fg=MUTED,
            font=self.font["body"], anchor="w", justify="left", wraplength=430,
        )
        self.verdict_desc.pack(fill="x", anchor="w", pady=(2, 8))
        self.pill_row = tk.Frame(col, bg=CARD)
        self.pill_row.pack(fill="x")

        # check items card
        items_card = RoundCard(main)
        items_card.pack(fill="x", pady=(14, 0))
        ibody = items_card.body
        head = tk.Frame(ibody, bg=CARD)
        head.pack(fill="x", pady=(0, 4))
        tk.Label(head, text="检测条目", bg=CARD, fg=TEXT,
                 font=self.font["cardhead"]).pack(side="left")
        self.checked_label = tk.Label(head, text="", bg=CARD, fg=MUTED, font=self.font["tiny"])
        self.checked_label.pack(side="right")
        self.items_frame = tk.Frame(ibody, bg=CARD)
        self.items_frame.pack(fill="x")
        self.advice_label = tk.Label(
            ibody, text="", bg=CARD, fg=ORANGE_DEEP, font=self.font["small"],
            anchor="w", justify="left", wraplength=740,
        )

        tk.Label(main, text="只在本机运行 · 检测结果不外传", bg=BG, fg=MUTED,
                 font=self.font["tiny"]).pack(pady=(16, 0))

        self._render_loading()
        self.root.update_idletasks()
        self._fit_window()

    # ------------------------------------------------------------ window size
    def _fit_window(self):
        self.root.update_idletasks()
        w = WIN_WIDTH
        h = max(120, self.root.winfo_reqheight())
        sw = self.root.winfo_screenwidth()
        sh = self.root.winfo_screenheight()
        if not self._placed:
            self._placed = True
            x = max(0, (sw - w) // 2)
            y = max(0, (sh - h) // 2 - 24)
        else:
            x = self.root.winfo_x()
            y = self.root.winfo_y()
        # the window grows once the result arrives: clamp it so the bottom edge stays off the taskbar
        x = max(0, min(x, sw - w))
        y = max(0, min(y, sh - h - 96))
        self.root.geometry("%dx%d+%d+%d" % (w, h, x, y))

    # ------------------------------------------------------------ fade in / fade out
    def _apply_alpha(self, value):
        """Whole-window opacity (Windows Tk supports -alpha; silently ignored where unsupported)."""
        try:
            self.root.attributes("-alpha", max(0.0, min(1.0, float(value))))
        except Exception:
            pass

    def _begin_smooth_timer(self):
        """Raise the system timer resolution to 1ms so after-animation frames are more evenly spaced (only during animation)."""
        if self._smooth_timer:
            return
        try:
            import ctypes
            ctypes.windll.winmm.timeBeginPeriod(1)
            self._smooth_timer = True
        except Exception:
            pass

    def _end_smooth_timer(self):
        if not self._smooth_timer:
            return
        self._smooth_timer = False
        try:
            import ctypes
            ctypes.windll.winmm.timeEndPeriod(1)
        except Exception:
            pass

    def _cancel_alpha_job(self):
        if self._alpha_job is not None:
            try:
                self.root.after_cancel(self._alpha_job)
            except Exception:
                pass
            self._alpha_job = None
        self._end_smooth_timer()

    def _fade_to(self, target, duration_ms, on_done=None):
        """Smoothly fade to the target opacity: smoothstep easing, about 12ms per frame during the animation."""
        self._cancel_alpha_job()
        start = self._alpha
        distance = abs(target - start)
        if distance < 0.01 or duration_ms <= 0:
            self._alpha = target
            self._apply_alpha(target)
            if on_done:
                on_done()
            return
        duration = max(0.04, (duration_ms / 1000.0) * distance)
        t0 = time.perf_counter()
        self._begin_smooth_timer()

        def step():
            self._alpha_job = None
            k = min(1.0, (time.perf_counter() - t0) / duration)
            eased = k * k * (3.0 - 2.0 * k)
            value = start + (target - start) * eased
            self._alpha = value
            self._apply_alpha(value)
            if k < 1.0:
                self._alpha_job = self.root.after(12, step)
            else:
                self._alpha = target
                self._apply_alpha(target)
                self._end_smooth_timer()
                if on_done:
                    on_done()

        step()

    def _begin_startup(self):
        # let the first frame draw the whole UI before changing opacity, so it does not compete with the first render
        self.root.update_idletasks()
        self._fade_to(1.0, 300, on_done=self._start_initial_check)

    def _start_initial_check(self):
        if self.busy:
            return
        self.busy = True
        threading.Thread(target=self._worker, args=(False,), daemon=True).start()

    def _transition(self, render, on_shown=None):
        """Fade out -> swap content (layout changes while transparent, so no visible jump) -> fade in; on_shown fires after the fade-in."""
        self._transition_token += 1
        token = self._transition_token

        def swap():
            if token != self._transition_token:
                return
            render()
            self._fit_window()
            self.root.update_idletasks()

            def shown():
                if token == self._transition_token and on_shown:
                    on_shown()

            self._fade_to(1.0, 280, on_done=shown)

        self._fade_to(0.0, 130, on_done=swap)

    # ------------------------------------------------------------ rendering
    @staticmethod
    def _clear(frame):
        for child in frame.winfo_children():
            child.destroy()

    def _set_emote(self, key):
        verdict = self.emote_photo(key, 88, CARD)
        if verdict is not None:
            self.verdict_emote.configure(image=verdict)

    def _set_buttons(self, check_enabled, open_enabled, clean_enabled=False):
        self.btn_check.set_enabled(check_enabled)
        self.btn_open.set_enabled(open_enabled)
        self.btn_clean.set_enabled(clean_enabled)

    def _render_loading(self):
        self._set_emote("loading")
        self.top_chip.set("warn", "检测中…")
        self.verdict_title.configure(text="正在体检…")
        self.verdict_desc.configure(text="在看出网络出口在哪、OpenAI 端点通不通。")
        self._clear(self.pill_row)
        self.checked_label.configure(text="")
        self._clear(self.items_frame)
        tk.Label(self.items_frame, text="正在逐项检测，稍等一下……", bg=CARD, fg=MUTED,
                 font=self.font["body"], anchor="w").pack(fill="x", pady=12)
        self.advice_label.configure(text="")
        self.advice_label.pack_forget()
        self._set_buttons(False, False)

    def _render_item(self, item):
        if self.items_frame.winfo_children():
            tk.Frame(self.items_frame, bg=LINE, height=1).pack(fill="x")
        status = item.get("status")
        if status not in ("ok", "warn", "fail"):
            status = "fail"
        soft, deep, mark = {
            "ok": (GREEN_SOFT, GREEN_DEEP, "✓"),
            "warn": (ORANGE_SOFT, ORANGE_DEEP, "!"),
            "fail": (RED_SOFT, RED, "✕"),
        }[status]
        pill_fg = {"ok": GREEN_DEEP, "warn": ORANGE_DEEP, "fail": RED_TEXT}[status]
        pill_fill = {"ok": GREEN_SOFT, "warn": ORANGE_SOFT, "fail": RED_SOFT}[status]

        row = tk.Frame(self.items_frame, bg=CARD)
        row.pack(fill="x", pady=9)
        icon = tk.Canvas(row, width=30, height=30, bg=CARD, highlightthickness=0)
        icon.pack(side="left", anchor="n")
        _round_rect(icon, 0, 0, 29, 29, 9, fill=soft, outline="")
        icon.create_text(15, 15, text=mark, fill=deep, font=self.font["item"])

        pill = Pill(row, item.get("label") or status, fg=pill_fg, fill=pill_fill,
                    parent_bg=CARD, font=self.font["small"])
        pill.pack(side="right", anchor="n", padx=(8, 0), pady=(2, 0))

        mid = tk.Frame(row, bg=CARD)
        mid.pack(side="left", fill="x", expand=True, padx=(12, 0))
        tk.Label(mid, text=item.get("title") or "", bg=CARD, fg=TEXT,
                 font=self.font["item"], anchor="w").pack(fill="x")
        tk.Label(mid, text=item.get("detail") or "", bg=CARD, fg=MUTED,
                 font=self.font["small"], anchor="w", justify="left",
                 wraplength=560).pack(fill="x")

    def _render_result(self, result):
        passed = bool(result.get("pass"))
        login = result.get("login") or {}
        login_ok = bool(login.get("ok"))
        self._set_emote(result.get("icon") or "loading")
        self.top_chip.set("ok" if passed else "bad", "环境正常" if passed else "环境异常")
        verdict = result.get("verdict") or {}
        self.verdict_title.configure(text=verdict.get("title") or "")
        self.verdict_desc.configure(text=verdict.get("desc") or "")
        self.checked_label.configure(text="检测于 " + str(result.get("checked_at") or ""))

        self._clear(self.pill_row)
        pills = []
        ip_info = result.get("ip_info") or {}
        if ip_info.get("ip"):
            pills.append(("出口 " + ip_info["ip"], BLUE_TEXT, BLUE_SOFT))
        if ip_info.get("country"):
            region = " · ".join([p for p in (ip_info.get("country"), ip_info.get("region")) if p])
            pills.append((region + "（" + (ip_info.get("country_code") or "") + "）", TEXT, NEUTRAL_SOFT))
        pills.append((login.get("label") or "登录状态未知",
                      GREEN_DEEP if login_ok else ORANGE_DEEP,
                      GREEN_SOFT if login_ok else ORANGE_SOFT))
        pills.append(("环境通过" if passed else "环境不通过",
                      GREEN_DEEP if passed else RED_TEXT,
                      GREEN_SOFT if passed else RED_SOFT))
        codex = result.get("codex") or {}
        ctext, ckind = CODEX_TEXT.get(codex.get("state"), (codex.get("state") or "未知", "warn"))
        pill_colors = {
            "ok": (GREEN_DEEP, GREEN_SOFT),
            "warn": (ORANGE_DEEP, ORANGE_SOFT),
            "bad": (RED_TEXT, RED_SOFT),
        }
        cfg, cfill = pill_colors.get(ckind, (TEXT, NEUTRAL_SOFT))
        pills.append((ctext, cfg, cfill))
        # wrap automatically when there are many pills (the left text column is about 520px wide)
        small_font = self.font["small"]
        row = None
        used = 0
        for text, fg, fill in pills:
            width = small_font.measure(text) + 28
            if row is None or used + width > 520:
                row = tk.Frame(self.pill_row, bg=CARD)
                row.pack(fill="x", anchor="w", pady=(0, 4))
                used = 0
            Pill(row, text, fg=fg, fill=fill, parent_bg=CARD,
                 font=small_font).pack(side="left", padx=(0, 6))
            used += width

        self._clear(self.items_frame)
        for item in result.get("items") or []:
            self._render_item(item)

        advice = verdict.get("advice") or ""
        if self._cleanup_note:
            advice = (advice + " " + self._cleanup_note).strip()
            self._cleanup_note = ""
        if advice:
            self.advice_label.configure(text=advice)
            self.advice_label.pack(fill="x", pady=(10, 0))
        else:
            self.advice_label.pack_forget()

        global_env = (result.get("proxy") or {}).get("global") or {}
        clean_enabled = bool(global_env.get("polluted")) or not global_env.get("checked", True)
        self._set_buttons(True, passed, clean_enabled)
        self._fit_window()
        self._maybe_shot()

    def _render_error(self, message):
        self._set_emote("crying")
        self.top_chip.set("bad", "检测失败")
        self.verdict_title.configure(text="检测没跑完")
        self.verdict_desc.configure(text="检测时出了点问题，看看下面的说明，再点「重新检测」。")
        self._clear(self.pill_row)
        self.checked_label.configure(text="")
        self._clear(self.items_frame)
        row = tk.Frame(self.items_frame, bg=CARD)
        row.pack(fill="x", pady=9)
        icon = tk.Canvas(row, width=30, height=30, bg=CARD, highlightthickness=0)
        icon.pack(side="left", anchor="n")
        _round_rect(icon, 0, 0, 29, 29, 9, fill=RED_SOFT, outline="")
        icon.create_text(15, 15, text="✕", fill=RED, font=self.font["item"])
        tk.Label(row, text="检测出错了：%s" % message, bg=CARD, fg=TEXT,
                 font=self.font["body"], anchor="w", justify="left",
                 wraplength=700).pack(side="left", fill="x", expand=True, padx=(12, 0))
        self.advice_label.configure(text=message)
        self.advice_label.pack(fill="x", pady=(10, 0))
        self._set_buttons(True, False)
        self._fit_window()
        self._maybe_shot()

    # ------------------------------------------------------------ check flow
    def run_check(self, open_mode=False):
        if self.busy:
            return
        self.busy = True
        self._transition(
            self._render_loading,
            on_shown=lambda: threading.Thread(
                target=self._worker, args=(open_mode,), daemon=True
            ).start(),
        )

    def run_cleanup(self):
        if self.busy:
            return
        self.busy = True
        self._transition(
            self._render_loading,
            on_shown=lambda: threading.Thread(
                target=self._cleanup_worker, daemon=True
            ).start(),
        )

    def _cleanup_worker(self):
        try:
            res = detect.cleanup_global_proxy_env()
        except Exception as exc:
            res = {"ok": False, "removed": [], "detail": "清理失败：%s" % exc}
        self._cleanup_note = res.get("detail") or ""
        self.root.after(0, self._after_cleanup)

    def _after_cleanup(self):
        self.busy = False
        self.run_check(open_mode=False)

    def _worker(self, open_mode):
        try:
            result = detect.check_environment()
            codex = {"state": "blocked", "detail": "环境不通过，已拦下 Codex，没有打开。"}
            if result.get("pass"):
                if not open_mode and self.launched:
                    codex = {"state": "opened", "detail": "Codex 已经打开过（同一次启动不重复打开）。"}
                else:
                    launch = detect.launch_codex(dry_run=self.dry_run)
                    if launch.get("ok"):
                        if launch.get("dry_run"):
                            codex = {"state": "dry_run",
                                     "detail": "演练模式：检测通过，正式运行时会自动打开 Codex。"}
                        else:
                            self.launched = True
                            codex = {"state": "opened", "detail": launch.get("detail") or "Codex 已打开。"}
                    else:
                        codex = {"state": "error", "detail": launch.get("detail") or "打开 Codex 失败。"}
            result["codex"] = codex
            result["dry_run"] = self.dry_run
            self.result = result
            save_result(result)
            self.root.after(0, lambda: self._finish(result))
        except Exception as exc:
            err = "%s: %s" % (type(exc).__name__, exc)
            self.root.after(0, lambda: self._finish_error(err))

    def _finish(self, result):
        self.busy = False
        self._transition(lambda: self._render_result(result))

    def _finish_error(self, message):
        self.busy = False
        self._transition(lambda: self._render_error(message))

    # ------------------------------------------------------------ screenshots (for self-testing)
    def _maybe_shot(self):
        if not self.shot_path or self.shot_done:
            return
        self.shot_done = True
        self.root.after(600, self._take_shot)

    def _take_shot(self):
        # bring the window to the front before the screenshot, or other windows may cover it
        try:
            self.root.lift()
            self.root.attributes("-topmost", True)
            self.root.update()
        except Exception:
            pass
        self.root.after(250, self._grab_shot)

    def _grab_shot(self):
        try:
            self.root.update_idletasks()
            self.root.update()
            from PIL import ImageGrab
            x = self.root.winfo_rootx()
            y = self.root.winfo_rooty()
            w = self.root.winfo_width()
            h = self.root.winfo_height()
            ImageGrab.grab(bbox=(x, y, x + w, y + h)).save(self.shot_path)
            safe_print("shot saved:", self.shot_path, flush=True)
        except Exception as exc:
            safe_print("shot failed:", type(exc).__name__, exc, flush=True)
        self.root.after(100, self.root.destroy)


def app_log_dir():
    """Log directory: in source mode it is logs/ in the project; when frozen it writes to %LOCALAPPDATA%\\TianYuanEnvGuard\\logs."""
    if FROZEN:
        base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
        return os.path.join(base, "TianYuanEnvGuard", "logs")
    return os.path.join(HERE, "logs")


def save_result(result):
    try:
        data_dir = detect.DATA_DIR
        os.makedirs(data_dir, exist_ok=True)
        path = os.path.join(data_dir, "latest_check.json")
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(result, f, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
    except OSError:
        pass


# ---------------------------------------------------------------- main

def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    dry_run = "--dry-run" in argv
    shot_path = None
    for i, arg in enumerate(argv):
        if arg == "--shot" and i + 1 < len(argv):
            shot_path = argv[i + 1]
        elif arg.startswith("--shot="):
            shot_path = arg.split("=", 1)[1]

    # avoid blurry rendering on high-DPI screens
    try:
        import ctypes
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass

    root = tk.Tk()
    try:
        root.tk.call("tk", "scaling", root.winfo_fpixels("1i") / 72.0)
    except Exception:
        pass
    GuardApp(root, dry_run=dry_run, shot_path=shot_path)
    root.mainloop()
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except SystemExit:
        raise
    except Exception:
        import traceback
        err_text = traceback.format_exc()
        try:
            err_dir = app_log_dir()
            os.makedirs(err_dir, exist_ok=True)
            log_path = os.path.join(err_dir, "desktop_error_%s.txt" % time.strftime("%Y%m%d_%H%M%S"))
            with open(log_path, "w", encoding="utf-8") as f:
                f.write(err_text)
        except OSError:
            pass
        try:
            import tkinter.messagebox as messagebox
            popup = tk.Tk()
            popup.withdraw()
            messagebox.showerror("恬鸢Codex启动网络环境检测", "程序出错了，详情看日志文件。\n\n" + err_text[-600:])
            popup.destroy()
        except Exception:
            pass
        raise SystemExit(1)
