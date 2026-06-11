from native_hotkey import HotkeyStateMachine, VK_CONTROL, VK_LWIN, WM_KEYDOWN, WM_KEYUP


def test_ctrl_then_win_starts_and_blocks_windows_key():
    sm = HotkeyStateMachine(suppress=True)

    ctrl_down = sm.handle(VK_CONTROL, WM_KEYDOWN)
    win_down = sm.handle(VK_LWIN, WM_KEYDOWN)

    assert ctrl_down.should_start is False
    assert ctrl_down.block_event is False
    assert win_down.should_start is True
    assert win_down.block_event is True


def test_releasing_windows_after_combo_stops_and_blocks_windows_release():
    sm = HotkeyStateMachine(suppress=True)
    sm.handle(VK_CONTROL, WM_KEYDOWN)
    sm.handle(VK_LWIN, WM_KEYDOWN)

    win_up = sm.handle(VK_LWIN, WM_KEYUP)

    assert win_up.should_stop is True
    assert win_up.block_event is True


def test_win_alone_is_not_blocked_or_started():
    sm = HotkeyStateMachine(suppress=True)

    win_down = sm.handle(VK_LWIN, WM_KEYDOWN)
    win_up = sm.handle(VK_LWIN, WM_KEYUP)

    assert win_down.should_start is False
    assert win_down.block_event is False
    assert win_up.should_stop is False
    assert win_up.block_event is False


def test_suppress_false_never_blocks_but_still_detects_combo():
    sm = HotkeyStateMachine(suppress=False)
    sm.handle(VK_CONTROL, WM_KEYDOWN)

    win_down = sm.handle(VK_LWIN, WM_KEYDOWN)

    assert win_down.should_start is True
    assert win_down.block_event is False
