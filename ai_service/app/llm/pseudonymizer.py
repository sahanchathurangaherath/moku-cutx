from __future__ import annotations

import re

_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")


class Pseudonymizer:
    """Reversible PII & commercial entity redactor for outbound cloud LLM calls."""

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
