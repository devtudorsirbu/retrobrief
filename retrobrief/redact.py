"""Remove secrets and email addresses from text before it leaves the machine.

This is a safety net, not a guarantee: it catches common key formats only.
"""

from __future__ import annotations

import re

# A key block, or a key cut off before its END line (for example by `head`).
PRIVATE_KEY = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)", re.DOTALL
)
KNOWN_TOKENS = re.compile(
    r"\b(?:sk-[A-Za-z0-9_-]{20,}"  # OpenAI / Anthropic style
    r"|[sr]k_(?:live|test)_[A-Za-z0-9]{10,}"  # Stripe
    r"|gh[pousr]_[A-Za-z0-9]{30,}"  # GitHub
    r"|github_pat_[A-Za-z0-9_]{30,}"
    r"|npm_[A-Za-z0-9]{30,}"
    r"|hf_[A-Za-z0-9]{30,}"  # Hugging Face
    r"|AKIA[0-9A-Z]{16}"  # AWS access key id
    r"|xox[abprs]-[A-Za-z0-9-]{10,}"  # Slack
    r"|AIza[0-9A-Za-z_-]{35}"  # Google
    r"|eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,})"  # JWT
)
AUTH_HEADER = re.compile(r"(?i)\b(bearer|basic)\s+[A-Za-z0-9._~+/=-]{8,}")
URL_CREDENTIALS = re.compile(r"(\b[a-z][a-z0-9+.-]*://[^\s:/@]+:)[^\s@/]+@", re.IGNORECASE)
MYSQL_PASSWORD = re.compile(r"(\b(?:mysql|mysqldump|mariadb)\b[^\n]*?\s-p)\S+")
# name = value, name: value, "name": "value", with the value quoted (spaces allowed) or bare.
SECRET_ASSIGNMENT = re.compile(
    r"(?i)(\b[A-Z0-9_]*(?:api[_-]?key|secret|token|password|passwd)[A-Z0-9_]*[\"']?\s*[=:]\s*)"
    r"(?:\"[^\"\n]{6,}\"|'[^'\n]{6,}'|[^\s\"',}]{6,})"
)
EMAIL = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")


def redact(text: str) -> str:
    text = PRIVATE_KEY.sub("[REDACTED PRIVATE KEY]", text)
    text = KNOWN_TOKENS.sub("[REDACTED]", text)
    text = AUTH_HEADER.sub(r"\1 [REDACTED]", text)
    text = URL_CREDENTIALS.sub(r"\1[REDACTED]@", text)
    text = MYSQL_PASSWORD.sub(r"\1[REDACTED]", text)
    text = SECRET_ASSIGNMENT.sub(r"\1[REDACTED]", text)
    return EMAIL.sub("[EMAIL]", text)
