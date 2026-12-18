"""Secret scanning and redaction before extracted text is indexed.

High-confidence credential patterns are redacted and counted. Email/phone
shapes are counted as potential PII but left in place, since contact details
are frequently the legitimate subject of a document; deployments that need
stricter handling can redact at the chunk-metadata layer.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

_PRIVATE_KEY_RE = re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", re.DOTALL)
_AWS_KEY_RE = re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")
_OPENAI_KEY_RE = re.compile(r"\bsk-(?:proj-)?[A-Za-z0-9_-]{16,}\b")
_GITHUB_TOKEN_RE = re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b")
_JWT_RE = re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b")
_ASSIGNMENT_RE = re.compile(
    r"(?i)\b(api[_-]?key|access[_-]?token|secret|password|passwd|credential)\b(\s*[:=]\s*)[^\s,;'\"]{8,}"
)
_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_PHONE_RE = re.compile(r"(?<!\d)(?:\+\d{1,3}[\s-]?)?(?:\(\d{3}\)|\d{3})[\s-]\d{3}[\s-]\d{4}(?!\d)")

_REDACTED = "[REDACTED:credential]"


@dataclass
class ScanResult:
    text: str
    findings: dict[str, int] = field(default_factory=dict)


def scan_and_redact(text: str) -> ScanResult:
    findings: dict[str, int] = {}
    cleaned = text

    def redact(pattern: re.Pattern[str], name: str, value: str) -> str:
        count = len(pattern.findall(value))
        if count:
            findings[name] = findings.get(name, 0) + count
        return pattern.sub(_REDACTED, value)

    cleaned = redact(_PRIVATE_KEY_RE, "private_key", cleaned)
    cleaned = redact(_AWS_KEY_RE, "aws_access_key", cleaned)
    cleaned = redact(_OPENAI_KEY_RE, "api_key", cleaned)
    cleaned = redact(_GITHUB_TOKEN_RE, "api_key", cleaned)
    cleaned = redact(_JWT_RE, "bearer_token", cleaned)

    assignment_count = len(_ASSIGNMENT_RE.findall(cleaned))
    if assignment_count:
        findings["credential_assignment"] = assignment_count
        cleaned = _ASSIGNMENT_RE.sub(lambda m: f"{m.group(1)}{m.group(2)}{_REDACTED}", cleaned)

    email_count = len(_EMAIL_RE.findall(cleaned))
    if email_count:
        findings["email"] = email_count
    phone_count = len(_PHONE_RE.findall(cleaned))
    if phone_count:
        findings["phone"] = phone_count

    return ScanResult(text=cleaned, findings=findings)
