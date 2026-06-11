from __future__ import annotations

import ctypes
import threading
from dataclasses import dataclass
from typing import Callable


VK_CONTROL = 0x11
VK_LCONTROL = 0xA2
VK_RCONTROL = 0xA3
VK_LWIN = 0x5B
VK_RWIN = 0x5C

WM_KEYDOWN = 0x0100
WM_KEYUP = 0x0101
WM_SYSKEYDOWN = 0x0104
WM_SYSKEYUP = 0x0105
WM_QUIT = 0x0012
WH_KEYBOARD_LL = 13
HC_ACTION = 0

CTRL_VKS = {VK_CONTROL, VK_LCONTROL, VK_RCONTROL}
WIN_VKS = {VK_LWIN, VK_RWIN}
KEYDOWN_MESSAGES = {WM_KEYDOWN, WM_SYSKEYDOWN}
KEYUP_MESSAGES = {WM_KEYUP, WM_SYSKEYUP}


@dataclass(frozen=True)
class HotkeyTransition:
    should_start: bool = False
    should_stop: bool = False
    block_event: bool = False
    ctrl_down: bool = False
    win_down: bool = False
    combo_started: bool = False


class HotkeyStateMachine:
    """Pure Ctrl+Win state machine used by the native low-level hook."""

    def __init__(self, suppress: bool = True):
        self.suppress = suppress
        self.ctrl_down = False
        self.win_down = False
        self.combo_started = False

    def handle(self, vk_code: int, message: int) -> HotkeyTransition:
        is_ctrl = int(vk_code) in CTRL_VKS
        is_win = int(vk_code) in WIN_VKS
        is_down = int(message) in KEYDOWN_MESSAGES
        is_up = int(message) in KEYUP_MESSAGES
        if not is_ctrl and not is_win:
            return HotkeyTransition(ctrl_down=self.ctrl_down, win_down=self.win_down, combo_started=self.combo_started)

        was_combo_started = self.combo_started
        if is_ctrl:
            self.ctrl_down = is_down if not is_up else False
        if is_win:
            self.win_down = is_down if not is_up else False

        combo_down = self.ctrl_down and self.win_down
        should_start = False
        should_stop = False

        if combo_down and not self.combo_started:
            self.combo_started = True
            should_start = True

        if is_up and was_combo_started and not combo_down:
            should_stop = True

        block_event = bool(self.suppress and is_win and (self.ctrl_down or combo_down or self.combo_started or was_combo_started))

        if should_stop:
            self.combo_started = False

        return HotkeyTransition(
            should_start=should_start,
            should_stop=should_stop,
            block_event=block_event,
            ctrl_down=self.ctrl_down,
            win_down=self.win_down,
            combo_started=self.combo_started,
        )


class KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [
        ("vkCode", ctypes.c_ulong),
        ("scanCode", ctypes.c_ulong),
        ("flags", ctypes.c_ulong),
        ("time", ctypes.c_ulong),
        ("dwExtraInfo", ctypes.c_void_p),
    ]


class MSG(ctypes.Structure):
    _fields_ = [
        ("hwnd", ctypes.c_void_p),
        ("message", ctypes.c_uint),
        ("wParam", ctypes.c_size_t),
        ("lParam", ctypes.c_ssize_t),
        ("time", ctypes.c_ulong),
        ("pt_x", ctypes.c_long),
        ("pt_y", ctypes.c_long),
    ]


class NativeCtrlWinHotkey:
    """Windows low-level keyboard hook that can actually block the Windows key.

    The Python `keyboard` library can detect Ctrl+Win but may still let the shell see
    Win key up/down, which opens Start/Search. This hook returns 1 for Win events
    while Ctrl+Win is active so Windows Search does not receive the shortcut.
    """

    def __init__(
        self,
        *,
        on_start: Callable[[str], None],
        on_stop: Callable[[str], None],
        on_state: Callable[[bool, bool, bool], None] | None = None,
        suppress: bool = True,
        logger=None,
        log_events: bool = False,
    ):
        self.on_start = on_start
        self.on_stop = on_stop
        self.on_state = on_state
        self.logger = logger
        self.log_events = log_events
        self.machine = HotkeyStateMachine(suppress=suppress)
        self._thread: threading.Thread | None = None
        self._thread_id = 0
        self._hook = None
        self._callback_ref = None
        self._ready = threading.Event()
        self._stopped = threading.Event()

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._thread = threading.Thread(target=self._run, name="wispr-native-hotkey", daemon=True)
        self._thread.start()
        if not self._ready.wait(timeout=3.0):
            raise RuntimeError("Timeout ao iniciar hook nativo Ctrl+Win")
        if not self._hook:
            raise RuntimeError("Hook nativo Ctrl+Win não foi instalado")

    def stop(self) -> None:
        if not self._thread:
            return
        try:
            if self._thread_id:
                ctypes.windll.user32.PostThreadMessageW(self._thread_id, WM_QUIT, 0, 0)
        except Exception:
            pass
        self._stopped.wait(timeout=2.0)

    def _run(self) -> None:
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        HOOKPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, ctypes.c_int, ctypes.c_size_t, ctypes.c_void_p)
        user32.SetWindowsHookExW.argtypes = [ctypes.c_int, HOOKPROC, ctypes.c_void_p, ctypes.c_ulong]
        user32.SetWindowsHookExW.restype = ctypes.c_void_p
        user32.CallNextHookEx.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_size_t, ctypes.c_void_p]
        user32.CallNextHookEx.restype = ctypes.c_ssize_t
        user32.UnhookWindowsHookEx.argtypes = [ctypes.c_void_p]
        user32.UnhookWindowsHookEx.restype = ctypes.c_int
        user32.GetMessageW.argtypes = [ctypes.POINTER(MSG), ctypes.c_void_p, ctypes.c_uint, ctypes.c_uint]
        user32.GetMessageW.restype = ctypes.c_int
        user32.TranslateMessage.argtypes = [ctypes.POINTER(MSG)]
        user32.DispatchMessageW.argtypes = [ctypes.POINTER(MSG)]
        kernel32.GetCurrentThreadId.restype = ctypes.c_ulong
        kernel32.GetModuleHandleW.argtypes = [ctypes.c_wchar_p]
        kernel32.GetModuleHandleW.restype = ctypes.c_void_p
        self._thread_id = kernel32.GetCurrentThreadId()

        def callback(n_code, w_param, l_param):
            try:
                if n_code == HC_ACTION:
                    event = ctypes.cast(l_param, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
                    transition = self.machine.handle(int(event.vkCode), int(w_param))
                    if self.on_state:
                        self.on_state(transition.ctrl_down, transition.win_down, transition.combo_started)
                    if self.log_events and self.logger:
                        self.logger.info(
                            "Native hotkey event: vk=%s msg=%s ctrl=%s win=%s combo=%s start=%s stop=%s block=%s",
                            int(event.vkCode), int(w_param), transition.ctrl_down, transition.win_down,
                            transition.combo_started, transition.should_start, transition.should_stop, transition.block_event,
                        )
                    if transition.should_start:
                        threading.Thread(target=self.on_start, args=(f"native vk={int(event.vkCode)} down",), daemon=True).start()
                    if transition.should_stop:
                        self.on_stop("hotkey released")
                    if transition.block_event:
                        return 1
            except Exception as exc:
                if self.logger:
                    self.logger.exception("Erro no hook nativo Ctrl+Win: %s", exc)
            return user32.CallNextHookEx(self._hook, n_code, w_param, l_param)

        self._callback_ref = HOOKPROC(callback)
        ctypes.set_last_error(0)
        self._hook = user32.SetWindowsHookExW(WH_KEYBOARD_LL, self._callback_ref, kernel32.GetModuleHandleW(None), 0)
        if not self._hook and self.logger:
            self.logger.error("SetWindowsHookExW falhou; GetLastError=%s", ctypes.get_last_error())
        self._ready.set()
        if not self._hook:
            self._stopped.set()
            return
        if self.logger:
            self.logger.info("Hook nativo Ctrl+Win instalado com supressão da tecla Windows.")
        msg = MSG()
        try:
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))
        finally:
            try:
                if self._hook:
                    user32.UnhookWindowsHookEx(self._hook)
            finally:
                self._hook = None
                self._stopped.set()
