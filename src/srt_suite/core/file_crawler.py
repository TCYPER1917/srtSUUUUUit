from pathlib import Path

VIDEO_EXTENSIONS = {
    ".mp4", ".mkv", ".mov", ".avi", ".webm",
    ".m4v", ".ts", ".flv", ".mpg", ".mpeg", ".wmv"
}

AUDIO_EXTENSIONS = {
    ".wav", ".mp3", ".m4a", ".flac", ".ogg", ".oga", ".opus",
    ".aac", ".wma", ".aif", ".aiff", ".amr", ".mp2", ".m4b"
}

# The file dialog offers both, so the crawler must accept both.
MEDIA_EXTENSIONS = VIDEO_EXTENSIONS | AUDIO_EXTENSIONS

SUBTITLE_EXTENSIONS = {
    ".srt"
}


def normalize_path(path: Path) -> str:
    """
    Returns a cross-platform absolute POSIX-style path.
    Works safely with Windows backslashes and Linux forward slashes.
    """
    return Path(path).expanduser().resolve().as_posix()


def crawl_media(root: str, kind: str = "video") -> list[str]:
    """
    Recursive crawler.

    kind:
      - video
      - subtitle
    """
    root_path = Path(root).expanduser()
    if kind == "video":
        extensions = MEDIA_EXTENSIONS
    elif kind == "audio":
        extensions = AUDIO_EXTENSIONS
    else:
        extensions = SUBTITLE_EXTENSIONS

    try:
        if root_path.is_file():
            if root_path.suffix.lower() in extensions:
                return [normalize_path(root_path)]
            return []

        if not root_path.is_dir():
            return []

        found: list[str] = []

        for item in root_path.rglob("*"):
            try:
                if item.is_file() and item.suffix.lower() in extensions:
                    found.append(normalize_path(item))
            except (PermissionError, OSError):
                continue

        return sorted(found)

    except (PermissionError, OSError):
        return []