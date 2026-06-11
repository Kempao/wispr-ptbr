from pathlib import Path


def resolve_icon_path(config: dict, fallback_icon: str | Path | None = None) -> Path | None:
    candidates: list[Path] = []
    configured = config.get("tray_icon") or config.get("icon")
    if configured:
        candidates.append(Path(str(configured)).expanduser())
    if fallback_icon:
        candidates.append(Path(fallback_icon).expanduser())
    for candidate in candidates:
        try:
            if candidate.exists():
                return candidate.resolve()
        except OSError:
            continue
    return None


def truncate_for_notification(text: str, max_chars: int = 180) -> str:
    clean = " ".join((text or "").split())
    if max_chars <= 3:
        return clean[:max_chars]
    if len(clean) <= max_chars:
        return clean
    return clean[: max_chars - 3].rstrip() + "..."
