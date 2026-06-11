from pathlib import Path

from tray_helpers import resolve_icon_path, truncate_for_notification


def test_truncate_for_notification_keeps_short_text():
    assert truncate_for_notification("texto curto", 20) == "texto curto"


def test_truncate_for_notification_adds_ellipsis():
    assert truncate_for_notification("abcdefghijklmnopqrstuvwxyz", 10) == "abcdefg..."


def test_resolve_icon_path_prefers_existing_configured_icon(tmp_path):
    configured = tmp_path / "custom.ico"
    configured.write_bytes(b"icon")
    fallback = tmp_path / "fallback.ico"
    fallback.write_bytes(b"fallback")

    assert resolve_icon_path({"tray_icon": str(configured)}, fallback) == configured


def test_resolve_icon_path_falls_back_when_config_missing(tmp_path):
    fallback = tmp_path / "fallback.ico"
    fallback.write_bytes(b"fallback")

    assert resolve_icon_path({}, fallback) == fallback


def test_resolve_icon_path_returns_none_when_nothing_exists(tmp_path):
    assert resolve_icon_path({"tray_icon": str(tmp_path / "missing.ico")}, tmp_path / "fallback.ico") is None
