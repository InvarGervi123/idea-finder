import os
from pathlib import Path

from idea_finder.vault import read_secret


def secret(name: str) -> str | None:
    vault_path = os.getenv(f"{name}_VAULT")
    if vault_path:
        return read_secret(vault_path)
    path = os.getenv(f"{name}_FILE")
    if path:
        return Path(path).read_text(encoding="utf-8").strip() or None
    return os.getenv(name)
