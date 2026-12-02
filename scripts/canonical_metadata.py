"""Normalise generated search metadata without changing content or hosting."""
from html import escape, unescape
from html.parser import HTMLParser
import json
from pathlib import Path
import re
from urllib.parse import urlsplit, urlunsplit
from xml.etree import ElementTree

CANONICAL_HOST = 'www.quadrantresourcing.com'
LEGACY_HOST = CANONICAL_HOST.removeprefix('www.')
URL_FIELDS = {'@id', 'url', 'mainentityofpage', 'sameas', 'image', 'logo',
              'contenturl', 'embedurl', 'thumbnailurl', 'isbasedon'}
ATTR = re.compile(r'(\s+)([\w:-]+)(\s*=\s*)(?:"([^"]*)"|\'([^\']*)\'|([^\s>]+))')


def canonical_url(value):
    """Change only the exact legacy HTTPS origin, retaining path/query/fragment."""
    parts = urlsplit(value)
    if parts.scheme == 'https' and parts.netloc.lower() == LEGACY_HOST:
        return urlunsplit((parts.scheme, CANONICAL_HOST, parts.path, parts.query, parts.fragment))
    return value


def attributes(tag):
    return {match[2].lower(): unescape(next(value for value in match.groups()[3:]
                                           if value is not None))
            for match in ATTR.finditer(tag)}


def metadata_tag(tag):
    attrs = attributes(tag)
    field = None
    if tag.lower().startswith('<link') and 'canonical' in attrs.get('rel', '').lower().split():
        field = 'href'
    elif tag.lower().startswith('<meta') and attrs.get('property', attrs.get('name', '')).lower() == 'og:url':
        field = 'content'
    if field is None:
        return tag

    def replace_value(attribute):
        if attribute[2].lower() != field:
            return attribute[0]
        value = next(value for value in attribute.groups()[3:] if value is not None)
        updated = canonical_url(unescape(value))
        if updated == unescape(value):
            return attribute[0]
        quote = '"' if attribute[4] is not None else "'" if attribute[5] is not None else ''
        return attribute[1] + attribute[2] + attribute[3] + quote + escape(updated, quote=True) + quote

    return ATTR.sub(replace_value, tag)


def json_urls(value, url_field=False):
    if isinstance(value, dict):
        return {key: json_urls(item, key.lower() in URL_FIELDS)
                for key, item in value.items()}
    if isinstance(value, list):
        return [json_urls(item, url_field) for item in value]
    if isinstance(value, str) and url_field:
        return canonical_url(value)
    return value


def script_json(value):
    """Keep JSON text inside its script element while preserving parsed values."""
    return (json.dumps(value, ensure_ascii=False).replace('<', r'\u003c')
            .replace('>', r'\u003e').replace('&', r'\u0026'))


def normalise_html(text):
    """Edit real metadata nodes; leave comments, visible copy, and scripts alone."""
    class MetadataParser(HTMLParser):
        def __init__(self):
            super().__init__(convert_charrefs=False)
            self.starts = [0] + [match.end() for match in re.finditer('\n', text)]
            self.edits = []
            self.json_start = None

        def source_offset(self):
            line, column = self.getpos()
            return self.starts[line - 1] + column

        def handle_starttag(self, tag, attrs):
            raw = self.get_starttag_text()
            start = self.source_offset()
            if tag in {'link', 'meta'}:
                updated = metadata_tag(raw)
                if updated != raw:
                    self.edits.append((start, start + len(raw), updated))
            if tag == 'script' and dict(attrs).get('type', '').lower() == 'application/ld+json':
                self.json_start = start + len(raw)

        def handle_startendtag(self, tag, attrs):
            self.handle_starttag(tag, attrs)

        def handle_endtag(self, tag):
            if tag == 'script' and self.json_start is not None:
                end = self.source_offset()
                original = text[self.json_start:end]
                data = json.loads(original)
                updated = json_urls(data)
                if updated != data:
                    self.edits.append((self.json_start, end, script_json(updated)))
                self.json_start = None

    parser = MetadataParser()
    parser.feed(text)
    parser.close()
    for start, end, updated in reversed(parser.edits):
        text = text[:start] + updated + text[end:]
    return text


def normalise_tree(root):
    root = Path(root)
    for page in root.rglob('*.html'):
        original = page.read_text(encoding='utf-8')
        updated = normalise_html(original)
        if updated != original:
            page.write_text(updated, encoding='utf-8')
    robots = root / 'robots.txt'
    if robots.exists():
        original = robots.read_text(encoding='utf-8')
        updated = re.sub(r'(?im)^(\s*Sitemap\s*:\s*)(\S+)([^\S\r\n]*)$',
                         lambda match: match[1] + canonical_url(match[2]) + match[3], original)
        if updated != original:
            robots.write_text(updated, encoding='utf-8')
    sitemap = root / 'sitemap.xml'
    if sitemap.exists():
        original = sitemap.read_text(encoding='utf-8')
        ElementTree.fromstring(original)
        updated = re.sub(r'(<loc(?:\s[^>]*)?>)([^<]*)(</loc\s*>)',
                         lambda match: match[1] + escape(canonical_url(unescape(match[2])), quote=False) + match[3],
                         original)
        if updated != original:
            sitemap.write_text(updated, encoding='utf-8')
