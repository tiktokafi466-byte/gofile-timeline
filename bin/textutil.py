"""Text formatting, gofile link extraction, and exclusion rules.

Safety exclusions are hard-coded on purpose. They are not read from config.json
and cannot be turned off by editing that file. exclude_phrases is the only
user-editable phrase list, and it starts empty.

This module never fetches a URL. gofile.io is recognized by host name only.
"""
import re
import unicodedata
from urllib.parse import urlsplit, urlunsplit

URL_RE = re.compile(r"(?:https?://|www\.)[^\s<>\"']+", re.I)
HASHTAG_RE = re.compile(r"[#＃]gofile(?![A-Za-z0-9_])", re.I)
HASHTAG_ANY_RE = re.compile(r"[#＃][^\s#＃]+")
TRAIL_PUNCT = ".,);:!?\"'」』、。>]"

# Always on. Japanese terms are substrings. Short Latin tokens use a left
# boundary so "folklore" / "JCB" do not match, while "lolita" / "children" do.
_MINOR = [
    re.compile("炉"),
    re.compile("ロリ"),
    re.compile("制服"),
    re.compile("学校"),
    re.compile("中学"),
    re.compile("小学"),
    re.compile("未成年"),
    re.compile("未発達"),
    re.compile("幼女"),
    re.compile("幼児"),
    re.compile("児童"),
    re.compile(r"(?<![A-Za-z])JK(?![A-Za-z])", re.I),
    re.compile(r"(?<![A-Za-z])JC(?![A-Za-z])", re.I),
    re.compile(r"(?<![A-Za-z])JS(?![A-Za-z])", re.I),
    re.compile(r"(?<![A-Za-z])loli", re.I),
    re.compile(r"(?<![A-Za-z])underage", re.I),
    re.compile(r"(?<![A-Za-z])child", re.I),
]
_VOYEUR = [
    re.compile("逆さ"),
    re.compile("盗撮"),
    re.compile(r"(?<![A-Za-z])upskirt", re.I),
    re.compile(r"hidden[\s_\-]*cam", re.I),
]
_NONCONSENT = [
    re.compile("レイプ"),
    re.compile("強姦"),
    re.compile("強制わいせつ"),
    re.compile(r"(?<![A-Za-z])rape", re.I),
]


def clean_url(url):
    return (url or "").strip().rstrip(TRAIL_PUNCT)


def is_gofile(url):
    url = clean_url(url)
    if url.lower().startswith("www."):
        url = "https://" + url
    m = re.match(r"https?://([^/]+)", url, re.I)
    if not m:
        return False
    return m.group(1).lower() in ("gofile.io", "www.gofile.io")


def normalize_gofile(url):
    url = clean_url(url)
    if url.lower().startswith("www."):
        url = "https://" + url
    if url.lower().startswith("gofile.io/"):
        url = "https://" + url
    if not is_gofile(url):
        return None
    return url


def gofile_key(url):
    """Comparison key: host/path, lowercased, trailing slash stripped.

    www.gofile.io and gofile.io collapse to the same host so a friend-feed
    URL still matches a timeline URL that only differs by www.
    """
    n = normalize_gofile(url)
    if not n:
        return None
    parts = urlsplit(n)
    host = (parts.hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]
    path = (parts.path or "").rstrip("/").lower()
    query = ("?" + parts.query.lower()) if parts.query else ""
    return host + path + query


_GOFILE_URL = re.compile(r"(?<![\w.-])(?:https?://|www\.)?gofile\.io/[^\s<>\"']+", re.I)


def collect_gofile_links(post):
    """Real gofile.io URLs from the post, its note, a quoted post, and expanded URLs."""
    links = []
    seen = set()

    def add(url):
        raw = clean_url(url or "")
        if raw.lower().startswith("gofile.io/"):
            raw = "https://" + raw
        n = normalize_gofile(raw)
        if n and n not in seen:
            seen.add(n)
            links.append(n)

    def walk(obj):
        if not isinstance(obj, dict):
            return
        texts = []
        if isinstance(obj.get("text"), str):
            texts.append(obj["text"])
        note = obj.get("note_post") or obj.get("note_tweet") or {}
        if isinstance(note, dict) and isinstance(note.get("text"), str):
            texts.append(note["text"])
        for text in texts:
            for m in _GOFILE_URL.finditer(text):
                add(m.group(0))
        for ents in (obj.get("entities"), note.get("entities") if isinstance(note, dict) else None):
            if not isinstance(ents, dict):
                continue
            for u in ents.get("urls") or []:
                if not isinstance(u, dict):
                    continue
                add(u.get("expanded_url") or u.get("unwound_url") or "")

    walk(post)
    for key in ("quoted_status", "quoted_post", "quoted_tweet"):
        walk(post.get(key) if isinstance(post, dict) else None)
    if isinstance(post, dict):
        for quoted in post.get("_quoted") or []:
            walk(quoted)
    return links


def collect_gofile_titles(post):
    """X link-card (OGP) titles of gofile.io URLs, as {normalized url: title}.

    The title comes only from entities.urls[].title in X data already returned.
    Nothing is fetched. Only exact gofile.io hosts count.
    """
    titles = {}

    def walk(obj):
        if not isinstance(obj, dict):
            return
        note = obj.get("note_post") or obj.get("note_tweet") or {}
        for ents in (obj.get("entities"), note.get("entities") if isinstance(note, dict) else None):
            if not isinstance(ents, dict):
                continue
            for u in ents.get("urls") or []:
                if not isinstance(u, dict):
                    continue
                title = u.get("title")
                if not isinstance(title, str) or not title.strip():
                    continue
                for key in ("expanded_url", "unwound_url"):
                    raw = u.get(key) or ""
                    if not isinstance(raw, str):
                        continue
                    if raw.lower().startswith("www."):
                        raw = "https://" + raw
                    n = normalize_gofile(raw)
                    if n and n not in titles:
                        titles[n] = " ".join(title.split())

    walk(post)
    for key in ("quoted_status", "quoted_post", "quoted_tweet"):
        walk(post.get(key) if isinstance(post, dict) else None)
    if isinstance(post, dict):
        for quoted in post.get("_quoted") or []:
            walk(quoted)
    return titles


def merge_titles(old, new):
    out = dict(old) if isinstance(old, dict) else {}
    for k, v in (new or {}).items():
        if v and not out.get(k):
            out[k] = v
    return out


def titles_for_links(links, titles):
    titles = titles if isinstance(titles, dict) else {}
    return {l: titles[l] for l in (links or []) if isinstance(titles.get(l), str) and titles[l]}


def _add_urls(parts, ents):
    if not isinstance(ents, dict):
        return
    for u in ents.get("urls") or []:
        if not isinstance(u, dict):
            continue
        for key in ("expanded_url", "unwound_url", "display_url", "url"):
            val = u.get(key)
            if isinstance(val, str) and val:
                parts.append(val)


def _add_obj_text(parts, obj):
    if not isinstance(obj, dict):
        return
    if isinstance(obj.get("text"), str):
        parts.append(obj["text"])
    note = obj.get("note_post") or obj.get("note_tweet") or {}
    if isinstance(note, dict):
        if isinstance(note.get("text"), str):
            parts.append(note["text"])
        _add_urls(parts, note.get("entities"))
    _add_urls(parts, obj.get("entities"))


def context_text(post):
    parts = []
    _add_obj_text(parts, post)
    for key in ("quoted_status", "quoted_post", "quoted_tweet"):
        _add_obj_text(parts, post.get(key))
    for quoted in post.get("_quoted") or []:
        _add_obj_text(parts, quoted)
    return "\n".join(parts)


def post_body(post):
    note = post.get("note_post") or post.get("note_tweet") or {}
    if isinstance(note, dict) and note.get("text"):
        ents = note.get("entities") or {}
        urls = list(ents.get("urls") or [])
        if not urls:
            urls = list(((post.get("entities") or {}).get("urls")) or [])
        return note["text"], urls
    ents = post.get("entities") or {}
    return post.get("text") or "", list(ents.get("urls") or [])


def expand_text(text, url_entities):
    """Replace t.co with expanded_url. Return (text_raw, gofile_links).

    Does not HTTP-fetch anything.
    """
    text = text or ""
    links = []
    seen = set()

    def add(url):
        n = normalize_gofile(url)
        if n and n not in seen:
            seen.add(n)
            links.append(n)

    for u in url_entities or []:
        if not isinstance(u, dict):
            continue
        short = u.get("url") or ""
        exp = u.get("expanded_url") or u.get("unwound_url") or ""
        if short and exp and short in text:
            text = text.replace(short, exp)
        if exp:
            add(exp)
    for m in URL_RE.finditer(text):
        add(m.group(0))
    return text, links


def normalize_text(text):
    """Comparison key for text dedupe.

    Links are removed, every hashtag (including #gofile) is ignored, and
    whitespace collapses to a single space. Case is folded for Latin text.
    """
    text = (text or "").replace("\r\n", "\n").replace("\r", "\n")
    text = URL_RE.sub(" ", text)
    text = HASHTAG_ANY_RE.sub(" ", text)
    text = re.sub(r"\s+", " ", text).strip().casefold()
    return text


def format_text(text):
    """Build the feed `text` field.

    Remove every URL, remove an existing #gofile hashtag (any case), trim
    trailing whitespace on each line, drop leading/trailing blank lines, collapse
    3+ newlines to 2, then append a blank line and #gofile.
    """
    text = (text or "").replace("\r\n", "\n").replace("\r", "\n")
    text = URL_RE.sub("", text)
    text = HASHTAG_RE.sub("", text)
    lines = [ln.rstrip() for ln in text.split("\n")]
    text = "\n".join(lines)
    text = re.sub(r"\n{3,}", "\n\n", text)
    text = text.strip("\n")
    if text.strip() == "":
        return "#gofile"
    return text + "\n\n#gofile"


def _for_match(text):
    return unicodedata.normalize("NFKC", URL_RE.sub(" ", text or ""))


def exclusion_reason(text, phrases=None, extra=""):
    """Return 'minor', 'voyeur', 'nonconsent', 'phrase', or None."""
    blob = _for_match(text) + "\n" + _for_match(extra)
    for p in _MINOR:
        if p.search(blob):
            return "minor"
    for p in _VOYEUR:
        if p.search(blob):
            return "voyeur"
    for p in _NONCONSENT:
        if p.search(blob):
            return "nonconsent"
    folded = blob.casefold()
    for phrase in phrases or []:
        if not phrase or not str(phrase).strip():
            continue
        needle = unicodedata.normalize("NFKC", str(phrase)).casefold()
        if needle and needle in folded:
            return "phrase"
    return None


_JP_RE = re.compile(
    r"[\u3040-\u309F\u30A0-\u30FF\uFF66-\uFF9D\u4E00-\u9FFF\u3400-\u4DBF\u3005]"
)
_MENTION_RE = re.compile(r"@[A-Za-z0-9_]+")


def has_japanese(text):
    text = URL_RE.sub(" ", text or "")
    text = HASHTAG_ANY_RE.sub(" ", text)
    text = _MENTION_RE.sub(" ", text)
    return _JP_RE.search(text) is not None


def is_foreign(post, text, cfg=None):
    if cfg is not None and not cfg.get("require_japanese", True):
        return False
    return not has_japanese(text)


def is_retweet(post):
    refs = post.get("referenced_posts") or post.get("referenced_tweets") or []
    if any(isinstance(r, dict) and r.get("type") in ("retweeted", "reposted") for r in refs):
        return True
    return (post.get("text") or "").startswith("RT @")


def canonical_gofile_url(url):
    """Keep a stable https URL for the feed while matching on gofile_key."""
    n = normalize_gofile(url)
    if not n:
        return None
    parts = urlsplit(n)
    host = (parts.hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]
    path = parts.path or ""
    return urlunsplit(("https", host, path, parts.query, ""))
