"""Extract structured, plain-text entries from the user's four local dictionaries.

No dictionary JavaScript is executed. Missing translations and US pronunciation
remain missing. The first two dictionary senses, not two selected by an AI, are
expanded with the first unmarked example (if present) and one example per
explicitly marked collocation, retaining their dictionary order.
Specialist dictionaries retain their original English/Japanese text.
"""
from __future__ import annotations

import re
from bs4 import BeautifulSoup, Tag
from notebook import english_lookup_text
from word_forms import resolve_word_form

NAMES = {
    'oxford': 'Oxford Advanced Learner’s Dictionary (10th ed.)', 'cobuild': 'COBUILD 2024',
    'yuhikaku': '有斐閣現代心理学辞典', 'odp': 'Oxford Dictionary of Psychology',
}
NOISE = 'script, style, link, audio, video, iframe, object, embed, svg, noscript, .sound, .hwd_sound, .exa_sound'


def plain(node, remove=''):
    if node is None:
        return ''
    fragment = BeautifulSoup(str(node), 'html.parser')
    for unwanted in fragment.select(NOISE + (', ' + remove if remove else '')):
        unwanted.decompose()
    return re.sub(r'\s+', ' ', fragment.get_text('', strip=False)).strip()


def translation_source(node):
    if node is None or not plain(node):
        return 'missing'
    return 'dictionary_ai' if node.select_one('ai') is not None else 'dictionary'


def unique(values):
    return list(dict.fromkeys(v for v in values if v))


def compact_examples(examples, *, keep_general=True):
    """Retain source order without guessing collocations from sentence wording."""
    result, seen, general_kept = [], set(), False
    for example in examples:
        label = re.sub(r'\s+', ' ', example.get('collocation', '')).strip().casefold()
        if (keep_general and not label and not general_kept) or (label and label not in seen):
            result.append(example)
            if label:
                seen.add(label)
            else:
                general_kept = True
    return result


def _same_sense(node, sense):
    return node.find_parent(class_='sense') is sense


def _own(sense, selector):
    return [n for n in sense.select(selector) if _same_sense(n, sense)]


def _first_own(sense, selector):
    return next(iter(_own(sense, selector)), None)


def _inside_separate_usage(node, boundary):
    """Do not fold nested idiom/phrasal-verb material into its outer sense."""
    excluded = {'idioms', 'idiom-g', 'phrasal_verbs', 'phrasal_verb', 'idmg', 'pv-g'}
    for parent in node.parents:
        if parent is boundary:
            break
        if isinstance(parent, Tag) and excluded.intersection(parent.get('class', [])):
            return True
    return False


def _oxford_patterns(sense):
    # Only explicit dictionary usage/collocation markers, never sentence text
    # or an inferred expansion of the separate collocations-table snippets.
    return unique(plain(node, 'chn, cft, xt, unxt')
                  for node in _own(sense, '.cf, .cl')
                  if not _inside_separate_usage(node, sense))


def _cobuild_grammar_nodes(hom):
    if hom is None:
        return []
    return [node for node in hom.select('.gramGrp .type-syntax')
            if node.find_parent(class_='hom') is hom
            and node.find_parent(class_='sense') is None]


def _cobuild_patterns(sense, hom):
    nodes = _cobuild_grammar_nodes(hom)
    nodes.extend(_own(sense, '.type-syntax'))
    return unique(plain(node, '.punctuation') for node in nodes
                  if not _inside_separate_usage(node, hom or sense))


def _oxford_examples(sense):
    examples, seen = [], set()
    for node in sense.descendants:
        if not isinstance(node, Tag) or not _same_sense(node, sense):
            continue
        classes = node.get('class', [])
        if not ({'x', 'unx'} & set(classes)):
            continue
        chinese_node = node.select_one('xt chn, unxt chn, xt, unxt')
        english = plain(node, 'xt, unxt, chn')
        chinese = plain(chinese_node)
        if not english or (english, chinese) in seen:
            continue
        seen.add((english, chinese))
        # A pattern on one example must not leak into subsequent examples or
        # the separate Extra Examples box merely because it appeared earlier.
        item = node.find_parent('li')
        if item is not None and item is not sense:
            patterns = [plain(c, 'chn, cft') for c in item.select('.cf')
                        if c.find_parent('li') is item]
        else:
            patterns = [plain(c, 'chn, cft') for c in sense.find_all(class_='cf', recursive=False)]
        highlighted = [plain(c, 'chn, cft') for c in node.select('.cl')]
        collocation = ' · '.join(unique(patterns + highlighted))
        examples.append({'english': english, 'chinese': chinese,
                         'collocation': collocation,
                         'translation_source': translation_source(chinese_node)})
    return examples


def parse_oxford(records):
    senses, ipa, headwords, fingerprints = [], [], [], set()
    for record in records:
        soup = BeautifulSoup(record['html'], 'html.parser')
        for noise in soup.select(NOISE):
            noise.decompose()
        entries = soup.select('.oald-entry-root .entry') or soup.select('.entry')
        for entry in entries:
            headword = plain(entry.select_one('.headword')) or record['headword']
            headwords.append(headword)
            pos = plain(entry.select_one('.webtop .pos, .top-g .pos, .pos'))
            ipa.extend(plain(n) for n in entry.select('.webtop > .phonetics .phons_n_am .phon'))
            for sense in entry.select('.sense'):
                if sense.find_parent(class_='entry') is not entry:
                    continue
                if sense.find_parent(class_='sense') is not None:
                    continue
                if any(set(p.get('class', [])) & {'idioms', 'idiom-g', 'phrasal_verbs', 'phrasal_verb', 'idmg', 'pv-g'}
                       for p in sense.parents if isinstance(p, Tag) and p is not entry):
                    continue
                definition = _first_own(sense, '.def')
                chinese_node = _first_own(sense, 'deft')
                english = plain(definition, 'chn, deft')
                chinese = plain(chinese_node)
                if not english and not chinese:
                    continue
                fingerprint = (headword, pos, english, chinese)
                if fingerprint in fingerprints:
                    continue
                fingerprints.add(fingerprint)
                senses.append({'number': len(senses) + 1,
                               'source_number': sense.get('sensenum', ''),
                               'pos': pos, 'english': english, 'chinese': chinese,
                               'translation_source': translation_source(chinese_node),
                               'patterns': _oxford_patterns(sense),
                               'examples': _oxford_examples(sense)})
    return {'headword': next(iter(headwords), ''), 'us_ipa': ' · '.join(unique(ipa)),
            'all_senses': senses, 'collocation_examples': []}


def parse_cobuild(records):
    senses, ipa, headwords, collocations, seen = [], [], [], [], set()
    for record in records:
        soup = BeautifulSoup(record['html'], 'html.parser')
        # Require an explicit US marker; the packaged COBUILD often has UK only.
        for pron in soup.select('.pronunciation .pron'):
            if pron.select_one('[data-lang="en_US"], [data-lang="en-US"]'):
                ipa.append(plain(pron, '.ptr'))
        for root in soup.select('.cobuild'):
            headword = plain(root.select_one('.headword')) or record['headword']
            headwords.append(headword)
            for sense in root.select('.definitions .sense'):
                if sense.find_parent(class_='sense') is not None:
                    continue
                definition = _first_own(sense, '.def')
                english = plain(definition, '.tips')
                if not english:
                    continue
                hom = sense.find_parent(class_='hom')
                pos = plain(hom.select_one('.gramGrp .pos, .gramGrp.pos')) if hom else ''
                if (pos, english) in seen:
                    continue
                seen.add((pos, english))
                examples = []
                for quote in _own(sense, '.examples .quote'):
                    example = plain(quote, '.tips')
                    if example:
                        # Only this quote's syntax marks its example. The hom
                        # grammar (e.g. "oft NOUN noun") stays in sense.patterns
                        # and must not label every quote as a collocation.
                        local = [plain(n, '.punctuation') for n in quote.select('.type-syntax')
                                 if n.find_parent(class_='quote') is quote]
                        pattern = ' · '.join(unique(local))
                        examples.append({'english': example, 'chinese': '',
                                         'collocation': pattern, 'translation_source': 'missing'})
                senses.append({'number': len(senses) + 1,
                               'source_number': plain(hom.select_one('.sensenum')) if hom else '',
                               'pos': pos, 'english': english, 'chinese': '',
                               'patterns': _cobuild_patterns(sense, hom),
                               'translation_source': 'missing', 'examples': examples})
        for group in soup.select('.collocation .collo-exa'):
            label = group.find_previous_sibling(class_='collo')
            collocation = plain(label) or group.get('cw', '').replace('-', ' ')
            for example in group.select('.blockquote, .quote'):
                english = plain(example, '.tips, .credits')
                if english and not any(e['english'] == english and e['collocation'] == collocation for e in collocations):
                    collocations.append({'english': english, 'chinese': '',
                                         'collocation': collocation, 'translation_source': 'missing'})
    return {'headword': next(iter(headwords), ''), 'us_ipa': ' · '.join(unique(ipa)),
            'all_senses': senses, 'collocation_examples': collocations}


def specialist_entry(source, record):
    soup = BeautifulSoup(record['html'], 'html.parser')
    for noise in soup.select(NOISE + ', head'):
        noise.decompose()
    if source == 'yuhikaku':
        headword = plain(soup.select_one('headword.見出')) or record['headword']
        english_headword = plain(soup.select_one('headword.英語'), 'lang')
        # The source stylesheet renders <meaning> as a paragraph and <def>
        # inline. A <def> here is often one sentence, not a separate sense or
        # paragraph. Retain all meaning blocks, including text outside <def>.
        meanings = [n for n in soup.select('meaning') if n.find_parent('meaning') is None]
        text = '\n\n'.join(plain(n) for n in meanings) if meanings else plain(soup)
        author = plain(soup.select_one('data.筆者名'))
        if author:
            text += '\n\n' + author
        language = 'ja'
    else:
        headword_node = soup.select_one('.chaptersubt')
        headword = plain(headword_node) or record['headword']
        english_headword = plain(headword_node)
        if headword_node:
            headword_node.decompose()
        for br in soup.select('br'):
            br.replace_with('\n')
        content = soup.get_text('', strip=False)
        text = '\n\n'.join(re.sub(r'\s+', ' ', p).strip() for p in re.split(r'\n\s*\n', content) if p.strip())
        language = 'en'
    if not text or text.startswith('@@@LINK='):
        return None
    return {'source': NAMES[source], 'source_id': source, 'headword': headword,
            'english_headword': english_headword,
            'text': text, 'language': language, 'chinese': '', 'translation_source': 'missing'}


class EnglishEntryNotFound(LookupError):
    """No dictionary returned the spelling. Ambiguous redirects have a different error."""


def build_entry(word, store):
    query = english_lookup_text(word)
    candidates = [query]
    base = query.rstrip('.')
    if base != query:
        if len(query) - len(base) > 1:
            candidates.append(base + '.')
        if '.' not in base:
            candidates.append(base)
    for candidate in candidates:
        try:
            return _build_entry(candidate, store)
        except EnglishEntryNotFound:
            if candidate == candidates[-1]:
                raise


def _build_entry(word, store):
    warnings = []
    resolved = resolve_word_form(word, store)
    word, source_id, records = resolved['word'], resolved['source_id'], resolved['records']
    parsed = (parse_oxford(records) if source_id == 'oxford' else parse_cobuild(records))
    specialist, specialist_seen = [], set()
    for source in ('yuhikaku', 'odp'):
        for record in store.lookup(source, word):
            item = specialist_entry(source, record)
            if item and (source, item['text']) not in specialist_seen:
                specialist_seen.add((source, item['text']))
                specialist.append(item)
    if not records and not specialist:
        raise EnglishEntryNotFound(f'No entry for “{word}” in the local dictionaries. Check the spelling or try its base form.')
    all_senses = parsed.pop('all_senses')
    for sense in all_senses[:2]:
        sense['examples'] = compact_examples(sense['examples'])
    parsed['collocation_examples'] = compact_examples(parsed['collocation_examples'], keep_general=False)
    if records and not all_senses:
        warnings.append('The primary dictionary has this headword, but its entry format could not be parsed.')
    if not records:
        source_id = ''
        warnings.append('Only the psychology dictionaries have an entry for this word.')
    if (any(s.get('translation_source') == 'dictionary_ai' for s in all_senses)
            or any(e['translation_source'] == 'dictionary_ai' for s in all_senses[:2] for e in s['examples'])):
        warnings.append('The source dictionary identifies some translations as AI-generated. They are marked individually.')
    return {'word': word, 'source': NAMES[source_id] if source_id else 'Psychology dictionaries',
            'source_id': source_id, 'headword': word,
            'queried_form': resolved['queried_form'], 'normalization': resolved['normalization'],
            'us_ipa': parsed['us_ipa'], 'senses': all_senses[:2],
            'more_senses': [{k: s[k] for k in ('number', 'pos', 'chinese', 'patterns', 'translation_source')}
                            for s in all_senses[2:]],
            'collocation_examples': parsed['collocation_examples'],
            'specialist': specialist, 'warnings': warnings}
