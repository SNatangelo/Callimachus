# core/fetch/extraction/ancillary_documents.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Deterministic recognition of documents that are not the cited work's body.

A supplement, a repository cover sheet or a viewer shell can be perfectly
readable text and still not be the cited article.  The URL check keeps such
documents out of the fetch queue; the text check rejects them when they arrive
anyway.
"""

from __future__ import annotations

import re
import urllib.parse
from pathlib import Path

try:
    from core.parse.word_lists import any_of, word_list
except ImportError:  # pragma: no cover - direct execution
    from parse.word_lists import any_of, word_list


# Publisher-specific supplement markers, searched in the whole URL.
_ANCILLARY_URL_RE = re.compile(
    r"-supp\.pdf(?:$|[?#\s])|"
    r"_supp\.pdf(?:$|[?#\s])|_esi\.pdf(?:$|[?#\s])|"
    # RSC supplementary data; Frontiers "Data_Sheet_1", "Table_2", "Image_3"
    # files; arXiv ancillary files.
    r"/suppdata/|"
    r"/file/(?:data_sheet|table|image|video|presentation)_\d+\.|"
    r"arxiv\.org/src/[^/]+/anc/|"
    # Publisher supplement files: Elsevier and PMC "multimedia components",
    # Springer Nature electronic supplementary material, HighWire data
    # supplements, medRxiv/bioRxiv media, JAMA and eLife supplement numbers,
    # Wiley supporting files.
    r"(?<![a-z0-9])mmc\d+\.(?:pdf|docx?|xlsx?|zip)|"
    r"_moesm\d+_esm\b|"
    r"/(?:content(?:/[a-z0-9]+)?|doi)/suppl/|"
    r"(?<=[/.])dc(?:\d+|supplemental)/|"
    r"(?<![a-z0-9])media-\d+\.pdf|"
    r"(?<![a-z])supp\d+(?=[_.\-])|"
    r"(?<![a-z0-9])sup-\d{4}",
    re.IGNORECASE,
)
# Generic supplement words.  The unambiguous words are bounded by letters only
# ("_" is a word character): "nejmoa1801005_appendix.pdf".  They are applied
# only to a document file name or to a directory segment that is the whole
# word, never to the full URL: article slugs
# ("supplemental_oxygen_in_critically_ill..."), agency pages and "/dataset/"
# repository pages are not supplements.
_ANCILLARY_WORD_RE = re.compile(
    r"(?<![a-z])(?:supplementary|supplemental|appendix|appendices|"
    r"supporting[ _-]?information|suppl(?:ement)?[ _-]?file)(?![a-z])",
    re.IGNORECASE,
)
# "supplement", "dataset", "data set" and "si<N>" also name articles
# ("The-Cityscapes-Dataset-for-Scene-Understanding.pdf", "SI-2020-Editorial.pdf").
# A name with such a marker is ancillary only when it has fewer than two title
# words, whatever separates the tokens ("-", "_", space, "+").  A title word is
# an alphabetic token of three letters or more that is not a marker or a
# qualifier; a token with a digit never is.  "si<N>" followed directly by a
# year is not a marker: "SI_121_2020.pdf" stays eligible (the cover checks on the
# text catch a real SI file).  Three markers decide whatever the title words are:
# "si" + a zero-padded three-digit number ("lung-cancer-si-001.pdf"), "supplement"
# as the last token before any numbers ("Smith-Jones-Supplement.pdf"), and
# "online supplement" ("online-supplement-lung-cancer-trial.pdf").  Trade-off: a
# "Supplement-to-the-2019-guidelines.pdf" article and a
# "pembrolizumab-trial-dataset.pdf" file have two title words and stay eligible,
# as do the same names with a "Supplement to <title>" file; the text cover
# checks catch a real supplement.
_NAME_TOKEN_SEPARATORS_RE = re.compile(r"[\s_+-]+")
_YEAR_TOKEN_RE = re.compile(r"(?:19|20)\d\d")
_ANCILLARY_QUALIFIERS = frozenset({
    "data", "online", "material", "materials", "file", "files", "info", "information",
    "additional", "extra", "table", "tables", "figure", "figures", "fig", "web",
    "appendix", "esm", "mmc", "movie", "video", "audio", "methods", "results", "text",
    "note", "notes", "supporting",
})
_MIN_TITLE_WORDS = 2


def _marker_names_a_supplement(stem: str) -> bool:
    """A supplement/dataset/si<N> marker and fewer than two title words."""
    tokens = [t for t in _NAME_TOKEN_SEPARATORS_RE.split(stem.casefold()) if t]
    words = list(tokens)
    while words and words[-1].isdigit():
        words.pop()
    if words and words[-1] == "supplement":
        return True
    marker_at: set[int] = set()
    for i, token in enumerate(tokens):
        following = tokens[i + 1] if i + 1 < len(tokens) else ""
        if token == "online" and following == "supplement":
            return True
        if token == "si" and len(following) == 3 and following.isdigit() and following[0] == "0":
            return True
        if token in ("supplement", "dataset"):
            marker_at.add(i)
        elif token == "data" and following == "set":
            marker_at.update((i, i + 1))
        elif token == "si" and following.isdigit() and not _YEAR_TOKEN_RE.fullmatch(following):
            # "SI_121_2020" (volume, year) is an article; "si_001" is a supplement.
            after = tokens[i + 2] if i + 2 < len(tokens) else ""
            if not _YEAR_TOKEN_RE.fullmatch(after):
                marker_at.add(i)
        elif (
            token.startswith("si") and token[2:].isdigit()
            and not _YEAR_TOKEN_RE.fullmatch(token[2:])
            and not _YEAR_TOKEN_RE.fullmatch(following)
        ):
            marker_at.add(i)
    if not marker_at:
        return False
    title_words = sum(
        i not in marker_at and token.isalpha() and len(token) >= 3
        and token not in _ANCILLARY_QUALIFIERS
        for i, token in enumerate(tokens)
    )
    return title_words < _MIN_TITLE_WORDS


_DOCUMENT_EXTENSION_RE = re.compile(
    r"\.(?:pdf|docx?|xlsx?|csv|tsv|zip|pptx?|txt|rtf|odt|gz|tgz)$", re.IGNORECASE
)
# A directory that is itself the supplement ("/supplementary-material/x.pdf").
# "Supplement_1" and "Supplement 1" are journal supplement issues and do not
# match: the number breaks the whole-segment match.
_ANCILLARY_DIRECTORY_RE = re.compile(
    # ACS: ".../article-supplement/<id>/pdf/<x>_si_001/".
    r"(?:article[ _-])?(?:supplementary|supplemental|supplement|appendix|appendices)"
    r"(?:[ _-](?:materials?|information|data|files?|content))?"
    r"|supporting[ _-]?information",
    re.IGNORECASE,
)
# The last path segment and a query value are the supplement itself when they
# are the whole supplement name ("?type=supplementary", ".../supplementary-
# material", "?file=appendix_a").  A bare "appendix" is not enough there: it is
# also the anatomy page ".../health/body/appendix".
_ANCILLARY_LEAF_RE = re.compile(
    r"(?:article[ _-])?(?:supplementary|supplemental|supplement)"
    r"(?:[ _-](?:materials?|information|data|files?|content))?"
    r"|(?:appendix|appendices)[ _-](?:[a-z0-9]|materials?|information|data|files?|content)"
    r"|supporting[ _-]?information",
    re.IGNORECASE,
)
# A web page name may put one short token before the leaf: "x-supplementary.html".
_ANCILLARY_WEB_LEAF_RE = re.compile(
    r"[a-z0-9]{1,12}[ _-](?:" + _ANCILLARY_LEAF_RE.pattern + ")", re.IGNORECASE
)
_WEB_EXTENSION_RE = re.compile(r"\.(?:s?html?|php|aspx?|jsp)$", re.IGNORECASE)
_FILE_QUERY_KEYS = frozenset(
    {"type", "name", "file", "filename", "attachment", "download", "path"}
)

# A publisher's cover for a document that accompanies an article.  Unambiguous
# headings are never the opening of a real article, so the heading alone
# rejects.  "Supplementary Materials for <title>" and "Supporting Information
# for <title>" put the title on the heading line, hence the " for " and ":"
# continuations; any other continuation is not accepted, so a title such as
# "Supporting information needs of caregivers" stays eligible.
# The "rel" group is the relation continuation (": ", " for ", " to:"); a heading
# without it stands alone and needs a corroborating sign (``_supplement_signs``).
_ANCILLARY_HEADING_RE = re.compile(
    r"(?:(?:electronic\s+|online\s+)?supplement(?:ary|al)\s+(?:materials?(?:\s+and\s+methods?)?|"
    r"information|data|appendix|web\s?appendix|online\s+content|"
    r"figures?(?:\s+and\s+tables?)?|tables?(?:\s+and\s+figures?)?|"
    r"digital\s+content(?:\s+\d+)?)|supporting\s+information|"
    r"data\s+supplement|online(?:[\s-]only)?\s+(?:data\s+)?supplement|"
    r"additional\s+file\s+\d+|(?:online|web)\s+appendix(?=\s+for\b))"
    r"(?:\s*\([a-z]{2,6}\))?"
    r"(?:$|(?P<rel>:|\s+for(?:[\s:]|$)|\s+to:))"
)
# Bare appendix headings match the whole line only: "Appendix: anatomy of the
# vermiform appendix" is an article title.
_ANCILLARY_APPENDIX_LINE_RE = re.compile(
    r"(?:(?:e|web|online\s)\s?)?appendix(?:\s+(?:[a-z]\d*|\d+))?|webappendix"
)
# A bare heading decides.  The one exception is a journal tab strip over a real
# article: "Article" and/or "Supplementary Material" as tab labels, the title,
# and an "Abstract" heading within the first few head lines, with the headings of
# an article body and no supplement caption line ("Table S1.", "Supplementary
# Figure 1.", "eTable 1.", "Table A1.").  Patterns use "[ \t]" and not "\s" at a
# line edge: "\s" spans newlines and makes a run of blank lines quadratic.
_SUPPLEMENT_CAPTION_RE = re.compile(
    r"^[ \t]*(?:"
    r"(?:supplement(?:ary|al)[ \t]+)?(?:fig(?:ure)?s?\.?|tables?)[ \t]*[AS]\d+"
    r"|supplement(?:ary|al)[ \t]+(?:fig(?:ure)?s?\.?|tables?|notes?|methods?|text)[ \t]*\d+"
    r"|e(?:figure|table|methods|appendix)[ \t]?\d+"
    r")",
    re.I | re.M,
)
_ARTICLE_BODY_HEADING_RE = re.compile(
    r"^[ \t]*(?:\d+\.?[ \t]*)?(?:introduction|background|methods?|materials?[ \t]+and[ \t]+methods|"
    r"results(?:[ \t]+and[ \t]+discussion)?|discussion|conclusions?)[ \t]*$", re.I | re.M
)
_TAB_STRIP_LABELS = frozenset({"article", "supplementary material"})
_TAB_STRIP_HEAD_LINES = 6
# A page also prints these words as a tab or a link, anywhere near its top.  An
# appendix or a numbered file is not such a label.
_TAB_LABEL_HEADING_RE = re.compile(
    r"(?:(?:electronic |online )?supplement(?:ary|al) (?:materials?|information|data)"
    r"|supporting information)"
)
# "Supplementary Material" on one line, "for <title>" on the next.
_RELATION_CONTINUATION_RE = re.compile(r"(?:for|to|accompanying|supplement to)\b")
# "Supplementary <anything>" as a heading of its own, past the page's top.
_SUPPLEMENT_SECTION_RE = re.compile(
    r"^[ \t]*supplement(?:ary|al)(?:[ \t]+[^\s.]+){1,5}[ \t\r]*$", re.I | re.M
)
# The words of the signs below live in core/fetch/config/supplement_signs.json.
_CONFIG = Path(__file__).resolve().parents[1] / "config"


def _words(key: str) -> str:
    return "(?:" + any_of(word_list("supplement_signs", key, _CONFIG), r"[ \t]+") + ")"


_LINE_LEAD = r"^[ \t]*(?:\d+\.?[ \t]*)?"
# The front matter ends at the first section heading, alone on its line or
# running into its text ("Abstract: We ...").
_FRONT_MATTER_END_RE = re.compile(
    _LINE_LEAD + _words("front_matter_headings") + r"[ \t]*(?:[:.\u2013\u2014][^\n]*|\r?)$", re.I | re.M
)
# What a journal prints on an article and not on its supplement, each as a line
# of its own in the front matter: a history date, a keywords line, or a journal
# line with volume and pages or article number.  Two blank runs never stand with
# only optional characters between them: a padded line would be read in cubic time.
_MONTH = _words("month_names") + r"\.?"
_DATE = (
    rf"(?:\d{{1,2}}(?:st|nd|rd|th)?[ \t-]+{_MONTH},?[ \t-]+(?:19|20)\d\d"
    rf"|{_MONTH}[ \t]+(?:\d{{1,2}}(?:st|nd|rd|th)?,?[ \t]+)?(?:19|20)\d\d"
    r"|(?:19|20)\d\d[-/.]\d{1,2}[-/.]\d{1,2}|\d{1,2}[-/.]\d{1,2}[-/.](?:19|20)\d\d)"
)
_HISTORY_WORD = _words("history_words") + r"\b"
_HISTORY_OR_KEYWORDS_LINE_RE = re.compile(
    rf"^[ \t]*[(\[]?(?:{_words('history_labels')}[ \t]*(?::[ \t]*)?)?{_HISTORY_WORD}[ \t]*(?::[ \t]*)?"
    rf"(?:on[ \t]+)?{_DATE}[)\]]?(?:[ \t\r]*(?:[.,][ \t\r]*)?$|[ \t]*[;,|/\u2022\u00b7][ \t]*{_HISTORY_WORD})"
    rf"|^[ \t]*{_words('keyword_labels')}[ \t]*(?:[:\u2013\u2014-]|\r?$)",
    re.I | re.M,
)
# The volume and pages of a journal line, which must end the line.
_JOURNAL_LINE_END_RE = re.compile(
    rf"(?:\b(?:19|20)\d\d(?:[ \t]+{_MONTH}(?:[ \t]+\d{{1,2}})?)?[ \t]*;[ \t]*\d{{1,4}}[ \t]*(?:\(\d{{1,4}}\))?[ \t]*:[ \t]*"
    r"|\((?:19|20)\d\d\)[ \t]*\d{1,4}[ \t]*:[ \t]*"
    r"|\b\d{1,4}[ \t]*\((?:19|20)\d\d\)[ \t]*(?=[a-z]?\d{4})"
    r"|\bvol(?:\.|ume)?[ \t]*\d{1,4}\b[^\n]{0,60}?(?:\bpp?\.|\bpages?\b|\barticle(?:[ \t]+number)?\b)[ \t]*:?[ \t]*)"
    r"[a-z]?\d{1,7}(?:[ \t]*[-\u2013][ \t]*[a-z]?\d{1,7})?"
    r"(?:[ \t]*[,(][ \t]*(?:19|20)\d\d\)?)?"
    r"(?:[ \t]*\.)?(?:[ \t]*(?:doi:|https?://(?:dx\.)?doi\.org/)[ \t]*\S+)?[ \t\r]*$",
    re.I,
)
_MAX_JOURNAL_NAME_CHARS = 80
_JOURNAL_LOWERCASE_WORDS = frozenset(word_list("supplement_signs", "journal_name_lowercase_words", _CONFIG))
# Signs of a supplement that win over any sign of the article, wherever they stand.
_SUPPLEMENT_ONLY_RE = re.compile(
    _LINE_LEAD + _words("supplement_headings") + r"[ \t\r]*(?:[:.][ \t\r]*)?$"
    rf"|^[ \t]*{_words('supplement_caption_labels')}[ \t]*S?\d{{1,3}}[ \t]*(?:[.:|\u2013\u2014-]|\r?$)"
    rf"|^[ \t]*S\d{{1,3}}[ \t]+{_words('numbered_item_words')}(?:\.|[ \t\r]*$)",
    re.I | re.M,
)
_SUPPLEMENT_PHRASES = word_list("supplement_signs", "supplement_phrases", _CONFIG)
_OWN_ARTICLE_OPENING_CHARS = 6000
_ARTICLE_SECTION_RE = re.compile(
    r"^[ \t]*(?:\d+\.?[ \t]*)?(abstract|introduction|methods|results|discussion"
    r"|(?:materials|patients|subjects)[ \t]+and[ \t]+methods|results[ \t]+and[ \t]+discussion)"
    r"[ \t\r]*$", re.I | re.M
)
_RUNNING_TEXT_WORDS = 40
# Ambiguous headings keep requiring a relation line: a protocol article (BMJ
# Open, Trials) carries the heading but no relation line.
_ANCILLARY_AMBIGUOUS_HEADINGS = frozenset({
    "protocol", "trial protocol", "study protocol", "statistical analysis plan",
    "data sharing statement", "peer review file",
})
_ANCILLARY_RELATION_LINE_PREFIXES = ("supplement to:", "protocol for:", "manuscript title:")
_ANCILLARY_RELATION_RE = re.compile(
    r"has been provided by the authors to give readers additional information"
    r"|formed part of the original submission and has been peer reviewed"
    r"|reviewers?['\u2019]?\s+comments|remarks to the author|author rebuttals?"
)
# The citation itself names such a document, so the file is the cited work.
_CITATION_NAMES_ANCILLARY_RE = re.compile(
    r"\bprotocol\s+for\b|\b(?:trial|study)\s+protocol\b"
    r"|\bsupplement(?:ary|al)?\s+(?:appendix|online\s+content)\b"
    r"|\b(?:web[\s-]?|online\s+|e-?)appendi(?:x|ces)\b|\bappendix\s+(?:[a-z]\d*|\d+)\b"
    r"|(?:^|[.;]\s+)appendix(?:\s+[a-z0-9])?\s*(?:[.;]|$)"
    r"|\badditional\s+files?\b|\bdata\s+supplement\b"
    r"|\bsupporting\s+information\b"
    r"|\bsupplement(?:ary|al)\s+(?:materials?|data|information|figures?|tables?"
    r"|digital\s+content)\b"
    r"|\b(?:online|web)(?:[\s-]only)?\s+(?:data\s+)?supplement\b"
    r"|\bpeer\s+review\s+file\b|\bstatistical\s+analysis\s+plan\b"
    r"|\bdata\s+sharing\s+statement\b"
)


def _tab_strip_over_article(text: str) -> bool:
    """Tab labels, the title and an "Abstract" heading, over a real article."""
    head = [
        " ".join(line.casefold().split())
        for line in text[:3000].splitlines() if line.strip()
    ][:_TAB_STRIP_HEAD_LINES]
    return bool(
        head and head[0] in _TAB_STRIP_LABELS and "abstract" in head[1:]
        and _ARTICLE_BODY_HEADING_RE.search(text)
        and not _SUPPLEMENT_CAPTION_RE.search(text)
    )


def _journal_line(line: str) -> bool:
    """A journal's name, then volume and pages: not a citation inside a sentence."""
    found = _JOURNAL_LINE_END_RE.search(line)
    if found is None or found.start() > _MAX_JOURNAL_NAME_CHARS:
        return False
    return all(
        word != word.lower() or word in _JOURNAL_LOWERCASE_WORDS
        for word in re.findall(r"[^\W\d_]+", line[:found.start()])
    )


def _own_article_front(text: str) -> bool:
    """A line of the front matter that a journal prints on the article itself."""
    opening = text[:_OWN_ARTICLE_OPENING_CHARS]
    end = _FRONT_MATTER_END_RE.search(opening)
    front = opening[:end.start()] if end else opening
    return bool(_HISTORY_OR_KEYWORDS_LINE_RE.search(front)) or any(
        map(_journal_line, front.splitlines())
    )


def _marked_as_supplement(text: str) -> bool:
    opening = " ".join(text[:_OWN_ARTICLE_OPENING_CHARS].casefold().split())
    return (
        any(phrase.casefold() in opening for phrase in _SUPPLEMENT_PHRASES)
        or _SUPPLEMENT_ONLY_RE.search(text) is not None
    )


def _article_printing_cited_title(text: str, title: str) -> bool:
    """The cited title over an article's own sections, proved to be the article."""
    def words(value: str) -> str:
        return " ".join(re.findall(r"\w+", value.casefold()))

    cited = words(title)
    if (
        len(cited.split()) < 3
        or f" {cited} " not in f" {words(text[:3000])} "
        or not _own_article_front(text)
        or _SUPPLEMENT_CAPTION_RE.search(text)
        or _marked_as_supplement(text)
    ):
        return False
    found, opening = set(), False
    sections = list(_ARTICLE_SECTION_RE.finditer(text))
    if sections and _SUPPLEMENT_SECTION_RE.search(text, sections[0].end()):
        return False
    for section, following in zip(sections, [*sections[1:], None]):
        name = section[1].casefold()
        found.update(part for part in ("methods", "results", "discussion") if part in name)
        if name in ("abstract", "introduction"):
            body = text[section.end():following.start() if following else len(text)]
            opening = opening or len(body[:2000].split()) >= _RUNNING_TEXT_WORDS
    return opening and len(found) == 3


def _ancillary_cover(text: str, leading_lines: list[str], title: str) -> bool:
    """True for a publisher's supplement, protocol or peer-review file cover."""
    # The nature portfolio layout puts the heading on the fourth line.
    head_lines = leading_lines[:4]
    continued = any(_RELATION_CONTINUATION_RE.match(line) for line in leading_lines[:8])
    # "Supporting Information." and "Appendix 1." end their heading in a stop.
    for trimmed in (line.rstrip(" .:") for line in head_lines):
        heading = _ANCILLARY_HEADING_RE.match(trimmed)
        if heading and heading["rel"]:
            return True
        if (
            (heading or _ANCILLARY_APPENDIX_LINE_RE.fullmatch(trimmed))
            and not _tab_strip_over_article(text)
            and not (
                not continued
                and _TAB_LABEL_HEADING_RE.fullmatch(trimmed)
                and _article_printing_cited_title(text, title)
            )
        ):
            return True
    if not any(line in _ANCILLARY_AMBIGUOUS_HEADINGS for line in leading_lines[:3]):
        return False
    if any(line.startswith(_ANCILLARY_RELATION_LINE_PREFIXES) for line in leading_lines):
        return True
    # The relation sentence wraps across PDF lines and may follow a long list
    # of eTables: match it on the collapsed head of the text.
    head = " ".join(text[:3000].casefold().split())
    return bool(_ANCILLARY_RELATION_RE.search(head))


def is_ancillary_document_url(url: str) -> bool:
    """Reject supplements and datasets before they enter the fetch queue."""
    url = url or ""
    if _ANCILLARY_URL_RE.search(urllib.parse.unquote(url)):
        return True
    try:
        parts = urllib.parse.urlsplit(url)
        host = (parts.hostname or "").casefold()
    except ValueError:
        # urllib refuses the URL outright: no path to read, and the request
        # for it fails on its own in the transport.
        return False
    path = urllib.parse.unquote(parts.path)
    # MDPI serves its supplement as ".../article/<doi>/s1".
    if (host == "mdpi.com" or host.endswith(".mdpi.com")) and re.search(
        r"/s\d+/?$", path, re.IGNORECASE
    ):
        return True
    # Decide on the leaf: "/gi-tract/appendix/" is the page "/gi-tract/appendix".
    segments = path.rstrip("/").split("/")
    filename = segments[-1]
    # A file named just "SI.pdf" is a supplement; "si" alone is too short for
    # the word pattern.
    if filename.casefold() == "si.pdf":
        return True
    # A supplement page may carry a web extension (".../supplementary-materials.html").
    stem = _WEB_EXTENSION_RE.sub("", filename)
    if _ANCILLARY_LEAF_RE.fullmatch(stem) or (
        stem != filename and _ANCILLARY_WEB_LEAF_RE.fullmatch(stem)
    ):
        return True
    query = urllib.parse.parse_qsl(parts.query, keep_blank_values=True)
    # Only a key that names the file served is the supplement itself:
    # "?context=supplement" on a journal article page is the issue it belongs to.
    if any(
        key.casefold() in _FILE_QUERY_KEYS and _ANCILLARY_LEAF_RE.fullmatch(value)
        for key, value in query
    ):
        return True
    for value in [filename] + [value for _, value in query]:
        if _DOCUMENT_EXTENSION_RE.search(value) and (
            _ANCILLARY_WORD_RE.search(value)
            or _marker_names_a_supplement(_DOCUMENT_EXTENSION_RE.sub("", value))
        ):
            return True
    return any(_ANCILLARY_DIRECTORY_RE.fullmatch(seg) for seg in segments[:-1])


_REPOSITORY_COVER_MARKERS = (
    "citation for published version",
    "document status and date",
    "please check the document version of this publication",
    "general rights",
)


def is_repository_cover_sheet(text: str) -> bool:
    """True when ``text`` is a repository's cover sheet (a whole text or one page)."""
    normalized = " ".join((text or "").casefold().split())
    tail = " ".join((text or "")[-1800:].casefold().split())
    return (
        all(marker in normalized for marker in _REPOSITORY_COVER_MARKERS)
        and "take down policy" in tail
        and "download date" in tail
    )


def fulltext_material_issue(text: str, ref: dict | None = None) -> str | None:
    """Return a deterministic reason when readable text is not the cited body.

    Text quality alone cannot distinguish an article from a repository cover
    sheet or a review that merely discusses the cited book.  These checks use
    document structure, and deliberately require multiple signals so that an
    article preceded by a repository cover page remains eligible.
    """
    text = text or ""
    tail = " ".join(text[-1800:].casefold().split())
    if is_repository_cover_sheet(text):
        return "repository_cover_sheet_only"

    front_matter = re.split(r"\babstract\b", text[:3000], maxsplit=1, flags=re.IGNORECASE)[0]
    leading_lines = [
        " ".join(line.casefold().split())
        for line in front_matter.splitlines()[:25]
        if line.strip()
    ]
    has_isbn_marker = any(
        re.search(r"\bisbn(?:-?(?:10|13))?\b", line)
        for line in leading_lines
    )
    is_book_review_section = any(
        line in {"book review", "book reviews"}
        or re.search(r"\brezension\s+über:", line)
        for line in leading_lines
    ) or (
        has_isbn_marker
        and any(line.startswith("reviewed by:") for line in leading_lines)
    )
    cited_text = " ".join(
        str((ref or {}).get(key) or "") for key in ("title", "raw_entry")
    ).casefold()
    citation_identifies_review = bool(
        re.search(
            r"\bbook\s+reviews?\b|\breview\s+of\b|\brezension\s+über\b",
            cited_text,
        )
    )
    if is_book_review_section and not citation_identifies_review:
        return "book_review_not_cited_work"

    # Some publisher review pages do not expose a ``Book review`` heading in
    # extracted text.  Treat this as incompatible only when both the review
    # byline and the publisher's republication notice establish the document
    # type.  A bare reviewer byline is common enough in article front matter
    # that it is not a signal on its own.
    has_reviewer_byline = bool(re.search(
        r"(?<![A-Za-z])reviewer\s*:", front_matter, re.IGNORECASE
    ))
    has_review_republication_notice = (
        "this review was originally published" in tail
    )
    if (
        has_reviewer_byline
        and has_review_republication_notice
        and not citation_identifies_review
    ):
        return "book_review_not_cited_work"

    has_supplementary_heading = "supplementary information" in leading_lines
    has_supplementary_information_relation = any(
        line == "supplementary information for"
        or line.startswith("supplementary information for ")
        for line in leading_lines
    )
    has_supplementary_methods_heading = "supplementary methods" in leading_lines
    has_supplementary_material_heading = "supplementary material:" in leading_lines
    citation_identifies_supplement = bool(
        re.search(
            r"\b(?:supplementary|supporting)\s+information\b"
            r"|\bsupplementary\s+methods?\b"
            r"|\bsupplementary\s+material\b",
            cited_text,
        )
    )
    if (
        (
            (has_supplementary_heading and has_supplementary_information_relation)
            or has_supplementary_methods_heading
            or has_supplementary_material_heading
        )
        and not citation_identifies_supplement
    ):
        return "supplementary_information_not_cited_work"
    if (
        _ancillary_cover(text, leading_lines, str((ref or {}).get("title") or ""))
        and not citation_identifies_supplement
        and not _CITATION_NAMES_ANCILLARY_RE.search(cited_text)
    ):
        return "supplementary_information_not_cited_work"

    # This exact end-of-page New York Times access-verification notice can
    # contain enough readable boilerplate to pass text quality.  Keep all
    # clauses together so ordinary prose mentioning access, reader mode, or a
    # subscription remains eligible.
    has_access_verification = (
        "thank you for your patience while we verify access" in tail
    )
    has_reader_mode = (
        "if you are in reader mode please exit and log into your times account"
        in tail
    )
    has_subscription_control = "or subscribe for all of the times" in tail
    if (
        has_access_verification
        and has_reader_mode
        and has_subscription_control
    ):
        return "access_verification_shell_not_cited_work"

    # A rendered viewer's first page is not a complete cited document.  The
    # page counter, normal-view switch, and terminal paragraph/save controls
    # must all be present before rejecting it; each appears alone in genuine
    # document interfaces and source text.
    page_match = re.search(
        r"\bprevious\s+1\s*/\s*(\d+)\s+next\b", text[:3000], re.IGNORECASE
    )
    has_multiple_pages = bool(page_match and int(page_match.group(1)) > 1)
    has_normal_view = bool(re.search(r"\bnormal\s+view\b", text, re.IGNORECASE))
    terminal_controls = text[-1800:]
    has_terminal_controls = (
        bool(re.search(
            r"\bselect\s+target\s+paragraph(?:\d+)?\b",
            terminal_controls,
            re.IGNORECASE,
        ))
        and bool(re.search(r"\bsave\b", terminal_controls, re.IGNORECASE))
    )
    if has_multiple_pages and has_normal_view and has_terminal_controls:
        return "paginated_viewer_first_page_only"
    return None
