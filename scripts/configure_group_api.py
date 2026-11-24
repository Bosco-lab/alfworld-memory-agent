"""Locally save the group key with hidden input; no API request."""
from getpass import getpass
import os
from pathlib import Path
import re
import sys


def main():
    root = Path(__file__).resolve().parents[1]
    target = root / ".env"
    if target.exists():
        print(".env already exists; left unchanged. Edit it locally if necessary.")
        return 1
    if not sys.stdin.isatty():
        print("Run this script in your own interactive WSL terminal.")
        return 1
    key = getpass("Group DashScope API key (hidden): ").strip()
    if not key or any(c.isspace() for c in key) or any(c in key for c in "'\"#\\"):
        print("Invalid key format. No file written.")
        return 1
    text = (root / ".env.example").read_text(encoding="utf-8")
    text = re.sub(r"^DASHSCOPE_API_KEY=.*$", lambda _: "DASHSCOPE_API_KEY=" + key, text, flags=re.M)
    text = re.sub(r"^LLM_KEY_ALIAS=.*$", "LLM_KEY_ALIAS=D-dev", text, flags=re.M)
    fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(text)
    print("Configuration saved to .env. Key hidden. Alias: D-dev. API requests: 0.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
