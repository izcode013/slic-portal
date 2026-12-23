"""SLICBOT settings. Everything comes from environment variables or the .env file."""
import os
from pathlib import Path

try:
    from dotenv import load_dotenv
    load_dotenv(Path(__file__).resolve().parent.parent / ".env")
except ImportError:
    pass

BASE_DIR = Path(__file__).resolve().parent.parent

# AI provider: "claude", "grok" or "ollama". AI_ENABLED=0 keeps the key and skips calls.
AI_PROVIDER = os.getenv("AI_PROVIDER", "claude").lower()
AI_ENABLED = os.getenv("AI_ENABLED", "1").strip().lower() not in {"0", "false", "no", "off"}
ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY", "")
XAI_API_KEY = os.getenv("XAI_API_KEY", "")
OLLAMA_URL = os.getenv("OLLAMA_URL", "http://localhost:11434/v1")

MODELS = {
    "claude": os.getenv("CLAUDE_MODEL", "claude-sonnet-5-5"),
    "grok": os.getenv("GROK_MODEL", "grok-4.7"),
    "ollama": os.getenv("OLLAMA_MODEL", "qwen3.6:27b"),
}

# Optional faster model for plain roles (Driller, Rig Manager). Empty = use MODELS above.
# Example in .env: GROK_DRILLER_MODEL=<a fast, non-reasoning Grok model from the xAI console>
DRILLER_MODELS = {
    "claude": os.getenv("CLAUDE_DRILLER_MODEL", ""),
    "grok": os.getenv("GROK_DRILLER_MODEL", ""),
    "ollama": os.getenv("OLLAMA_DRILLER_MODEL", ""),
}

# Approximate list prices, USD per million tokens (input, output). Used for cost logging only.
PRICES = {
    "claude-sonnet-5-5": (2.0, 10.0),
    "claude-opus-5-5": (4.0, 20.0),
    "claude-haiku-5-5": (0.10, 0.50),
    "grok-4.7": (2.0, 6.0),
}

MAX_TOKENS = int(os.getenv("MAX_TOKENS", "1200"))
# Longest the API waits for the AI service for one answer, in seconds. Keep it BELOW the portal job timeout
# (AskSlicbot, 330 s) so the API ends the call and answers with a clear message instead of the job being killed.
AI_TIMEOUT_S = float(os.getenv("AI_TIMEOUT_S", "300"))
HISTORY_TURNS = int(os.getenv("HISTORY_TURNS", "4"))  # previous Q&A pairs resent for follow-ups

# PLC (read-only OPC UA)
PLC_URL = os.getenv("PLC_URL", "opc.tcp://192.168.0.2:4840")
PLC_USER = os.getenv("PLC_USER", "")
PLC_PASS = os.getenv("PLC_PASS", "")
PLC_NS_URI = os.getenv("PLC_NS_URI", "http://SLICBOT")
PLC_TIMEOUT = float(os.getenv("PLC_TIMEOUT", "30"))

# Equipment packs and logging
PACKS_DIR = BASE_DIR / "packs"
LOG_DB = Path(os.getenv("LOG_DB", str(BASE_DIR / "slicbot_log.sqlite")))
RIG_ID = os.getenv("RIG_ID", "BENCH")
APP_PASSWORD = os.getenv("APP_PASSWORD", "")

# TimescaleDB sample log. Empty URL leaves the log off.
TIMESCALE_URL = os.getenv("TIMESCALE_URL", "")
TIMESCALE_RETENTION_DAYS = int(os.getenv("TIMESCALE_RETENTION_DAYS", "14"))

# InfluxDB 2.0 sample log. Empty URL or token leaves the log off.
INFLUX_URL = os.getenv("INFLUX_URL", "")
INFLUX_TOKEN = os.getenv("INFLUX_TOKEN", "")
INFLUX_ORG = os.getenv("INFLUX_ORG", "slicbot")
INFLUX_BUCKET = os.getenv("INFLUX_BUCKET", "slicbot")
INFLUX_RETENTION_DAYS = int(os.getenv("INFLUX_RETENTION_DAYS", "14"))
# Users and chat messages go to a separate bucket that never expires.
INFLUX_ACCOUNTS_BUCKET = os.getenv("INFLUX_ACCOUNTS_BUCKET", "slicbot_accounts")

# SLIC cloud InfluxDB 1.x (read-only Access Key from Conn-int / third-party guide).
# Host example: http://battleship.slic-one.com:8086  — query path is /query
SLIC_INFLUX_HOST = os.getenv("SLIC_INFLUX_HOST", "").rstrip("/")
SLIC_INFLUX_DB = os.getenv("SLIC_INFLUX_DB", "slicone")
SLIC_PUBLIC_KEY = os.getenv("SLIC_PUBLIC_KEY", "")
SLIC_SECRET_KEY = os.getenv("SLIC_SECRET_KEY", "")
# Logged with every question as "<version>-<role style>", for example "v2-driller".
PROMPT_VERSION = "v8"

# TIA Portal Openness (Logic Refresh). Empty project path uses the default TPC .ap21.
TIA_PROJECT = os.getenv(
    "TIA_PROJECT",
    r"C:\_EXPORT\Project\PLC\TPC - Click to TIA\TPC - Click to TIA.ap21",
)
OPENNESS_EXPORT_DIR = os.getenv("OPENNESS_EXPORT_DIR", "")
# Best-effort upload-from-device before export (set TIA_UPLOAD_FROM_PLC=1).
TIA_UPLOAD_FROM_PLC = os.getenv("TIA_UPLOAD_FROM_PLC", "0").strip().lower() in {
    "1", "true", "yes", "on",
}
