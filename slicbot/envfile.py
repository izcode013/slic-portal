"""Read/update keys in the project .env without printing secrets."""
from __future__ import annotations

import os
import re
from pathlib import Path

from . import config

_ENV_PATH = config.BASE_DIR / ".env"
# Keys the Settings → APIs page may show / update.
API_ENV_KEYS = (
    ("XAI_API_KEY", "Grok (xAI)", "Used when Answer service is Grok."),
    ("ANTHROPIC_API_KEY", "Claude (Anthropic)", "Used when Answer service is Claude."),
    (
        "XAI_MANAGEMENT_KEY",
        "Grok usage (xAI management key)",
        "Lets the portal show Grok usage and spend straight from xAI. "
        "Create one in the Grok Console under Settings > Management Keys.",
    ),
)
_LINE_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)$")


def env_path() -> Path:
    return _ENV_PATH


def mask_secret(value: str | None, keep_start: int = 4, keep_end: int = 4) -> str:
    """Show ends of a key; hide the middle. Empty → 'Not set'."""
    text = (value or "").strip()
    if not text:
        return "Not set"
    if len(text) <= keep_start + keep_end + 2:
        return text[0] + ("•" * max(4, len(text) - 2)) + text[-1]
    mid = max(6, len(text) - keep_start - keep_end)
    return f"{text[:keep_start]}{'•' * min(mid, 18)}{text[-keep_end:]}"


def current_api_value(env_name: str) -> str:
    """Live value from process env / config (after .env load or Settings update)."""
    if env_name == "XAI_API_KEY":
        return (config.XAI_API_KEY or os.getenv(env_name, "") or "").strip()
    if env_name == "ANTHROPIC_API_KEY":
        return (config.ANTHROPIC_API_KEY or os.getenv(env_name, "") or "").strip()
    return (os.getenv(env_name, "") or "").strip()


def _quote_env_value(value: str) -> str:
    if re.search(r'[\s#"\'\\]', value):
        escaped = value.replace("\\", "\\\\").replace('"', '\\"')
        return f'"{escaped}"'
    return value


def upsert_env_key(env_name: str, value: str) -> None:
    """Create or replace KEY=value in .env, then refresh os.environ + config."""
    name = (env_name or "").strip()
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
        raise ValueError("Invalid environment key name.")
    text = (value or "").strip()
    if not text:
        raise ValueError("Key value is empty.")

    path = env_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = path.read_text(encoding="utf-8") if path.is_file() else ""
    lines = raw.splitlines()
    out: list[str] = []
    found = False
    new_line = f"{name}={_quote_env_value(text)}"
    for line in lines:
        m = _LINE_RE.match(line.strip()) if line.strip() and not line.lstrip().startswith("#") else None
        if m and m.group(1) == name:
            out.append(new_line)
            found = True
        else:
            out.append(line)
    if not found:
        if out and out[-1].strip():
            out.append("")
        out.append(new_line)
    path.write_text("\n".join(out) + "\n", encoding="utf-8")

    os.environ[name] = text
    if name == "XAI_API_KEY":
        config.XAI_API_KEY = text
    elif name == "ANTHROPIC_API_KEY":
        config.ANTHROPIC_API_KEY = text


def clear_env_key(env_name: str) -> None:
    """Remove KEY from .env and clear process/config value."""
    name = (env_name or "").strip()
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
        raise ValueError("Invalid environment key name.")
    path = env_path()
    if path.is_file():
        lines = path.read_text(encoding="utf-8").splitlines()
        out = []
        for line in lines:
            m = _LINE_RE.match(line.strip()) if line.strip() and not line.lstrip().startswith("#") else None
            if m and m.group(1) == name:
                continue
            out.append(line)
        path.write_text("\n".join(out) + ("\n" if out else ""), encoding="utf-8")
    os.environ.pop(name, None)
    if name == "XAI_API_KEY":
        config.XAI_API_KEY = ""
    elif name == "ANTHROPIC_API_KEY":
        config.ANTHROPIC_API_KEY = ""
