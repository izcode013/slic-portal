"""Read PLC details from a photo or screenshot with Grok vision.

Used by Admin tools to prefill the PLC form. Only the token usage is logged; the image is
not stored, and the admin reviews the values before saving.
"""
from __future__ import annotations

import json
import logging
import os
import re

from slicbot import config
from slicportal.fleet import DETAIL_FIELDS, DETAIL_MAX

FIELDS = ("name", "host", "opc_url", *DETAIL_FIELDS)

PROMPT = (
    "This image shows an industrial PLC: a nameplate or label photo, a hardware module, "
    "or a screenshot from TIA Portal, Studio 5000, an OPC UA client, or a device web page.\n"
    "Read only what is visible. Reply with one JSON object and nothing else, using these keys:\n"
    '  "name": short device or station name shown (for example "Mud pump PLC"), else ""\n'
    '  "host": IPv4 address or hostname of the PLC, else ""\n'
    '  "opc_url": OPC UA endpoint (opc.tcp://...), else ""\n'
    '  "equipment": the machine or system the PLC controls, for example "Mud pumps", "Top drive", '
    '"Drawworks", "BOP", else ""\n'
    '  "manufacturer": for example "Siemens", "Allen-Bradley", "Schneider Electric", else ""\n'
    '  "model": product name and CPU, for example "S7-1500 CPU 1516-3 PN/DP", else ""\n'
    '  "part_number": order / catalog number, for example "6ES7 516-3AN02-0AB0", else ""\n'
    '  "serial_number": serial number (S/N, SVP, Serial), else ""\n'
    '  "firmware": firmware version, for example "V2.9", else ""\n'
    '  "location": cabinet, panel, or rack label, else ""\n'
    "Use \"\" for anything not clearly visible. Do not guess serial numbers or addresses."
)

_JSON_RE = re.compile(r"\{.*\}", re.S)


def vision_model() -> str:
    return os.getenv("GROK_VISION_MODEL", "").strip() or config.MODELS["grok"]


def identify(image_b64: str, mime: str) -> dict:
    """Returns {"fields": {...}, "model": str}. Raises ValueError with a readable message."""
    if not config.XAI_API_KEY:
        raise ValueError("The Grok key (XAI_API_KEY) is not set, so screenshots cannot be read.")
    from openai import APIStatusError, OpenAI

    model = vision_model()
    client = OpenAI(api_key=config.XAI_API_KEY, base_url="https://api.x.ai/v1", timeout=90)
    try:
        r = _ask(client, model, image_b64, mime)
    except APIStatusError as e:
        body = e.body
        if isinstance(body, dict):
            detail = body.get("error") or body.get("message") or e.message
        else:
            detail = str(body or e.message)
        raise ValueError(f"Grok ({model}) refused the request: {detail}") from e
    _log_usage(model, r)
    text = r.choices[0].message.content or ""
    match = _JSON_RE.search(text)
    if not match:
        raise ValueError("Grok could not read PLC details from that image.")
    try:
        data = json.loads(match.group(0))
    except json.JSONDecodeError as e:
        raise ValueError("Grok replied in an unexpected format. Try a clearer image.") from e
    fields = {k: str(data.get(k) or "").strip()[:DETAIL_MAX] for k in FIELDS}
    return {"fields": fields, "model": model}


def _log_usage(model: str, r) -> None:
    from slicbot import ai, logdb

    u = getattr(r, "usage", None)
    tin = getattr(u, "prompt_tokens", 0) or 0
    tout = getattr(u, "completion_tokens", 0) or 0
    try:
        logdb.log_usage("grok", model, "screenshot", tin, tout, ai._cost(model, tin, tout))
    except Exception:
        logging.getLogger(__name__).exception("Could not log screenshot prefill usage")


def _ask(client, model: str, image_b64: str, mime: str):
    return client.chat.completions.create(
        model=model,
        max_tokens=600,
        temperature=0,
        messages=[{
            "role": "user",
            "content": [
                {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{image_b64}", "detail": "high"}},
                {"type": "text", "text": PROMPT},
            ],
        }],
    )
