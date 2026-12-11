"""Best-effort redaction for customer, credential, and payment data before AI calls."""

import re

_PATTERNS = [
    (re.compile(r"\bBearer\s+[A-Za-z0-9._~+/-]+=*", re.IGNORECASE), "[REDACTED_TOKEN]"),
    (re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}(?:\.[A-Za-z0-9_-]{8,})?\b"), "[REDACTED_TOKEN]"),
    (re.compile(r"\b(?:AIza[0-9A-Za-z_-]{30,}|sk-[A-Za-z0-9_-]{16,})\b"), "[REDACTED_SECRET]"),
    (re.compile(r"\b(?:api[_ -]?key|access[_ -]?token|refresh[_ -]?token|password|passcode|one[- ]time code|otp|pin|secret)\s*[:=]\s*[^\s,;]+", re.IGNORECASE), "[REDACTED_CREDENTIAL]"),
    (re.compile(r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b", re.IGNORECASE), "[REDACTED_EMAIL]"),
    (re.compile(r"(?<!\w)(?:(?:\+?63|0)9\d{9}|(?:\+?1[-. ]?)?\(?\d{3}\)?[-. ]\d{3}[-. ]\d{4})(?!\w)"), "[REDACTED_PHONE]"),
    (re.compile(r"(?<!\d)(?:\d[ -]?){13,19}(?!\d)"), "[REDACTED_PAYMENT_OR_ID]"),
    (re.compile(r"\b(?:customer|client)(?:\s+name)?\s*[:=]\s*[\w'’-]+(?:\s+[\w'’-]+){0,3}", re.IGNORECASE), "[REDACTED_CUSTOMER]"),
    (re.compile(r"\b\d{1,6}\s+(?:[A-Za-z0-9.'-]+\s+){0,4}(?:street|st\.?|road|rd\.?|avenue|ave\.?|boulevard|blvd\.?|lane|ln\.?|drive|dr\.?|way)\b[^,\n]*", re.IGNORECASE), "[REDACTED_ADDRESS]"),
]


def redact_sensitive(value: str) -> str:
    text = str(value or "")
    for pattern, replacement in _PATTERNS:
        text = pattern.sub(replacement, text)
    return text


def redact_conversation(turns):
    result = []
    eligible = [turn for turn in (turns or [])
                if isinstance(turn, dict) and turn.get("role") in {"user", "assistant"}]
    for turn in eligible[-12:]:
        if not isinstance(turn, dict) or turn.get("role") not in {"user", "assistant"}:
            continue
        content = str(turn.get("content", ""))[:1200]
        if content:
            result.append({"role": turn["role"], "content": redact_sensitive(content)})
    return result


def redact_page_context(context):
    if not isinstance(context, dict):
        return None
    result = {}
    for key in ("subject", "status", "priority", "description"):
        value = context.get(key)
        if isinstance(value, (str, int, float)) and str(value).strip():
            result[key] = redact_sensitive(str(value)[:2000])
    if context.get("ticketId"):
        result["ticketId"] = "[REDACTED_CASE_ID]"
    if context.get("customer"):
        result["customer"] = "[REDACTED_CUSTOMER]"
    return result or None
