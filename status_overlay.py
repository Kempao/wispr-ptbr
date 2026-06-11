from __future__ import annotations

import math
import os
import queue
import threading
import time
from dataclasses import dataclass


@dataclass(frozen=True)
class OverlayStyle:
    label: str
    bg: str
    fg: str = "#f8fafc"
    accent: str = "#ffffff"


STYLES: dict[str, OverlayStyle] = {
    "opening": OverlayStyle("abrindo", "#1e293b", accent="#93c5fd"),
    "recording": OverlayStyle("gravando", "#111827", accent="#ef4444"),
    "transcribing": OverlayStyle("transcrevendo", "#111827", accent="#a78bfa"),
    "done": OverlayStyle("colado", "#111827", accent="#22c55e"),
    "saved": OverlayStyle("salvo", "#111827", accent="#22c55e"),
    "cancel": OverlayStyle("sem fala", "#111827", accent="#a1a1aa"),
    "busy": OverlayStyle("ocupado", "#111827", accent="#fb923c"),
    "error": OverlayStyle("erro", "#111827", accent="#f87171"),
}


def clamp_audio_level(value: float) -> float:
    try:
        level = float(value)
    except Exception:
        return 0.0
    if level < 0:
        return 0.0
    if level > 1:
        return 1.0
    return level


class StatusOverlay:
    """Tiny no-activate Tk pill above the Windows taskbar."""

    def __init__(self, config: dict, logger):
        self.config = config
        self.logger = logger
        self.enabled = bool(config.get("overlay_enabled", True))
        self.opacity = float(config.get("overlay_opacity", 0.88))
        self.position = str(config.get("overlay_position", "bottom_center"))
        self._queue: queue.Queue[tuple] = queue.Queue()
        self._thread: threading.Thread | None = None
        self._ready = threading.Event()
        self._stopped = threading.Event()
        self._last_level_sent = 0.0

    def start(self) -> None:
        if not self.enabled or self._thread:
            return
        self._thread = threading.Thread(target=self._run, name="wispr-status-overlay", daemon=True)
        self._thread.start()
        self._ready.wait(timeout=2.0)

    def show(self, state: str, title: str | None = None, detail: str | None = None, auto_hide_seconds: float | None = None) -> None:
        if not self.enabled:
            return
        self.start()
        self._queue.put(("show", state, title, detail, auto_hide_seconds))

    def set_level(self, level: float) -> None:
        if not self.enabled:
            return
        now = time.time()
        if now - self._last_level_sent < 0.045:
            return
        self._last_level_sent = now
        self._queue.put(("level", clamp_audio_level(level)))

    def hide(self, delay_seconds: float = 0.0) -> None:
        if not self.enabled:
            return
        self._queue.put(("hide", delay_seconds))

    def open_history(self, config: dict) -> None:
        if not self.enabled:
            return
        self.start()
        self._queue.put(("history", config))

    def open_corrections(self, config: dict) -> None:
        if not self.enabled:
            return
        self.start()
        self._queue.put(("corrections", config))

    def open_dashboard(self, config: dict) -> None:
        if not self.enabled:
            return
        self.start()
        self._queue.put(("dashboard", config))

    def shutdown(self) -> None:
        if not self.enabled:
            return
        self._queue.put(("shutdown",))
        self._stopped.wait(timeout=1.5)

    def _run(self) -> None:
        try:
            import tkinter as tk
        except Exception as exc:
            self.enabled = False
            if self.logger:
                self.logger.warning("Overlay indisponível; continuando sem indicador visual: %s", exc)
            self._ready.set()
            self._stopped.set()
            return

        root = tk.Tk()
        root.withdraw()
        root.title("Wispr PT-BR Overlay")

        transparent = "#010101"
        win = tk.Toplevel(root)
        win.withdraw()
        win.overrideredirect(True)
        win.configure(bg=transparent)
        win.attributes("-topmost", True)
        try:
            win.attributes("-alpha", self.opacity)
        except Exception:
            pass
        try:
            win.attributes("-toolwindow", True)
            win.attributes("-transparentcolor", transparent)
        except Exception:
            pass

        width = int(self.config.get("overlay_width", 96))
        height = int(self.config.get("overlay_height", 32))
        margin = int(self.config.get("overlay_margin", 16))
        canvas = tk.Canvas(win, width=width, height=height, bg=transparent, highlightthickness=0, bd=0)
        canvas.pack(fill="both", expand=True)

        hwnd = None

        def apply_no_activate_style() -> None:
            nonlocal hwnd
            if os.name != "nt":
                return
            try:
                import ctypes

                hwnd = int(win.winfo_id())
                user32 = ctypes.windll.user32
                GWL_EXSTYLE = -20
                WS_EX_TOOLWINDOW = 0x00000080
                WS_EX_TOPMOST = 0x00000008
                WS_EX_NOACTIVATE = 0x08000000
                style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
                user32.SetWindowLongW(hwnd, GWL_EXSTYLE, style | WS_EX_TOOLWINDOW | WS_EX_TOPMOST | WS_EX_NOACTIVATE)
            except Exception:
                hwnd = None

        def work_area() -> tuple[int, int, int, int]:
            if os.name == "nt":
                try:
                    import ctypes

                    class RECT(ctypes.Structure):
                        _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long), ("right", ctypes.c_long), ("bottom", ctypes.c_long)]

                    rect = RECT()
                    SPI_GETWORKAREA = 0x0030
                    if ctypes.windll.user32.SystemParametersInfoW(SPI_GETWORKAREA, 0, ctypes.byref(rect), 0):
                        return rect.left, rect.top, rect.right, rect.bottom
                except Exception:
                    pass
            return 0, 0, root.winfo_screenwidth(), root.winfo_screenheight()

        def place_window() -> None:
            left, top, right, bottom = work_area()
            area_width = max(1, right - left)
            if self.position == "bottom_right":
                x = right - width - margin
            elif self.position == "bottom_left":
                x = left + margin
            else:
                x = left + max(0, (area_width - width) // 2)
            y = max(top + margin, bottom - height - margin)
            win.geometry(f"{width}x{height}+{x}+{y}")

        def show_no_activate() -> None:
            place_window()
            if os.name == "nt":
                try:
                    import ctypes

                    user32 = ctypes.windll.user32
                    prev = user32.GetForegroundWindow()
                    win.deiconify()
                    win.update_idletasks()
                    local_hwnd = hwnd or int(win.winfo_id())
                    HWND_TOPMOST = -1
                    SWP_NOSIZE = 0x0001
                    SWP_NOMOVE = 0x0002
                    SWP_NOACTIVATE = 0x0010
                    SWP_SHOWWINDOW = 0x0040
                    SW_SHOWNOACTIVATE = 4
                    user32.ShowWindow(local_hwnd, SW_SHOWNOACTIVATE)
                    user32.SetWindowPos(local_hwnd, HWND_TOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_SHOWWINDOW)
                    if prev:
                        user32.SetForegroundWindow(prev)
                    return
                except Exception:
                    pass
            win.deiconify()

        def rounded_rect(x1, y1, x2, y2, radius, **kwargs):
            points = [
                x1 + radius, y1, x2 - radius, y1, x2, y1, x2, y1 + radius,
                x2, y2 - radius, x2, y2, x2 - radius, y2, x1 + radius, y2,
                x1, y2, x1, y2 - radius, x1, y1 + radius, x1, y1,
            ]
            return canvas.create_polygon(points, smooth=True, **kwargs)

        current_state = "recording"
        current_label = STYLES["recording"].label
        hide_after_at: float | None = None
        level_history = [0.05] * 10
        visible = False
        tick = 0

        def render() -> None:
            canvas.delete("all")
            style = STYLES.get(current_state, STYLES["busy"])
            rounded_rect(0, 0, width, height, 12, fill=style.bg, outline="")
            canvas.create_oval(12, height // 2 - 5, 22, height // 2 + 5, fill=style.accent, outline="")

            wave_left = 34
            wave_center = height // 2
            bar_w = 3
            gap = 3
            values = level_history[-9:]
            if current_state == "transcribing":
                values = [0.18 + 0.48 * abs(math.sin((tick + i) / 2.2)) for i in range(9)]
            for idx, value in enumerate(values):
                h = 3 + int(clamp_audio_level(value) * 16)
                x = wave_left + idx * (bar_w + gap)
                canvas.create_line(x, wave_center - h // 2, x, wave_center + h // 2, fill=style.accent, width=bar_w, capstyle="round")

        def open_window(kind: str, cfg: dict) -> None:
            try:
                from app_windows import open_corrections_window, open_dashboard_window, open_history_window

                if kind == "history":
                    open_history_window(root, cfg)
                elif kind == "corrections":
                    open_corrections_window(root, cfg)
                else:
                    open_dashboard_window(root, cfg)
            except Exception as exc:
                if self.logger:
                    self.logger.exception("Erro ao abrir janela %s: %s", kind, exc)

        def pump() -> None:
            nonlocal hide_after_at, current_state, current_label, visible, tick, level_history
            try:
                while True:
                    item = self._queue.get_nowait()
                    action = item[0]
                    if action == "show":
                        _, state, title, _detail, auto_hide_seconds = item
                        current_state = state
                        current_label = (title or STYLES.get(state, STYLES["busy"]).label).lower()
                        hide_after_at = time.time() + float(auto_hide_seconds) if auto_hide_seconds else None
                        visible = True
                        render()
                        show_no_activate()
                    elif action == "level":
                        _, level = item
                        level_history.append(level)
                        level_history = level_history[-10:]
                    elif action == "hide":
                        _, delay_seconds = item
                        hide_after_at = time.time() + float(delay_seconds)
                    elif action == "history":
                        _, cfg = item
                        open_window("history", cfg)
                    elif action == "corrections":
                        _, cfg = item
                        open_window("corrections", cfg)
                    elif action == "dashboard":
                        _, cfg = item
                        open_window("dashboard", cfg)
                    elif action == "shutdown":
                        win.withdraw()
                        root.quit()
                        return
            except queue.Empty:
                pass

            if hide_after_at and time.time() >= hide_after_at:
                win.withdraw()
                hide_after_at = None
                visible = False
            if visible:
                tick += 1
                render()
            root.after(55, pump)

        try:
            apply_no_activate_style()
            self._ready.set()
            root.after(0, pump)
            root.mainloop()
        except Exception as exc:
            if self.logger:
                self.logger.warning("Overlay encerrado por erro: %s", exc)
        finally:
            try:
                root.destroy()
            except Exception:
                pass
            self._stopped.set()
