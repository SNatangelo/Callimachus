# core/report/human/privacy.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Local-path privacy boundary for the self-contained human HTML report."""

from __future__ import annotations

import re
from typing import Any, Mapping, NamedTuple


_OMITTED = "[local path omitted]"
# Public URL schemes.  A protocol-relative ``//host/share`` is never treated
# as a URL: it is indistinguishable from a UNC path (``Path.as_posix()``).
_URL_START = r"\b(?:https?|ftps?|s3|gs|git)://"
_PUBLIC_URL = re.compile(r"(?i)" + _URL_START + r"[^\s<>\"']+")
# A nested public URL inside a kept URL tail; stops at the next query marker.
_NESTED_URL_HEAD = re.compile(r"(?i)" + _URL_START + r"[^\s<>\"'?,;&#]*")
_MESSAGE_PLACEHOLDER_RATIO = re.compile(
    r"\{[A-Za-z_][A-Za-z0-9_]*\}/\{[A-Za-z_][A-Za-z0-9_]*\}"
)
# Characters that may follow the start of a path; a path ends at whitespace,
# a quote, an angle bracket or a backtick (Markdown code span).
_TAIL = r"[^\s\"'<>`]*"
_SEGMENT_CHARS = r"[^\s\"'<>`/]"
# A route placeholder (``/users/{id}``, ``/users/:id``) is not a local path.
_FIRST_SEGMENT = r"(?=/+[^\s\"'<>`/{:])"
_TWO_SEGMENTS = (
    r"(?=/+[^\s\"'<>`/{:][^\s\"'<>`/]*/+[^\s\"'<>`/])"
)
# Root directories of POSIX local paths.  A bare ``/word`` is never enough:
# manuscript prose and diagnostics contain ``and/or``, ``5 mg /kg``, ``/noise``,
# so a root must be followed by a further segment (or be the whole value).
# Case-insensitive roots (macOS/Windows file systems) are the unambiguous ones;
# common English words need the exact spelling and two further segments.
# "User-space" roots identify a person or a data share: everything after them
# on the line is omitted (a path may contain spaces).  System roots omit only
# the matched token, so prose naming ``/etc/hosts`` keeps its sentence.
_ROOTS_USER = "home|Users|root|mnt|private|Volumes|cygdrive"
_ROOTS_SYSTEM = "tmp|var|etc|opt|srv|usr|proc"
_ROOTS_MACOS = "Library|Applications"
_ROOTS_WORD_USER = "media|data|scratch|work|workspace|nfs|storage|export|sdcard"
_ROOTS_WORD_SYSTEM = "dev|run|net|snap|nix|app"
# A personal folder directly below a known mount, at the start of a path.  NAS
# mounts count only in this shape: elsewhere their names are ordinary words.
_HOME_BELOW_MOUNT = (
    r"(?<![\w</.\-%}~])/(?:nas|NAS|volume[0-9]+|"
    + "|".join((_ROOTS_USER, _ROOTS_SYSTEM, _ROOTS_WORD_USER, _ROOTS_WORD_SYSTEM))
    + r")/+(?:home|homes|Users)/+"
)
_WINDOWS_ROOTS_USER = "Users|Documents and Settings"
_WINDOWS_ROOTS_SYSTEM = r"Windows|ProgramData|Program Files(?: \(x86\))?"
# A path may follow punctuation in a diagnostic, but not a word character
# (Unicode-aware), another slash or an HTML tag opener.
_NOT_AFTER = r"(?<![\w</])"
# Site-relative routes and dataset locations that the generic fallback must
# not mistake for a local file (``GET /api/v1/items.json``).
_ROUTE_PREFIXES = (
    r"(?!/(?i:api|v\d+|datasets?|content|static|assets|files?|docs?|pmc|"
    r"articles?|downloads?|works|public|pub|search|journals?|pdf)/)"
)
_HTTP_VERB_BEFORE = "".join(
    f"(?<!{verb} )" for verb in ("GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS")
)


class _PathPattern(NamedTuple):
    regex: "re.Pattern[str]"
    user_space: bool
    skip_in_urls: bool = False
    # The match is the whole span: never stretched to a later quote or line end.
    bounded: bool = False


def _posix(roots: str, *, exact: bool, depth: str, user_space: bool) -> _PathPattern:
    flags = "" if exact else "(?i)"
    return _PathPattern(
        re.compile(flags + _NOT_AFTER + "/+(?:" + roots + ")" + depth + _TAIL), user_space
    )


def _backslash_roots(roots: str, *, user_space: bool) -> _PathPattern:
    return _PathPattern(
        re.compile(
            r"(?i)(?<![\w\\])\\(?:" + roots + r")\\(?=[^\s\\\"'<>`{:])" + _TAIL
        ),
        user_space,
    )


_PATH_PATTERNS = (
    # file: URI.
    _PathPattern(re.compile(r"(?i)(?<!\w)file:(?=/|[A-Za-z]:[\\/])" + _TAIL), True),
    # Windows drive path; the system folders omit only the token.
    _PathPattern(
        re.compile(
            r"(?i)(?<!\w)[A-Z]:[\\/](?!(?:" + _WINDOWS_ROOTS_SYSTEM + r")(?:[\\/]|$))"
            + _TAIL
        ),
        True,
    ),
    _PathPattern(
        re.compile(
            r"(?i)(?<!\w)[A-Z]:[\\/](?:" + _WINDOWS_ROOTS_SYSTEM + r")(?:[\\/]|$)" + _TAIL
        ),
        False,
    ),
    # UNC share: ``//host/share`` or ``\\host\share`` after a delimiter, and
    # ``\\host\share`` (backslash separator only) anywhere, which keeps the
    # LaTeX line break ``x\\y/z`` out.
    _PathPattern(
        re.compile(r"(?<![^\s\"'=:(\[,;])(?:\\\\|//)[^\\/\s]+[\\/][^\\/\s]+" + _TAIL),
        True,
    ),
    _PathPattern(re.compile(r"(?<!\\)\\\\[^\\/\s]+\\[^\\/\s]+" + _TAIL), True),
    # Windows paths without a drive, POSIX roots written with backslashes
    # (case-insensitive), and environment-variable prefixes.
    _backslash_roots(_WINDOWS_ROOTS_USER + "|" + _ROOTS_USER, user_space=True),
    _backslash_roots(_WINDOWS_ROOTS_SYSTEM + "|" + _ROOTS_SYSTEM, user_space=False),
    _PathPattern(re.compile(r"(?i)(?<![\w\\/])Users\\[^\s\\/\"'<>`]+\\" + _TAIL), True),
    _PathPattern(re.compile(r"%[A-Za-z_][A-Za-z0-9_]*%[\\/]" + _TAIL), True),
    # POSIX absolute path under a known root with at least one more segment.
    _posix(_ROOTS_USER, exact=False, depth=_FIRST_SEGMENT, user_space=True),
    _posix(_ROOTS_SYSTEM, exact=False, depth=_FIRST_SEGMENT, user_space=False),
    _posix(_ROOTS_MACOS, exact=True, depth=_FIRST_SEGMENT, user_space=False),
    _posix(_ROOTS_WORD_USER, exact=True, depth=_TWO_SEGMENTS, user_space=True),
    _posix(_ROOTS_WORD_SYSTEM, exact=True, depth=_TWO_SEGMENTS, user_space=False),
    # Unquoted, only the token is omitted.  With spaces, the path must be quoted
    # or bracketed, and ends at the first closing quote or bracket.
    _PathPattern(
        re.compile(_HOME_BELOW_MOUNT + r"(?=[^\s\"'<>`/{:])" + _TAIL), False, True, True
    ),
    _PathPattern(
        re.compile(
            r"(?<=[\"'`(\[])" + _HOME_BELOW_MOUNT
            + r"(?=[^\s\"'`()\[\]/{:])[^\"'`()\[\]\r\n]+(?=[\"'`)\]])"
        ),
        False,
        True,
        True,
    ),
    # A POSIX root on its own is a path only when it is the whole value.
    _PathPattern(
        re.compile(
            r"(?i)^\s*(/+(?:" + _ROOTS_USER + "|" + _ROOTS_SYSTEM + r"|(?-i:"
            + _ROOTS_MACOS + "|" + _ROOTS_WORD_USER + "|" + _ROOTS_WORD_SYSTEM + r"))/*)\s*$"
        ),
        True,
    ),
    # MSYS / Git Bash drive ``/c/Users/jane/m.pdf``.
    _PathPattern(
        re.compile(
            _NOT_AFTER + r"/[A-Za-z](?=/" + _SEGMENT_CHARS + r"+/" + _SEGMENT_CHARS + r")"
            + _TAIL
        ),
        True,
        True,
    ),
    # Generic fallback: an absolute path with two or more segments that ends
    # in a file name with an alphabetic extension, e.g. ``/nas/jane/m.pdf``.
    # URL-like tokens (``?``, ``=``, ``{``), DOI-like suffixes, route prefixes
    # and ``GET /...`` do not match, and it never applies inside a URL.
    _PathPattern(
        re.compile(
            _HTTP_VERB_BEFORE + _NOT_AFTER + _ROUTE_PREFIXES
            + r"(?:/[^\s\"'<>`/?#{}=&*]+)+/[^\s\"'<>`/?#{}=&*]*"
            r"\.[A-Za-z][A-Za-z0-9]{0,7}(?!\.?[\w/#=&{}*?-])"
        ),
        False,
        True,
    ),
    # A run of three or more slashes is never prose.
    _PathPattern(re.compile(_NOT_AFTER + r"/{3,}[^\s\"'<>`]+"), True),
    # ``~/x`` and ``~user/x`` (a user name of two or more characters followed
    # by a further segment; ``~N/2`` and ``~k/n`` are prose).
    _PathPattern(re.compile(r"(?<![\w~])~/" + _TAIL), True),
    _PathPattern(
        re.compile(r"(?<![\w~])~[A-Za-z_][A-Za-z0-9_.-]+/" + _SEGMENT_CHARS + _TAIL), True
    ),
    # Parent-directory relative path.
    _PathPattern(re.compile(r"(?<![\w.])\.\./" + _TAIL), False),
    # The filesystem root on its own.
    _PathPattern(re.compile(r"^\s*(/)\s*$"), True),
)
_QUOTES = "'\"`"
_LINE_BREAKS = re.compile("[\r\n\x0b\x0c\x85\u2028\u2029]")
# A quote followed by one of these characters (or the end) closes a quoted path;
# ``o'brien`` inside a quoted path does not.
_PATH_CONTINUATION = "_/\\-"
_TRAILING_PUNCTUATION = ".,;:!?)]}"


def _mask(match: "re.Match[str]") -> str:
    return " " * len(match.group())


def _mask_public_url_head(match: "re.Match[str]") -> str:
    """Hide a public URL, but keep any query or comma-joined tail visible.

    ``https://host/x?f=/home/u/m.pdf`` and ``https://host/x,/home/u/m.pdf``
    carry a local path after the URL proper; the URL scheme, host and path
    stay public identifiers.  A URL nested in the kept tail
    (``?url=https://host/x``) is a public identifier too and is masked.
    """
    url = match.group()
    cut = len(url)
    for marker in "?,;":
        position = url.find(marker, url.find("://") + 3)
        if position != -1:
            cut = min(cut, position)
    return " " * cut + _NESTED_URL_HEAD.sub(_mask, url[cut:])


def _line_end(value: str, start: int) -> int:
    found = _LINE_BREAKS.search(value, start)
    return found.start() if found else len(value)


def _closing_quote(value: str, quote: str, start: int, limit: int) -> int | None:
    """Return the last qualifying closer of *quote* on the line, if any.

    A quoted path may contain the quote character (``'/Users/j/Students'
    Theses/m.pdf'``), so the last closer is taken, not the first.
    """
    closer = None
    position = value.find(quote, start + 1, limit)
    while position != -1:
        following = value[position + 1 : position + 2]
        if not following or not (
            following.isalnum() or following in _PATH_CONTINUATION
        ):
            closer = position
        position = value.find(quote, position + 1, limit)
    return closer


def _path_end(
    value: str, start: int, end: int, user_space: bool, in_url: bool,
    bounded: bool,
) -> int:
    """Return the end of the omitted span for a path detected at *start*.

    A path may contain spaces and quotes, so its end is not the first
    whitespace.  A path opened by a quote or backtick ends at the last
    qualifying closer, else (fail closed) at the end of the line.  An unquoted
    user-space path runs to the end of the line; an unquoted system path or
    generic file path is omitted as a token only, without trailing
    punctuation.  A path inside a URL query cannot contain whitespace.
    """
    if in_url:
        return end
    if bounded:
        while value[end - 1] in _TRAILING_PUNCTUATION:
            end -= 1
        return end
    limit = _line_end(value, start)
    opener = value[start - 1] if start else ""
    if opener and opener in _QUOTES:
        closer = _closing_quote(value, opener, start, limit)
        return max(end, closer if closer is not None else limit)
    if user_space:
        return max(end, limit)
    while end > start + 1 and value[end - 1] in _TRAILING_PUNCTUATION:
        end -= 1
    return end


def _local_path_spans(value: str) -> list[tuple[int, int]]:
    """Return merged ``(start, end)`` spans of local paths found in *value*."""
    # The probe keeps the offsets of *value* so that spans can be replaced.
    probe = _PUBLIC_URL.sub(_mask_public_url_head, value)
    url_spans = [found.span() for found in _PUBLIC_URL.finditer(value)]
    # Localized messages contain count ratios such as ``{success}/{calls}``.
    # Remove only that exact placeholder grammar; braces otherwise remain a
    # valid delimiter and cannot hide an absolute path.
    probe = _MESSAGE_PLACEHOLDER_RATIO.sub(_mask, probe)
    spans: list[tuple[int, int]] = []
    for path_pattern in _PATH_PATTERNS:
        pattern = path_pattern.regex
        for match in pattern.finditer(probe):
            group = 1 if pattern.groups else 0
            start, end = match.span(group)
            in_url = any(first <= start < last for first, last in url_spans)
            if in_url and path_pattern.skip_in_urls:
                continue
            spans.append(
                (start, _path_end(
                    value, start, end, path_pattern.user_space, in_url,
                    path_pattern.bounded,
                ))
            )
    merged: list[tuple[int, int]] = []
    for start, end in sorted(spans):
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(end, merged[-1][1]))
        else:
            merged.append((start, end))
    return merged


def contains_local_path(value: str) -> bool:
    """Return whether *value* contains a local absolute path or file URI.

    Complete HTTP(S) URLs are deliberately public identifiers, even when their
    URL path resembles a local path; a local path carried in a URL query or
    after a comma is still detected.  Other strings are checked conservatively
    because report data can contain free-form diagnostics, but only real
    absolute-path shapes match, so ordinary prose never does.
    """
    return bool(_local_path_spans(value))


def _omit_local_paths(value: str) -> str:
    """Replace only the local-path spans of *value*, keeping surrounding text."""
    pieces: list[str] = []
    cursor = 0
    for start, end in _local_path_spans(value):
        pieces.append(value[cursor:start])
        pieces.append(_OMITTED)
        cursor = end
    pieces.append(value[cursor:])
    return "".join(pieces)


def sanitize_local_paths(value: Any) -> Any:
    """Return a detached JSON-compatible value with local path spans omitted.

    A path in an object key cannot be omitted without changing its audit shape,
    so it is rejected.  Within a string value only the matched path span is
    replaced; the rest of the text is preserved.
    """
    if isinstance(value, str):
        return _omit_local_paths(value)
    if isinstance(value, list):
        return [sanitize_local_paths(item) for item in value]
    if isinstance(value, tuple):
        return [sanitize_local_paths(item) for item in value]
    if isinstance(value, Mapping):
        sanitized: dict[str, Any] = {}
        for key, item in value.items():
            if not isinstance(key, str):
                raise ValueError("human report privacy requires string object keys")
            if contains_local_path(key):
                raise ValueError("human report privacy cannot omit a local path object key")
            sanitized[key] = sanitize_local_paths(item)
        return sanitized
    return value


def reject_local_paths(value: Any) -> None:
    """Fail closed when caller-provided renderer data still contains a path."""
    if isinstance(value, str):
        if contains_local_path(value):
            raise ValueError("human report projection contains a local path")
        return
    if isinstance(value, (list, tuple)):
        for item in value:
            reject_local_paths(item)
        return
    if isinstance(value, Mapping):
        for key, item in value.items():
            if not isinstance(key, str):
                raise ValueError("human report projection requires string object keys")
            if contains_local_path(key):
                raise ValueError("human report projection contains a local path object key")
            reject_local_paths(item)
