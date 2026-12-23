"""Remove secrets and email addresses from text before it leaves the machine.

This is a safety net, not a guarantee: it catches common shapes only. Repeats have an upper
limit, so a very long line, such as a minified file, doesn't slow the patterns down.
"""

from __future__ import annotations

import re

HIDDEN = "[REDACTED]"
# "$DEPLOY_TOKEN" or process.env.API_KEY says where a secret is kept. It holds no secret, and a retro needs it.
NOT_A_REFERENCE = (
    r"(?![\"'`]?(?:(?:\$[A-Z_][A-Z0-9_]*|\$\{[^}\n]{1,80}\}):?){1,4}(?:[\"'`\s,;)]|\Z)"
    r"|(?:process\.env|import\.meta\.env|os\.environ)\b)"
)
QUOTED = r"\"[^\"\n]{4,500}\"|'[^'\n]{4,500}'"

# A key block, or a key cut off before its END line (for example by `head`).
PRIVATE_KEY = re.compile(
    r"-----BEGIN [A-Z ]{0,40}PRIVATE KEY-----.*?(?:-----END [A-Z ]{0,40}PRIVATE KEY-----|\Z)", re.DOTALL
)
KNOWN_TOKENS = re.compile(
    r"\b(?:sk-[\w-]{20,}"  # OpenAI / Anthropic style
    r"|[sr]k_(?:live|test)_[A-Za-z0-9]{10,}|whsec_[A-Za-z0-9+/=]{24,}"  # Stripe
    r"|gh[pousr]_[A-Za-z0-9]{30,}|github_pat_\w{30,}"  # GitHub
    r"|gl(?:pat|ptt|dt|rt|cbt|soat|ffct|ft|imt|agent|oas)-[\w.-]{20,}"  # GitLab
    r"|npm_[A-Za-z0-9]{30,}|pypi-[\w-]{50,}"
    r"|hf_[A-Za-z0-9]{30,}"  # Hugging Face
    r"|A(?:KIA|SIA)[0-9A-Z]{16}"  # AWS access key id
    r"|xox[abprs]-[A-Za-z0-9-]{10,}"  # Slack
    r"|AIza[\w-]{35}|GOCSPX-[\w-]{20,}|ya29\.[\w-]{20,}"  # Google
    r"|SG\.[\w-]{16,32}\.[\w-]{16,64}"  # SendGrid
    r"|SK[0-9a-f]{32}\b"  # Twilio
    r"|sbp_[0-9a-f]{40}|sb_secret_[\w-]{20,}"  # Supabase
    r"|shp(?:at|ca|pa|ss)_[0-9a-fA-F]{32}"  # Shopify
    r"|do[opr]_v1_[0-9a-f]{64}"  # DigitalOcean
    r"|\d{8,10}:AA[\w-]{33}"  # Telegram bot
    r"|lin_api_[A-Za-z0-9]{30,}|ntn_[A-Za-z0-9]{40,}|sntry[su]_[\w+/=-]{40,}"  # Linear, Notion, Sentry
    r"|eyJ[\w-]{8,}\.[\w-]{8,}\.[\w-]{8,})"  # JWT
)
# Whoever has one of these addresses can post to it.
WEBHOOK = re.compile(
    r"(https://(?:hooks\.slack\.com/(?:services|workflows|triggers)|(?:\w{1,20}\.)?discord(?:app)?\.com/api/webhooks"
    r"|hooks\.zapier\.com/hooks)/)[^\s\"'<>)]+"
)
# With a scheme, any value counts. Without one it needs a digit, so "authorization: required" stays.
AUTH_HEADER = re.compile(
    r"(?i)(\bauthorization[\"']?\s{0,4}[:=]\s{0,4}[\"'`]?(?:(?:bearer|basic|digest|token|key|api-?key)\s+|(?=[^\s\"',}]{0,300}\d)))"
    + NOT_A_REFERENCE + r"[^\s\"'`,}]{8,}"
)
# Outside a header it needs a digit or "=", so "basic functionality" stays.
AUTH_SCHEME = re.compile(r"(?i)\b(bearer|basic)\s+(?=[a-z._~+/-]{0,300}[\d=])[a-z0-9._~+/=-]{8,}")
COOKIE = re.compile(r"(?i)(\b(?:set-)?cookie[\"']?\s{0,4}[:=]\s{0,4}[\"']?)(?=[^\s=;,\"'{}()]{1,100}=)[^\n\"']+")
URL_CREDENTIALS = re.compile(r"(\b[a-z][a-z0-9+.-]{0,30}://[^\s:/@]{0,200}:)[^\s/\"<>]{1,300}@", re.IGNORECASE)
URL_KEY = re.compile(r"(?i)([?&](?:key|sig|signature|x-amz-signature)=)(?=[^\s&\"'<>]{0,300}\d)[^\s&\"'<>]{8,}")

# Commands whose short options hold a secret: the command up to its end, and the option to look for in it.
_TO_THE_END = r"(?:(?!\s(?:\|\|?|&&)\s|;\s)(?:\\\n|[^\n]))*"
_USER_AND_PASSWORD = r"(?:\"[^\"\n]*:[^\"\n]*\"|'[^'\n]*:[^'\n]*'|[^\s\"':]*:[^\s\"']*)"
_ANY_VALUE = r"(?:\"[^\"\n]*\"|'[^'\n]*'|[^\s\"']+)"
COMMANDS = tuple(
    (re.compile(rf"\b(?:{command})\b{_TO_THE_END}"), re.compile(option)) for command, option in (
        ("curl", rf"(\s(?:-[A-Za-z]{{0,6}}[uU]\s*|--(?:proxy-)?user(?:\s+|=))){NOT_A_REFERENCE}{_USER_AND_PASSWORD}"),
        ("curl", r"(\s(?:-b|--cookie)(?:\s+|=))(?=[\"']?[^\s=\"']{1,100}=)" + _ANY_VALUE),
        ("mysql|mysqldump|mariadb", r"(\s-p)\S+"),
        (r"sshpass|(?:docker|podman|helm registry) login|mongosh?|mongodump", rf"(\s-p\s*){NOT_A_REFERENCE}{_ANY_VALUE}"),
        ("redis-cli", rf"(\s-a\s+){NOT_A_REFERENCE}{_ANY_VALUE}"),
    )
)
SECRET_OPTION = re.compile(
    r"(?i)((?:\s|\A)--?[a-z0-9-]{0,40}(?:password|passwd|passphrase|token|secret|api-?key|access-?key|auth-?key)(?:\s+|=))"
    rf"(?!-|id=){NOT_A_REFERENCE}(?:{QUOTED}|[^\s\"']{{6,}})"
)
# name = value, name: value, "name": "value", with the value quoted (spaces allowed) or bare.
_IS = r"[\"']?\s{0,60}[=:]\s{0,60})"
SECRET_ASSIGNMENT = re.compile(
    rf"(?i)((?:api[_-]?key|secret|token|password|passwd|passphrase)[A-Z0-9_]{{0,60}}{_IS}{NOT_A_REFERENCE}"
    r"(?:\"[^\"\n]{6,}\"|'[^'\n]{6,}'|[^\s\"',}]{6,})"
)
# ENCRYPTION_KEY=…, DB_PASS=… A key needs a digit, so a constant such as SORT_KEY = "last-name" stays.
SECRET_VARIABLE = re.compile(
    rf"(_(?:KEY(?=[\"']?\s{{0,60}}[=:]\s{{0,60}}[\"']?[^\s\"'(]{{0,300}}\d)|PASS|PWD){_IS}{NOT_A_REFERENCE}"
    r"(?:\"[^\"\n]{6,}\"|'[^'\n]{6,}'|[^\s\"',}]{6,})"
)
# "the password is Hunter22". It needs a digit or a symbol, so "the password is required" stays.
SECRET_SENTENCE = re.compile(
    r"(?i)(\b(?:password|passphrase|passcode|secret|token|api key) is:?\s{1,4}[\"'`]?)(?=[^\s\"'`]{0,100}[\d!#$%^&*])[^\s\"'`]{6,}"
)
EMAIL = re.compile(r"\b[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9.-]{1,250}\.[A-Za-z]{2,24}\b")


def redact(text: str) -> str:
    text = PRIVATE_KEY.sub("[REDACTED PRIVATE KEY]", text)
    text = KNOWN_TOKENS.sub(HIDDEN, text)
    text = WEBHOOK.sub(rf"\1{HIDDEN}", text)
    text = AUTH_HEADER.sub(rf"\1{HIDDEN}", text)
    text = AUTH_SCHEME.sub(rf"\1 {HIDDEN}", text)
    text = COOKIE.sub(rf"\1{HIDDEN}", text)
    text = URL_CREDENTIALS.sub(rf"\1{HIDDEN}@", text)
    text = URL_KEY.sub(rf"\1{HIDDEN}", text)
    for command, option in COMMANDS:
        text = command.sub(lambda match: option.sub(rf"\1{HIDDEN}", match.group()), text)
    for pattern in (SECRET_OPTION, SECRET_ASSIGNMENT, SECRET_VARIABLE, SECRET_SENTENCE):
        text = pattern.sub(rf"\1{HIDDEN}", text)
    return EMAIL.sub("[EMAIL]", text)
