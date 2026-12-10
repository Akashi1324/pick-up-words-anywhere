"""Read the four personal Japanese dictionaries locally, following their own headword indexes."""
from contextlib import ExitStack
from pathlib import Path
import re
from threading import RLock
from urllib.parse import unquote

from bs4 import BeautifulSoup, Comment, NavigableString

from _japanese_mdx import LocalIndex, fingerprint, key
from dictionary_store import DictionaryError, JAPANESE_IDS, dictionary_failure, dictionary_files

ROOT = Path(__file__).resolve().parent
NAMES = {
    "kojien": "広辞苑 第七版",
    "shinmeikai": "新明解国語辞典 第八版",
    "shogakukan": "小学館 日中辞典 第3版",
    "yuhikaku": "有斐閣現代心理学辞典",
}
PATHS = {book: ROOT / "dictionaries" / f"{book}.mdx" for book in JAPANESE_IDS}
_KANA = re.compile(r"[ぁ-ゖァ-ヺー・]+")
_HIRA = str.maketrans({chr(n): chr(n - 0x60) for n in range(0x30A1, 0x30F7)})
_KATA = str.maketrans({chr(n): chr(n + 0x60) for n in range(0x3041, 0x3097)})
_CJK = r"\u3400-\u9fff々"
# Match alternate insertion/omission of okurigana only with corroborating dictionary reading.
_KANJI = re.compile("[" + _CJK + "]")
_BLOCKS = {"div", "p", "head2", "meaning", "imageblock", "image-caption", "image-source", "data", "tr", "li", "section"}
_BY_NAME = {"大語義", "語義", "副義", "用例", "運用解説", "表記解説", "文法解説", "かぞえ方解説", "派生", "参照G"}
_ICONS = {
    "square_a.svg": "〔", "square_b.svg": "〕", "angle_a.svg": "〈", "angle_b.svg": "〉",
    "kigo.svg": "季", "yajirusi1.svg": "→", "yajirusi2.svg": "⇒",
    "ALPH.svg": "Ⓐ", "bungo.png": "〔文〕", "kan1.svg": "【一】", "kan2.svg": "【二】",
    "kan3.svg": "【三】", "kan4.svg": "【四】",
}


def _reading(text):
    return re.sub(r"[\s‐・]", "", key(text)).translate(_HIRA)


def _image(node, book, images):
    path = node.get("src", "") or node.get("data", "")
    name = path.rsplit("/", 1)[-1]
    classes = node.get("class", [])
    alt = node.get("alt", "").strip()
    if "audio" in classes or "page_movement_img" in classes:
        return ""
    if book == "kojien" and "icon" in classes and name in _ICONS:
        return _ICONS[name]
    if alt and alt not in {"〓", "図", "表", "数式", "外字", "画像"}:
        return alt
    if not path:
        return alt
    caption = node.find_parent("imageblock")
    caption = caption.find("image-caption") if caption else None
    label = (caption.get_text(strip=True) if caption else "") or alt
    if not label:
        label = "Table" if "表" in classes else "Glyph" if "gaiji" in classes or "gaiji/" in path else "Illustration"
    images.append({"dictionary": book, "path": path, "label": label})
    return f"[Image {len(images)}]"


def _text(node, book, images):
    """Preserve printed paragraph boundaries and inline text without running source HTML."""
    def walk(item):
        if item is None or isinstance(item, Comment):
            return ""
        if isinstance(item, NavigableString):
            return re.sub(r"[\n\r\t]+", " ", str(item))
        tag = item.name
        if tag in {"script", "style", "link", "head"}:
            return ""
        if tag in {"br", "rn"}:
            return "\n"
        if tag in {"img", "object"}:
            return _image(item, book, images)
        inner = "".join(walk(child) for child in item.children)
        if tag in {"rt", "sub"} and ("rubi" in item.get("class", []) or tag == "rt"):
            return "（" + inner + "）"
        if tag in _BLOCKS or item.get("data-name") in _BY_NAME:
            return "\n" + inner + "\n"
        if tag in {"td", "th"}:
            return inner + " "
        return inner
    return "\n".join(" ".join(line.split()) for line in walk(node).splitlines() if line.strip())


def _piece(book, headword, reading, text, images):
    row = {"source": NAMES[book], "headword": headword, "reading": reading, "text": text}
    if images:
        row["images"] = images
    return row


def _reference(node):
    links = node.select('a[href^="entry://"]')
    if len(links) != 1:
        return ""
    # Resolve only an entire single-arrow reference. Ordinary in-text references stay in place.
    target = links[0]
    visible = _text(node, "kojien", [])
    if re.sub(r"\s+", "", visible) == "→" + re.sub(r"\s+", "", target.get_text()):
        return unquote(target["href"][8:])
    return ""


def _kojien(raw):
    soup = BeautifulSoup(raw, "html.parser")
    body, title = soup.select_one(".honbun"), soup.select_one(".title")
    if body is None or title is None:
        return []
    for nav in body.select(".oyko_link"):
        nav.decompose()
    for annotation in title.select("sub"):
        annotation.decompose()
    printed = _text(title, "kojien", [])
    kana, bracket, rest = printed.partition("【")
    reading = re.sub(r"[\s‐・]", "", kana.split("（")[0])
    written = rest.partition("】")[0] if bracket else ""
    headword = written if written and not re.search("[a-zA-Z]", written) else printed
    images = []
    header = soup.select_one(".midashi")
    # Historical spellings, source language and other qualifiers can occur only in the header.
    prefix = _text(header, "kojien", images) if header is not None else ""
    include_header = bool(images) or prefix != printed or (written and headword != written)
    text = _text(body, "kojien", images)
    if not text:
        return []
    if include_header:
        text = prefix + "\n" + text
    row = _piece("kojien", headword, reading if _KANA.fullmatch(reading) else "", text, images)
    row["_redirect"] = _reference(body)
    return [row]


def _shinmeikai(raw):
    soup = BeautifulSoup(raw, "html.parser")
    article = soup.select_one('[data-name="項目"]')
    if article is None:
        return []
    header = article.find(attrs={"data-name": re.compile("^(子|句)?見出部$")})
    if header is None:
        return []
    forms = header.select_one('[data-name="標準表記"]')
    kana = header.select_one('[data-name="見出仮名"]')
    reading = re.sub(r"\s+", "", kana.get_text() if kana else "")
    word = forms.get_text() if forms else reading or header.get_text(strip=True)
    images = []
    # The entire entry contains grammar notes and derivations beyond its gloss nodes.
    text = _text(article, "shinmeikai", images)
    return [_piece("shinmeikai", word, reading, text, images)] if text else []


def _example(node, headword, reading):
    images = []
    ja_node, zh_node = node.find("jae"), node.find("ja_cn")
    if zh_node:
        if ja_node:
            ja = _text(ja_node, "shogakukan", images)
        else:
            # Some source records have a closing </jae> but omit the opening tag.
            ja = "".join(_text(part, "shogakukan", images) for part in reversed(list(zh_node.previous_siblings)))
        zh = _text(zh_node, "shogakukan", images)
    else:
        content = _text(node, "shogakukan", images)
        ja, sep, zh = content.rpartition("｜")
        if not sep:
            ja, zh = content, ""
    if not ja or ja.startswith(("→", "⇒")):
        return None
    row = {"source": NAMES["shogakukan"], "headword": headword, "reading": reading, "ja": ja, "zh": zh}
    if images:
        row["images"] = images
    return row


def _shogakukan(raw):
    soup = BeautifulSoup(raw, "html.parser")
    articles = []
    # One MDX record can contain multiple main entries separated by repeated <h3>s,
    # or several independently indexed compound/idiom subentries.
    for block in soup.find_all(["section", "div"], recursive=False):
        if block.name == "section":
            title = block.find_previous_sibling("h3")
            if title is None:
                continue
            ruby = title.select_one(".pinyin_h")
            reading = ruby.get_text(strip=True) if ruby else ""
            if ruby:
                ruby.extract()
            headword = title.get_text(strip=True)
            for child in block.select('[data-orgtag="subhead"]'):
                child.decompose()
        elif block.get("data-orgtag") == "subhead":
            title = block.select_one('[data-orgtag="subheadword"]')
            if title is None:
                continue
            headword, reading = title.get_text(strip=True), ""
            title.extract()
        else:
            continue
        examples = []
        for node in block.select('[data-orgtag="example"]'):
            example = _example(node, headword, reading)
            if example:
                examples.append(example)
                node.extract()
        images = []
        text = _text(block, "shogakukan", images)
        row = _piece("shogakukan", headword, reading, text, images)
        row["_examples"] = examples
        articles.append(row)
    return articles


def _yuhikaku(raw):
    soup = BeautifulSoup(raw, "html.parser")
    body = soup.find("dic-item")
    if not body:
        return []
    title = body.select_one('headword.見出')
    header = body.find("head2")
    if title is None or header is None:
        return []
    english = header.select_one("headword.英語")
    images = []
    word = title.get_text(strip=True)
    title.extract()
    english_text = ""
    if english:
        for lang in english.select("lang"):
            lang.extract()
        english_text = _text(english, "yuhikaku", images)
        english.extract()
    text = _text(body, "yuhikaku", images)
    row = _piece("yuhikaku", word, "", text, images)
    row["english"] = english_text
    meanings = body.find_all("meaning", recursive=False)
    if len(meanings) == 1 and meanings[0].find("img", src="gaiji/arrow-thick.svg"):
        row["_redirect"] = _reference(meanings[0])
    return [row] if text else []


_PARSERS = {"kojien": _kojien, "shinmeikai": _shinmeikai, "shogakukan": _shogakukan, "yuhikaku": _yuhikaku}


def _word_forms(headword):
    return [key(form) for form in re.split("[・･]", headword)]


def _spelling(word):
    # Paired dictionary readings below guard against unrelated homophones.
    if not _KANJI.search(word):
        return ""
    return re.sub(r"\([ぁ-ゖ]+\)|[ぁ-ゖ]", "", key(word))


def _fetch(book, query, records, follow=True):
    raw_records = records(query)
    if not raw_records and _KANA.fullmatch(key(query)):
        other = key(query).translate(_HIRA)
        if other == key(query):
            other = key(query).translate(_KATA)
        raw_records = records(other)
    rows = []
    visited = set()
    def add(target, raw):
        if (target, raw) in visited:
            return
        visited.add((target, raw))
        for row in _PARSERS[book](raw):
            dest = row.pop("_redirect", "")
            rows.append(row)
            if follow and dest:
                for record in records(dest):
                    add(*record)
    for item in raw_records:
        add(*item)
    if book == "shogakukan" and _KANA.fullmatch(key(query)):
        # A reading alias may land on an MDX record containing several different readings.
        return [r for r in rows if not r["reading"] or _reading(r["reading"]) == _reading(query)
                or key(query) in _word_forms(r["headword"])]
    return rows


def _alternates(book, term, anchors, records):
    # Only bridge orthographies when two sources agree about the reading and kanji.
    shape = _spelling(term)
    if not shape:
        return []
    found = []
    readings = dict.fromkeys(r["reading"] for r in anchors if r["reading"])
    for reading in readings:
        for row in _fetch(book, reading, records, follow=False):
            if _reading(row["reading"]) != _reading(reading):
                continue
            if any(_spelling(form) == shape for form in _word_forms(row["headword"])) and row not in found:
                found.append(row)
    return found


class JapaneseDictionaryService:
    def __init__(self, base=None, paths=None):
        self.base = Path(base or ROOT).resolve()
        if paths is None:
            files = dictionary_files(self.base)
            paths = {book: files[book]["mdx"] for book in JAPANESE_IDS}
        self.paths = {k: Path(v).expanduser() for k, v in paths.items()}
        self.cache = self.base / "data" / "japanese-index"
        self._indexes = {}
        self._errors = {}
        self._uninstalled = set()
        self._lock = RLock()

    def status(self):
        with self._lock:
            return [{"id": k, "name": NAMES[k], "available": self.paths[k].is_file() and k not in self._errors}
                    for k in self.paths]

    def prepare(self):
        with self._lock:
            self._errors.clear()
            self._uninstalled.clear()
            for book, path in self.paths.items():
                index = self.cache / (book + ".sqlite")
                try:
                    version = fingerprint(path)
                    previous = self._indexes.get(book)
                    if previous is None or previous.version != version:
                        self._indexes[book] = LocalIndex(path, index, version)
                except Exception as exc:
                    self._indexes.pop(book, None)
                    self._errors[book] = dictionary_failure(NAMES[book], exc)
                    default_path = self.base / "dictionaries" / f"{book}.mdx"
                    if isinstance(exc, FileNotFoundError) and path == default_path and not index.exists():
                        self._uninstalled.add(book)
            if not self._indexes:
                failures = self._warnings()
                if failures:
                    raise DictionaryError(" ".join(failures))
                raise DictionaryError("No Japanese dictionaries found. Add a supported MDX file under "
                                      "dictionaries/ or set its path in dictionaries.json, then restart.")

    def _warnings(self):
        return [message for book, message in self._errors.items() if book not in self._uninstalled]

    def _records(self, book, stack):
        index = self._indexes.get(book)
        if index:
            try:
                reader = stack.enter_context(index.open())
            except Exception as exc:
                self._errors[book] = dictionary_failure(NAMES[book], exc)
                self._indexes.pop(book)
            else:
                def read(query):
                    if book in self._errors:
                        return []
                    try:
                        return reader(query)
                    except Exception as exc:
                        self._errors[book] = dictionary_failure(NAMES[book], exc)
                        self._indexes.pop(book, None)
                        return []
                return read
        return lambda query: []

    def lookup(self, term):
        if not isinstance(term, str) or not term.strip():
            return None
        term = term.strip()
        with self._lock, ExitStack() as stack:
            self.prepare()
            sources = {book: self._records(book, stack) for book in NAMES}
            shogakukan = _fetch("shogakukan", term, sources["shogakukan"])
            definitions = _fetch("kojien", term, sources["kojien"])
            if not definitions:
                definitions = _alternates("kojien", term, shogakukan, sources["kojien"])
            if not definitions:
                shinmeikai = _fetch("shinmeikai", term, sources["shinmeikai"])
                if shinmeikai:
                    definitions = _alternates("kojien", term, shinmeikai, sources["kojien"]) or shinmeikai
                else:
                    definitions = _alternates("shinmeikai", term, shogakukan, sources["shinmeikai"])
            if not shogakukan and definitions:
                shogakukan = _alternates("shogakukan", term, definitions, sources["shogakukan"])
            examples = []
            for entry in shogakukan:
                examples.extend(entry.pop("_examples", []))
            if not definitions:
                definitions = [entry for entry in shogakukan if entry["text"]]
            specialist = _fetch("yuhikaku", term, sources["yuhikaku"])
            warnings = self._warnings()
            if not (definitions or examples or specialist):
                if warnings:
                    raise DictionaryError(" ".join(warnings))
                return None
            result = {"word": term, "language": "ja", "japanese": {
                "primary_source": definitions[0]["source"] if definitions else "",
                "definitions": definitions, "examples": examples, "specialist": specialist,
            }}
            if warnings:
                result["warnings"] = warnings
            if self._errors:
                result["unavailable_sources"] = [NAMES[book] for book in self._errors]
            return result
