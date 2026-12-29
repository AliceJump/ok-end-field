"""Third-party distribution metadata and compatibility with the first local installation."""

from pathlib import Path

VERSION = "v3.7.0"
RELEASE_URL = "https://github.com/MaaEnd/MaaEnd/releases/download/v3.7.0/MaaEnd-win-x86_64-v3.7.0.zip"
LEGACY_PREFIX = "MaaEnd"


def installation_root(project: Path) -> Path:
    """Prefer the new layout. Reuse an existing version without moving or duplicating files."""
    current = project / "data" / "combat_720p"
    previous = project / "data" / LEGACY_PREFIX.lower()
    if not (current / VERSION).exists() and (previous / VERSION).is_dir():
        return previous
    return current
