from __future__ import annotations

from dataclasses import dataclass
import os
import re
from typing import Any

import httpx
import structlog

logger = structlog.get_logger("llm-gateway")

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
GEMINI_FLASH_MODEL = os.getenv("GEMINI_FLASH_MODEL", "gemini-2.5-flash")
GEMINI_PRO_MODEL = os.getenv("GEMINI_PRO_MODEL", "gemini-2.5-pro")
LLM_BASE_URL = os.getenv("LLM_BASE_URL", "http://host.docker.internal:11434")
OLLAMA_MODEL = os.getenv("LLM_MODEL", "qwen2.5:7b")

_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")


@dataclass
class LLMResult:
    text: str
    model_name: str
    input_tokens: int = 0
    output_tokens: int = 0


class Pseudonymizer:
    """Reversible PII & commercial buyer-name redactor for outbound cloud LLM calls."""

    def __init__(self, sensitive_terms: list[str] | None = None) -> None:
        self._forward: dict[str, str] = {}
        self._reverse: dict[str, str] = {}
        self._counter = 0
        for term in sensitive_terms or []:
            cleaned = (term or "").strip()
            if len(cleaned) >= 3:
                self._register(cleaned, prefix="ENTITY")

    def _register(self, raw: str, prefix: str = "PII") -> str:
        if raw not in self._forward:
            self._counter += 1
            token = f"[{prefix}_{self._counter:02d}]"
            self._forward[raw] = token
            self._reverse[token] = raw
        return self._forward[raw]

    def redact(self, text: str) -> str:
        out = _EMAIL_RE.sub(lambda m: self._register(m.group(0), prefix="EMAIL"), text)
        for raw, token in sorted(self._forward.items(), key=lambda kv: -len(kv[0])):
            out = out.replace(raw, token)
        return out

    def restore(self, text: str) -> str:
        out = text
        for token, raw in self._reverse.items():
            out = out.replace(token, raw)
        return out


async def _call_gemini(
    client: httpx.AsyncClient,
    *,
    prompt: str,
    model_name: str,
    api_key: str,
) -> LLMResult | None:
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model_name}:generateContent"
    payload: dict[str, Any] = {
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": 0.1, "maxOutputTokens": 350},
    }
    try:
        resp = await client.post(url, params={"key": api_key}, json=payload, timeout=12.0)
        if resp.status_code != 200:
            logger.warning("gemini_non_200", status=resp.status_code, model=model_name)
            return None
        data = resp.json()
        candidates = data.get("candidates") or []
        if not candidates:
            return None
        parts = (candidates[0].get("content") or {}).get("parts") or []
        text = "".join(str(p.get("text", "")) for p in parts).strip()
        if not text:
            return None
        usage = data.get("usageMetadata") or {}
        return LLMResult(
            text=text,
            model_name=f"gemini:{model_name}",
            input_tokens=int(usage.get("promptTokenCount") or 0),
            output_tokens=int(usage.get("candidatesTokenCount") or 0),
        )
    except Exception as exc:
        logger.warning("gemini_call_failed", model=model_name, error=str(exc))
        return None


async def _call_ollama(client: httpx.AsyncClient, *, prompt: str) -> LLMResult | None:
    if not LLM_BASE_URL or os.getenv("DISABLE_OLLAMA", "0") == "1":
        return None
    try:
        resp = await client.post(
            f"{LLM_BASE_URL.rstrip('/')}/api/generate",
            json={"model": OLLAMA_MODEL, "prompt": prompt, "stream": False},
            timeout=3.0,
        )
        if resp.status_code == 200:
            text = (resp.json().get("response") or "").strip()
            if text:
                return LLMResult(text=text, model_name=f"ollama:{OLLAMA_MODEL}")
    except Exception:
        pass
    return None


async def synthesize_executive_brief(
    client: httpx.AsyncClient,
    *,
    question: str,
    risk_level: str,
    findings: list[str],
    citations: list[str],
    sensitive_terms: list[str] | None = None,
    use_pro_tier: bool = False,
) -> LLMResult:
    """
    Tiered LLM synthesis:
      1. Paid Gemini API (Flash for routine, Pro for deep high-risk audits) with PII redaction
      2. Local Ollama fallback (dev)
      3. Fast deterministic fallback (zero-dependency CI / offline survival)
    """
    fallback = f"Risk: {risk_level.upper()} | " + (" ".join(findings) if findings else "No anomalies detected.")
    pseudonymizer = Pseudonymizer(sensitive_terms)

    raw_prompt = (
        "You are AegisSupervisor, a read-only advisory AI for an apparel CMS + RMS ERP. "
        "NEVER invent numbers. Summarize ONLY the verified findings below in 2-4 crisp sentences "
        "and clearly state the recommended action awaiting human approval.\n"
        f"Question: {question}\n"
        f"Risk Level: {risk_level.upper()}\n"
        f"Verified Findings: {' | '.join(findings) or 'None'}\n"
        f"Citations: {', '.join(citations) or 'None'}\n"
    )
    redacted_prompt = pseudonymizer.redact(raw_prompt)

    api_key = os.getenv("GEMINI_API_KEY", GEMINI_API_KEY).strip()
    if api_key and os.getenv("DISABLE_GEMINI", "0") != "1":
        model = GEMINI_PRO_MODEL if use_pro_tier else GEMINI_FLASH_MODEL
        res = await _call_gemini(client, prompt=redacted_prompt, model_name=model, api_key=api_key)
        if res is not None:
            res.text = pseudonymizer.restore(res.text)
            return res

    ollama_res = await _call_ollama(client, prompt=redacted_prompt)
    if ollama_res is not None:
        ollama_res.text = pseudonymizer.restore(ollama_res.text)
        return ollama_res

    return LLMResult(text=fallback, model_name="aegis-supervisor-deterministic-v3")
