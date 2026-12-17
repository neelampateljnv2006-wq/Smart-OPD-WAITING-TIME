"""Dependency-free SVG captcha (works offline, no Pillow, no third-party service)."""

import hashlib
import hmac
import os
import random
import secrets
import time

_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # no 0/O/1/I confusion
CAPTCHA_TTL_SECS = 300
_SESSION_KEY = "captcha"


def captcha_enabled() -> bool:
    return os.environ.get("SMART_OPD_CAPTCHA", "1").strip().lower() not in ("0", "false", "no", "off")


def _digest(answer: str, salt: str) -> str:
    return hashlib.sha256(f"{salt}:{answer.upper()}".encode("utf-8")).hexdigest()


def new_captcha(session) -> str:
    """Create a captcha, store only a salted hash in the session, and return SVG markup."""
    answer = "".join(secrets.choice(_ALPHABET) for _ in range(5))
    salt = secrets.token_hex(8)
    session[_SESSION_KEY] = {"h": _digest(answer, salt), "s": salt, "exp": int(time.time()) + CAPTCHA_TTL_SECS}

    rnd = random.SystemRandom()
    parts = ['<svg xmlns="http://www.w3.org/2000/svg" width="170" height="52" viewBox="0 0 170 52" role="img" aria-label="Captcha">',
             '<rect width="170" height="52" rx="6" fill="#eef2f1"/>']
    for _ in range(6):
        parts.append(
            f'<line x1="{rnd.randint(0,170)}" y1="{rnd.randint(0,52)}" x2="{rnd.randint(0,170)}" y2="{rnd.randint(0,52)}" '
            f'stroke="#{rnd.choice(["0f766e","6b7280","b45309","1d4ed8"])}" stroke-width="1" opacity="0.45"/>'
        )
    for i, ch in enumerate(answer):
        x, y = 18 + i * 29, rnd.randint(33, 40)
        rot = rnd.randint(-22, 22)
        col = rnd.choice(["#0f172a", "#0f766e", "#7c2d12", "#1e3a8a", "#581c87"])
        size = rnd.randint(26, 31)
        parts.append(
            f'<text x="{x}" y="{y}" font-family="Verdana,Arial,sans-serif" font-weight="700" font-size="{size}" fill="{col}" '
            f'transform="rotate({rot} {x} {y})">{ch}</text>'
        )
    for _ in range(40):
        parts.append(f'<circle cx="{rnd.randint(0,170)}" cy="{rnd.randint(0,52)}" r="1" fill="#475569" opacity="0.5"/>')
    parts.append("</svg>")
    return "".join(parts)


def verify_captcha(session, user_answer: str) -> bool:
    """Single-use check: the stored captcha is always consumed, right or wrong."""
    stored = session.pop(_SESSION_KEY, None)
    if not stored or not user_answer:
        return False
    if int(stored.get("exp", 0)) < int(time.time()):
        return False
    expected = stored.get("h", "")
    given = _digest(str(user_answer).strip(), stored.get("s", ""))
    return hmac.compare_digest(expected, given)
