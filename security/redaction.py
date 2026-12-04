"""Secret detection and redaction for Javes audit records and approval prompts.

Design goals (from the master specification):

* *Comprehensive* pattern coverage for real credentials (PEM keys, JWTs,
  provider tokens, auth headers, credentials embedded in URLs/query strings).
* *Not* overly broad key matching: ``monkey`` and ``keyboard`` must not be
  treated as secrets. Keys are normalised into word tokens first.
* Recursive handling of nested dicts / lists / tuples so a token buried three
  levels deep in tool arguments is still removed.
"""

from __future__ import annotations

import json
import re
from typing import Any

REDACTED = "[REDACTED]"

# Keys whose *normalised* form is unambiguously sensitive.
_SENSITIVE_EXACT = frozenset({
    "password", "passwd", "pwd", "passphrase", "passcode", "pin",
    "secret", "secretkey", "clientsecret", "apikey", "apikeyvalue",
    "token", "apitoken", "accesstoken", "refreshtoken", "idtoken",
    "authtoken", "bottoken", "sessiontoken", "bearertoken",
    "authorization", "proxyauthorization", "credential", "credentials",
    "privatekey", "accesskey", "secretaccesskey", "cookie", "setcookie",
    "connectionstring", "dsn", "databaseurl",
})

# Word tokens that make a *composite* key sensitive (e.g. "smtp_password",
# "github_token", "auth_header"). Deliberately excludes the bare token "key":
# "public_key" is not a secret and "monkey" must never match.
_SENSITIVE_TOKENS = frozenset({
    "password", "passwd", "pwd", "passphrase", "passcode", "secret",
    "token", "credential", "credentials", "authorization", "cookie",
    "privatekey", "apikey", "accesstoken", "refreshtoken",
})

_CAMEL = re.compile(r"([a-z0-9])([A-Z])")
_NON_ALNUM = re.compile(r"[^A-Za-z0-9]+")


def _key_tokens(key: Any) -> list[str]:
    text = str(key)
    text = _CAMEL.sub(r"\1_\2", text)
    return [p for p in _NON_ALNUM.split(text.lower()) if p]


def is_sensitive_key(key: Any) -> bool:
    """Return True only for unambiguously sensitive key names."""
    tokens = _key_tokens(key)
    if not tokens:
        return False
    if "".join(tokens) in _SENSITIVE_EXACT:
        return True
    return any(t in _SENSITIVE_TOKENS for t in tokens)


# Value patterns. Order matters: structured tokens are replaced before the
# generic key=value rule so the marker is not itself re-matched.
_VALUE_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", re.S), REDACTED),
    (re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b"), REDACTED),
    (re.compile(r"\bsk-(?:proj-|ant-)?[A-Za-z0-9_-]{16,}\b"), REDACTED),
    (re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{30,}\b"), REDACTED),
    (re.compile(r"\bgithub_pat_[A-Za-z0-9_]{30,}\b"), REDACTED),
    (re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b"), REDACTED),
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), REDACTED),
    (re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b"), REDACTED),
    (re.compile(r"\b\d{8,12}:[A-Za-z0-9_-]{30,}\b"), REDACTED),  # Telegram bot token
    (re.compile(r"\b(?:Bearer|Basic)\s+[A-Za-z0-9._~+/=-]{12,}", re.I), REDACTED),
)

# key=value / key: value inside free-form strings (URLs, logs, commands).
_KV_PATTERN = re.compile(
    r"(?i)\b(password|passwd|pwd|passphrase|secret|token|api[_-]?key|access[_-]?key|"
    r"secret[_-]?key|authorization|client[_-]?secret|credential)\s*[:=]\s*"
    r"([^\s&;,\"'}<>]{4,})"
)

_CARD = re.compile(r"\b(?:\d[ -]?){13,19}\b")


def _luhn_ok(digits: str) -> bool:
    total = 0
    for i, ch in enumerate(reversed(digits)):
        d = int(ch)
        if i % 2 == 1:
            d *= 2
            if d > 9:
                d -= 9
        total += d
    return total % 10 == 0


def redact_text(text: str) -> str:
    """Redact credential-shaped values inside a free-form string."""
    out = text
    for pattern, replacement in _VALUE_PATTERNS:
        out = pattern.sub(replacement, out)
    out = _KV_PATTERN.sub(lambda m: f"{m.group(1)}={REDACTED}", out)
    # Only redact digit runs that actually look like a payment card.
    out = _CARD.sub(
        lambda m: REDACTED if _luhn_ok(re.sub(r"\D", "", m.group(0))) else m.group(0),
        out,
    )
    return out


def redact_value(value: Any, _depth: int = 0) -> Any:
    """Recursively redact any mapping/list/tuple/scalar value."""
    if _depth > 12:  # defensive bound against cycles / pathological nesting
        return REDACTED
    if isinstance(value, dict):
        return {
            k: (REDACTED if is_sensitive_key(k) else redact_value(v, _depth + 1))
            for k, v in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [redact_value(v, _depth + 1) for v in value]
    if isinstance(value, str):
        return redact_text(value)
    if isinstance(value, (set, frozenset)):
        return [redact_value(v, _depth + 1) for v in sorted(value, key=str)]
    return value


def safe_json(value: Any, *, limit: int | None = None, indent: int | None = None) -> str:
    """JSON-serialise a redacted copy of ``value`` (never the original)."""
    text = json.dumps(redact_value(value), default=str, indent=indent, ensure_ascii=False)
    if limit is not None and len(text) > limit:
        return text[:limit] + "...[TRUNCATED]"
    return text
