"""Only one manager identity. Keep its password hash outside source control."""
import os
from pathlib import Path

MANAGER_USERNAME = "Gowda"
LOCAL_HASH = Path(__file__).resolve().parent / "instance" / "manager.hash"


def manager_hash():
    configured = os.getenv("PG_MANAGER_HASH", "").strip()
    if configured:
        return configured
    if LOCAL_HASH.is_file():
        return LOCAL_HASH.read_text(encoding="ascii").strip()
    return ""


def require_manager_hash():
    value = manager_hash()
    if not value.startswith(("scrypt:", "pbkdf2:")) or value.count("$") != 2:
        raise RuntimeError("Configure PG_MANAGER_HASH or run the local manager setup first.")
    return value
