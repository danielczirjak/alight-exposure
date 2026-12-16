"""Strict input checking (spec §3, §4): JSON parsing, field sets, primitive types and formats.

Every failure raises a 422 validation_failed ApiError.
"""
import hashlib
import json
import re

from .errors import invalid

_PART = r"(0|[1-9][0-9]{0,8})"
VERSION_RE = re.compile(rf"{_PART}\.{_PART}\.{_PART}")
PACKAGE_RE = re.compile(r"[a-z0-9][a-z0-9-]{0,63}")
ID_RE = re.compile(r"[A-Za-z0-9_.:-]{1,64}")


# ---------- JSON ----------

def _reject_constant(name):
    raise ValueError(f"{name} is not JSON")


def _unique_pairs(pairs):
    out = {}
    for key, value in pairs:
        if key in out:
            raise ValueError(f"duplicate field {key!r}")
        out[key] = value
    return out


def parse_json(raw: bytes):
    """Parse a request body. NaN/Infinity and duplicate keys are malformed."""
    try:
        text = raw.decode("utf-8")
        value = json.loads(text, parse_constant=_reject_constant, object_pairs_hook=_unique_pairs)
        if b"\\u" in raw:
            canonical(value).encode("utf-8")   # a \u escape may hold a lone surrogate
        return value
    except (UnicodeError, ValueError, RecursionError) as exc:
        raise invalid(f"malformed JSON body: {exc}") from None


def canonical(value) -> str:
    """One text per JSON value: equal parsed JSON gives equal text (1, 1.0 and true differ)."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def digest_of(value) -> str:
    return hashlib.sha256(canonical(value).encode("utf-8")).hexdigest()


# ---------- objects and primitives ----------

def obj(value, required, optional=(), where="body"):
    """`value` must be an object holding every required field and nothing unnamed."""
    if not isinstance(value, dict):
        raise invalid(f"{where} must be an object")
    allowed = set(required) | set(optional)
    for key in value:
        if key not in allowed:
            raise invalid(f"{where} has unknown field {key!r}")
    for key in required:
        if key not in value:
            raise invalid(f"{where} is missing {key!r}")
    return value


def is_int(value) -> bool:
    return type(value) is int  # bool and float are not integers


def int_in(value, low, high, name):
    if not is_int(value) or value < low or (high is not None and value > high):
        bound = f"{low}..{high}" if high is not None else f">= {low}"
        raise invalid(f"{name} must be an integer {bound}")
    return value


def day(value, name="day"):
    return int_in(value, 0, None, name)


def string(value, name):
    if not isinstance(value, str):
        raise invalid(f"{name} must be a string")
    return value


def nonempty_string(value, name):
    if not isinstance(value, str) or value == "":
        raise invalid(f"{name} must be a non-empty string")
    return value


def ident(value, name):
    if not isinstance(value, str) or not ID_RE.fullmatch(value):
        raise invalid(f"{name} must match ^[A-Za-z0-9_.:-]{{1,64}}$")
    return value


def package(value, name="package"):
    if not isinstance(value, str) or not PACKAGE_RE.fullmatch(value):
        raise invalid(f"{name} must match ^[a-z0-9][a-z0-9-]{{0,63}}$")
    return value


def parse_version(text):
    """'1.10.0' -> (1, 10, 0); None when the text is not a version."""
    if not isinstance(text, str):
        return None
    match = VERSION_RE.fullmatch(text)
    if not match:
        return None
    return (int(match.group(1)), int(match.group(2)), int(match.group(3)))


def version(value, name="version"):
    parsed = parse_version(value)
    if parsed is None:
        raise invalid(f"{name} must be MAJOR.MINOR.PATCH")
    return parsed


def windows(value, name="windows"):
    if not isinstance(value, list) or not value:
        raise invalid(f"{name} must be a non-empty list")
    seen = set()
    for item in value:
        int_in(item, 0, 6, f"{name} entry")
        if item in seen:
            raise invalid(f"{name} entries must be distinct")
        seen.add(item)
    return list(value)


def criticality(value, name="criticality"):
    return int_in(value, 1, 5, name)


def ranges(value):
    """1 to 10 ranges -> list of (introduced tuple or None, fixed tuple or None)."""
    if not isinstance(value, list) or not 1 <= len(value) <= 10:
        raise invalid("ranges must hold 1 to 10 ranges")
    parsed = []
    for item in value:
        obj(item, ("introduced", "fixed"), where="range")
        low = None if item["introduced"] is None else version(item["introduced"], "introduced")
        high = None if item["fixed"] is None else version(item["fixed"], "fixed")
        if low is not None and high is not None and not low < high:
            raise invalid("introduced must be older than fixed")
        parsed.append((low, high))
    return parsed
