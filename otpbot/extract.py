"""Pull one-time codes and verification links out of an email."""

import html
import re

# A code is 4-8 digits, optionally split by a space or dash ("439-729", "1234-5678").
# Grouped forms come first so a whole split code is captured, not just half of it.
SEP = r"[\s\u2013\u2014-]"
CODE = rf"\d{{4}}{SEP}\d{{4}}|\d{{4,8}}|\d{{3}}{SEP}?\d{{3}}(?:{SEP}?\d{{2,3}})?"
OTP_PATTERNS = [
    re.compile(rf"(?i)(?:code|otp|pin|passcode|verification|কোড)[^\d]{{0,40}}({CODE})"),
    re.compile(rf"(?i)({CODE})[^\d]{{0,20}}(?:is your|is the)"),
    re.compile(r"\b(\d{6})\b"),
    re.compile(r"\b(\d{4,8})\b"),
]
YEAR_RE = re.compile(r"(?:19|20)\d{2}")

LINK_RE = re.compile(r"https?://[^\s<>\"')]+")
LINK_KEYWORDS = ("verify", "confirm", "activate", "token", "auth", "login", "reset")

# Stylesheets and scripts carry digits (e.g. "color: #333333") that are not codes.
STYLE_SCRIPT_RE = re.compile(r"(?is)<(?:script|style)\b[^>]*>.*?</(?:script|style)>")
COMMENT_RE = re.compile(r"(?s)<!--.*?-->")
TAG_RE = re.compile(r"<[^>]+>")


def strip_noise(raw: str) -> str:
    """Drop comments, stylesheets and scripts but keep the tags (and their hrefs)."""
    return STYLE_SCRIPT_RE.sub(" ", COMMENT_RE.sub(" ", raw))


def html_to_text(raw: str) -> str:
    return html.unescape(TAG_RE.sub(" ", strip_noise(raw)))


def body_text(msg) -> str:
    text = msg.text or html_to_text(msg.html or "")
    return re.sub(r"\s+", " ", text).strip()


def extract_otp(subject: str, text: str):
    for source in (subject or "", text):
        for pat in OTP_PATTERNS:
            for m in pat.finditer(source):
                code = m.group(1)
                # A 19xx/20xx number is a date or copyright line, not a code.
                if YEAR_RE.fullmatch(code):
                    continue
                return code
    return None


def extract_links(msg) -> list:
    # Links usually live in href attributes, so search the markup, not the stripped text.
    raw = html.unescape((msg.text or "") + " " + strip_noise(msg.html or ""))
    out = []
    for url in LINK_RE.findall(raw):
        if any(k in url.lower() for k in LINK_KEYWORDS) and url not in out:
            out.append(url)
    return out[:2]
