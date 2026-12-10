"""Read illustration and glyph records by exact key from the four local MDD files."""
from functools import lru_cache
from pathlib import Path
import re
import unicodedata
from xml.etree import ElementTree as ET

from mdict_utils.reader import MDD, get_record

from dictionary_store import JAPANESE_IDS, ROOT, dictionary_files


_FORMATS = {'.png': ('image/png', b'\x89PNG\r\n\x1a\n'), '.gif': ('image/gif', b'GIF8'),
            '.jpg': ('image/jpeg', b'\xff\xd8\xff'), '.jpeg': ('image/jpeg', b'\xff\xd8\xff'),
            '.bmp': ('image/bmp', b'BM'), '.svg': ('image/svg+xml', b'')}
_SVG = '{http://www.w3.org/2000/svg}'
_TAGS = set('svg g path rect line polyline polygon circle ellipse defs symbol use clipPath mask '
            'linearGradient radialGradient stop text tspan title desc style'.split())
_ATTRS = set('id class style version viewBox width height preserveAspectRatio transform d points '
             'x y x1 x2 y1 y2 cx cy r rx ry dx dy fill fill-rule fill-opacity stroke stroke-width '
             'stroke-linecap stroke-linejoin stroke-dasharray stroke-opacity opacity clip-path '
             'clip-rule mask font-family font-size text-anchor offset stop-color stop-opacity '
             'gradientUnits gradientTransform href'.split())
_UNSAFE_STYLE = re.compile(r'@import|expression\s*\(|url\s*\(\s*(?!#[\w.-]+\s*\))|[\\<>]', re.I)


def safe_svg(raw):
    if b'<!ENTITY' in raw.upper():
        raise ValueError('Could not read the dictionary image.')
    root = ET.fromstring(raw)
    if root.tag != _SVG + 'svg':
        raise ValueError('Invalid SVG image.')
    def clean(node):
        if node.tag == _SVG + 'style' and _UNSAFE_STYLE.search(node.text or ''):
            node.text = ''
        for attr, value in list(node.attrib.items()):
            name = attr.rsplit('}', 1)[-1]
            if name not in _ATTRS or _UNSAFE_STYLE.search(value) or (name == 'href' and not re.fullmatch(r'#[\w.-]+', value)):
                del node.attrib[attr]
        for child in list(node):
            if child.tag.startswith(_SVG) and child.tag[len(_SVG):] in _TAGS:
                clean(child)
            else:
                node.remove(child)
    clean(root)
    return ET.tostring(root, encoding='utf-8')


def resource_key(value):
    return unicodedata.normalize('NFC', value.replace('\\', '/').lstrip('/')).casefold()


@lru_cache(maxsize=len(JAPANESE_IDS))
def _index(path, stamp, size):
    dictionary = MDD(str(path))
    positions = {}
    keys = dictionary._key_list
    for i, (offset, key) in enumerate(keys):
        name = resource_key(key.decode('utf-8'))
        if Path(name).suffix in _FORMATS:
            length = keys[i+1][0] - offset if i+1 < len(keys) else -1
            positions[name] = (key, offset, length)
    return dictionary, positions


def read_image(dictionary, path, base=ROOT):
    if dictionary not in JAPANESE_IDS or not isinstance(path, str) or len(path) > 512:
        raise KeyError('Dictionary image not found.')
    key = resource_key(path)
    suffix = Path(key).suffix
    if suffix not in _FORMATS or any(s in ('', '.', '..') for s in key.split('/')) or ':' in key:
        raise KeyError('Dictionary image not found.')
    archive = dictionary_files(base)[dictionary]['mdd']
    if not archive.is_file():
        raise KeyError('The dictionary image archive is missing. Check its MDD path.')
    try:
        stat = archive.stat()
        db, positions = _index(archive, stat.st_mtime_ns, stat.st_size)
    except Exception as exc:
        raise ValueError('Could not open the image archive. Check the MDD path, permissions and format.') from exc
    if key not in positions:
        raise KeyError('This image is missing from the dictionary archive.')
    identifier, offset, length = positions[key]
    if length > 12_000_000:
        raise ValueError('The image is too large.')
    try:
        raw = get_record(db, identifier, offset, length)
    except Exception as exc:
        raise ValueError('Could not read the image. Check the MDD file and its edition.') from exc
    mime, magic = _FORMATS[suffix]
    if not raw or not raw.startswith(magic) or len(raw) > 12_000_000:
        raise ValueError('Could not read the dictionary image.')
    return (safe_svg(raw) if suffix == '.svg' else raw), mime
