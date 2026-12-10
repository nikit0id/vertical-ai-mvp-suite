from __future__ import annotations

import io
import json
import os
from pathlib import Path
import re
from typing import Any, Callable

from dotenv import load_dotenv
import httpx
from pypdf import PdfReader

ARSENAL_ROOT = Path(__file__).resolve().parent.parent
SPRINT_BOT_ENV = Path(r"C:\Users\Assya\.gemini\antigravity\scratch\sprint-demo-bot\.env")

load_dotenv(ARSENAL_ROOT / ".env", override=False)
if SPRINT_BOT_ENV.is_file():
    load_dotenv(SPRINT_BOT_ENV, override=False)


def mask_pii_152fz(text: str) -> str:
    """Mask Russian passport, SNILS, card numbers and phones for 152-FZ safe AI processing."""
    masked = re.sub(r"\b\d{2}\s?\d{2}\s?\d{6}\b", "[ПАСПОРТ СКРЫТ]", text)
    masked = re.sub(r"\b\d{3}-\d{3}-\d{3}\s?\d{2}\b", "[СНИЛС СКРЫТ]", masked)
    masked = re.sub(r"\b(?:\d[ -]?){16}\b", "[КАРТА СКРЫТА]", masked)
    masked = re.sub(r"(?:\+7|8)[\s\-]?\(?\d{3}\)?[\s\-]?\d{3}[\s\-]?\d{2}[\s\-]?\d{2}", "[ТЕЛЕФОН СКРЫТ]", masked)
    return masked


def extract_pdf_or_text(filename: str, raw_bytes: bytes) -> str:
    """Extract text from PDF or plain text/CSV/XML; returns marker for image scans."""
    ext = Path(filename or "").suffix.lower()
    if ext == ".pdf":
        try:
            reader = PdfReader(io.BytesIO(raw_bytes))
            parts = [page.extract_text() or "" for page in reader.pages[:15]]
            text = "\n".join(parts).strip()
            return text or f"[PDF-скан без текстового слоя: {filename}]"
        except Exception:
            return f"[PDF файл: {filename}]"
    if ext in {".txt", ".csv", ".xml", ".json", ".md"}:
        for enc in ("utf-8", "cp1251"):
            try:
                return raw_bytes.decode(enc)
            except UnicodeDecodeError:
                continue
    return f"[Скан-изображение документа: {filename}, {len(raw_bytes)} байт]"


def _extract_json_block(raw: str) -> dict[str, Any] | None:
    raw = raw.strip()
    m = re.search(r"\{[\s\S]*\}", raw)
    if not m:
        return None
    try:
        obj = json.loads(m.group(0))
        return obj if isinstance(obj, dict) else None
    except json.JSONDecodeError:
        return None


def call_llm_json(
    system_prompt: str,
    user_text: str,
    fallback_fn: Callable[[str], dict[str, Any]],
) -> tuple[dict[str, Any], str]:
    """Call OpenRouter JSON model with clean deterministic fallback if offline or rate-limited."""
    api_key = os.getenv("LLM_API_KEY", "").strip()
    base_url = os.getenv("LLM_BASE_URL", "https://openrouter.ai/api/v1").strip().rstrip("/")
    primary = os.getenv("LLM_MODEL", "baidu/ernie-5.5-flash-preview:free").strip()

    if not api_key or "PASTE_YOUR_KEY" in api_key:
        return fallback_fn(user_text), "local_engine"

    models = [primary, "google/gemma-4-26b-a4b-it:free", "google/gemma-4-31b-it:free"]
    seen: list[str] = []
    for m in models:
        if m and m not in seen:
            seen.append(m)

    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "HTTP-Referer": "https://t.me",
        "X-Title": "MVP Arsenal",
    }

    for model in seen:
        try:
            resp = httpx.post(
                f"{base_url}/chat/completions",
                headers=headers,
                json={
                    "model": model,
                    "messages": [
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": user_text[:6000]},
                    ],
                    "temperature": 0.2,
                    "max_tokens": 1200,
                },
                timeout=12.0,
            )
            if resp.status_code != 200:
                continue
            data = resp.json()
            content = data.get("choices", [{}])[0].get("message", {}).get("content") or ""
            parsed = _extract_json_block(content)
            if parsed:
                return parsed, f"llm:{model}"
        except Exception:
            continue

    return fallback_fn(user_text), "local_engine"
