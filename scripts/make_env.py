"""Create .env from .env.example with a freshly generated RISK_TOKEN_SECRET."""

import secrets
from pathlib import Path

root = Path(__file__).resolve().parent.parent
env = root / ".env"
if not env.exists():
    text = (root / ".env.example").read_text()
    env.write_text(text.replace("RISK_TOKEN_SECRET=change-me", f"RISK_TOKEN_SECRET={secrets.token_hex(32)}"))
    print("created .env")
