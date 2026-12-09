from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import httpx
import structlog

from app.config import Settings
from app.llm.pseudonymizer import Pseudonymizer

logger = structlog.get_logger("ai-llm-gateway")


@dataclass
class LLMResult:
    text: str
    model_name: str
    input_tokens: int = 0
    output_tokens: int = 0


async def _call_gemini(
    client: httpx.AsyncClient,
    *,
    prompt: str,
    model_name: str,
    api_key: str,
    timeout: float,
) -> LLMResult | None:
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model_name}:generateContent"
    payload: dict[str, Any] = {
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": 0.1, "maxOutputTokens": 350},
    }
    try:
        resp = await client.post(
            url,
            headers={"x-goog-api-key": api_key, "Content-Type": "application/json"},
            json=payload,
            timeout=timeout,
        )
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


async def _call_ollama(
    client: httpx.AsyncClient,
    *,
    prompt: str,
    settings: Settings,
) -> LLMResult | None:
    if not settings.llm_base_url or settings.disable_ollama:
        return None
    try:
        resp = await client.post(
            f"{settings.llm_base_url.rstrip('/')}/api/generate",
            json={"model": settings.llm_model, "prompt": prompt, "stream": False},
            timeout=settings.ollama_timeout_seconds,
        )
        if resp.status_code == 200:
            text = (resp.json().get("response") or "").strip()
            if text:
                return LLMResult(text=text, model_name=f"ollama:{settings.llm_model}")
    except Exception:
        pass
    return None


async def synthesize_executive_brief(
    client: httpx.AsyncClient,
    *,
    settings: Settings,
    question: str,
    risk_level: str,
    findings: list[str],
    citations: list[str],
    sensitive_terms: list[str] | None = None,
    use_pro_tier: bool = False,
) -> LLMResult:
    """
    Tiered LLM synthesis:
      1. Gemini API (Flash for routine, Pro for critical audits) with PII/entity redaction
      2. Local Ollama fallback (dev)
      3. Fast deterministic fallback (zero-dependency CI / offline survival)
    """
    fallback = f"Risk: {risk_level.upper()} | " + (
        " ".join(findings) if findings else "No anomalies detected."
    )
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

    api_key = settings.gemini_api_key.strip()
    if api_key and not settings.disable_gemini:
        model = settings.gemini_pro_model if use_pro_tier else settings.gemini_flash_model
        res = await _call_gemini(
            client,
            prompt=redacted_prompt,
            model_name=model,
            api_key=api_key,
            timeout=settings.gemini_timeout_seconds,
        )
        if res is not None:
            res.text = pseudonymizer.restore(res.text)
            return res

    ollama_res = await _call_ollama(client, prompt=redacted_prompt, settings=settings)
    if ollama_res is not None:
        ollama_res.text = pseudonymizer.restore(ollama_res.text)
        return ollama_res

    return LLMResult(text=fallback, model_name="aegis-supervisor-deterministic-v3")
