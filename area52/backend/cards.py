"""The one card shape every adapter returns and the frontend renders (spec section 4)."""
import re
from datetime import datetime, timezone

from .history import SPARK_KEYS

STATUSES = {"up", "degraded", "down", "unknown"}
TONES = {"neutral", "info", "good", "warn", "bad"}

_URL = re.compile(r"\S+://\S+")
_IP = re.compile(r"\b\d{1,3}(?:\.\d{1,3}){3}(?::\d+)?\b")
# keyword + attached/joined value ("token=x", "PIHOLE_PASSWORD=x", "--password x", "Authorization: Bearer x").
# Boundaries are (?<!alnum)/(?!alnum) rather than \b so "_"/"-" count as separators: \b treats "_" as a word
# char, so it missed env-var-style names like ACCESS_TOKEN=x or SECRET_KEY=x. A value is only consumed when
# the keyword is in assignment form (key[:=]val, "key = val", "Authorization: Bearer val") or CLI flag form
# ("--password val"); bare prose ("token expired", "password incorrect") has no "="/":"/leading "--" so it's
# left untouched and stays readable. When a value IS redacted, the keyword (and any compound "_key"/"-name"
# suffix, e.g. the "_key" of "secret_key=") is folded into the same "[redacted]" rather than kept beside it.
# Quantifiers are possessive (`*+`/`++`, Python 3.11+) so a keyword with no "="/":" anywhere after it (e.g.
# "token" followed by 40k spaces) fails in one linear pass instead of backtracking quadratically. clean_reason
# also pre-caps input to 512 chars before any regex runs, so even a pathological alternative has a fixed,
# small worst case regardless of how long the raw reason string is.
# ponytail: single-token values only; quoted multi-word values or "-p x" slip through, so cmdlines are dropped
# at the source (hostexport.parse_falco) and this stays defense-in-depth.
# ponytail: colon-form ("token: X") is ambiguous with a sentence that happens to use a colon after the
# keyword (e.g. "Invalid token: connection refused" -> only "connection" is folded into "[redacted]"); this
# favors over-redaction (readability) over under-redaction (a leak), and the app's actual reason strings
# (describe(), Falco rule text, "N not running/healthy") never hit this shape today. Revisit if a real
# adapter reason starts producing "<keyword>: <sentence>" text.
# Two more alternatives close residuals found in review: a bare token after "bearer"/"basic" with no "="/":"
# (e.g. "Bearer eyJ...sig", "Basic dXNlcjpwYXNz==") needs its own branch since the assignment-form alt above
# only fires on "="/":"; and a JSON-quoted keyword key ('"password": "hunter2"') needs a quote-aware branch
# since \S*+ in the assignment-form alt would stop at the value's closing quote-adjacent char, not scrub past
# it cleanly. Both stay possessive/anchored the same way for the same linear-time reason.
# The JSON-key alt also allows an optional leading alnum/_/- prefix directly before the keyword (e.g.
# "access_token", "client_secret", "my-api-key", and glued camelCase like "accessToken"/"clientSecret" via
# the (?i) flag) so a real OAuth/API key name doesn't have to start with the keyword; that leading group is
# deliberately NOT possessive (unlike every other quantifier here) because "my-api-key" needs to backtrack
# off a too-greedy leading match to land on "api-key" as the keyword -- the 512-char pre-cap is what keeps
# this one bounded instead of possessive quantifiers.
# Glued forms like "xBearer <tok>" (no separator before the keyword) are NOT redacted, consistent with this
# file's mid-word boundary rule (see "tokenizer"/"passwordless" above) -- a keyword must start at a
# non-alnum/start-of-string boundary, and this is accepted as the same readability/under-redaction tradeoff.
# The JSON-key alt's value quote is OPTIONAL on close ("[^"]*+"?): clean_reason pre-caps input to 512 chars
# before this regex ever runs, so a long value (a JWT, a 600-char password) can have its closing quote fall
# past the cap; requiring the close would leave the whole value -- unmatched, unredacted -- sitting in the
# output. Matching to end-of-string instead is fail-closed. The value itself is escape-aware
# ((?:\\.|[^"\\])*+, and the '-quoted sibling below the same with ' swapped in) so an escaped quote inside
# the value (e.g. "ab\"SECRET") is consumed as data, not mistaken for the real closing quote.
# The bare bearer/basic alt can over-redact prose that isn't a credential at all, e.g. "Basic authentication
# failed" -> "[redacted] failed" once "authentication" clears the 8-char token-shape floor; accepted as
# fail-closed, same readability/under-redaction tradeoff as the rest of this file.
_KW = r"(?:api[_-]?key|apikey|token|password|passwd|pass|pwd|secret|authorization|bearer)"
_SECRET = re.compile(
    r"(?i)(?<![A-Za-z0-9])" + _KW + r"(?:[_-][A-Za-z0-9]+)*(?![A-Za-z0-9])"
    r"\s*+[:=]\s*+(?:(?:bearer|basic)\s++)?+\S*+"
    r"|(?<![A-Za-z0-9-])--" + _KW + r"(?:[_-][A-Za-z0-9]+)*(?![A-Za-z0-9])\s++\S*+"
    r"|(?<![A-Za-z0-9])(?:bearer|basic)\s++[A-Za-z0-9._~+/=-]{8,}+"
    r'|"[A-Za-z0-9_-]*' + _KW + r'(?:[_-][A-Za-z0-9]+)*"\s*+:\s*+"(?:\\.|[^"\\])*+"?'
    r"|'[A-Za-z0-9_-]*" + _KW + r"(?:[_-][A-Za-z0-9]+)*'\s*+:\s*+'(?:\\.|[^'\\])*+'?"
)


def iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def clean_reason(text: str) -> str:
    text = (text or "")[:512]
    text = _URL.sub("[url]", text)
    text = _IP.sub("[host]", text)
    text = _SECRET.sub("[redacted]", text)
    return text[:120]


def lan(sub):
    return f"https://{sub}.area52.lan"


def stale(generated, max_s):
    """True if an ISO 'generated' timestamp (from hostexport/export.py) is older than max_s seconds.
    Missing/unparseable -> not stale (caller had no export at all, a different failure mode)."""
    if not generated:
        return False
    try:
        age = (datetime.now(timezone.utc) - datetime.fromisoformat(generated.replace("Z", "+00:00"))).total_seconds()
    except ValueError:
        return False
    return age > max_s


def card(id, title, status, stats=(), *, icon=None, reason="", link="", interval=60, updated=None, **extra):
    if status not in STATUSES:
        raise ValueError(f"bad status {status!r}")
    stats = list(stats)
    for s in stats:
        if s.get("tone", "neutral") not in TONES:
            raise ValueError(f"bad tone {s.get('tone')!r}")
        if s.get("spark") and s["spark"] not in SPARK_KEYS:
            raise ValueError(f"bad spark key {s['spark']!r}")
    if status != "up" and not reason:
        raise ValueError(f"card {id!r} is {status} without a reason")
    for f in extra.get("feed", []):
        if f.get("tone", "neutral") not in TONES:
            raise ValueError(f"bad feed tone {f.get('tone')!r}")
    if link and not link.startswith("https://"):
        raise ValueError(f"card {id!r} link must be https://")
    return {
        "id": id,
        "title": title,
        "icon": f"{id}.png" if icon is None else icon,  # "" = no upstream icon, frontend draws the letter
        "status": status,
        "reason": clean_reason(reason),
        "stats": stats,
        "link": link,
        "interval": interval,
        "updated": updated or iso(datetime.now(timezone.utc)),
        **extra,
    }
