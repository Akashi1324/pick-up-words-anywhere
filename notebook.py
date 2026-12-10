"""Personal, local daily vocabulary archive. No model calls or network requests."""
import json
import re
import sqlite3
import threading
import unicodedata
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

TIMEZONE = 'Asia/Tokyo'
LOOKUP_SOURCE_LABELS = {'zotero': 'Zotero', 'chrome': 'Chrome', 'word': 'Word', 'powerpoint': 'PowerPoint',
                       'manual': 'Manual lookup', 'unknown': 'Unknown'}


def validate_lookup_source(value):
    if not isinstance(value, str) or value not in LOOKUP_SOURCE_LABELS:
        raise ValueError('Choose a lookup source from: ' + ', '.join(LOOKUP_SOURCE_LABELS))
    return value


def source_filter(lookup_source):
    if lookup_source is None:
        return '', ()
    # Older cards contain no lookup provenance. Their dictionary "source"
    # describes the definition, so it cannot identify the lookup client.
    return """ AND EXISTS (
        SELECT 1 FROM json_each(COALESCE(json_extract(e.payload, '$.lookup_sources'), '["unknown"]'))
        WHERE value = ?
    )""", (validate_lookup_source(lookup_source),)


def read_card(payload):
    card = json.loads(payload)
    card.setdefault('lang', 'en')
    card.setdefault('lookup_sources', ['unknown'])
    # Older Japanese cards could store a reader exception (including a local
    # filename). Replace only those generated notices when displaying or exporting.
    if card.get('unavailable_sources') and card.get('warnings'):
        safe_warnings = []
        for warning in card['warnings']:
            for book in card['unavailable_sources']:
                if warning.startswith((f'Could not open {book} (', f'Could not open {book}:',
                                       f'Could not read the entry in {book}:', f'未能查阅{book}', f'未能读取{book}')):
                    warning = f'{book}: Could not read the dictionary. Check the MDX file and its permissions.'
                    break
            safe_warnings.append(warning)
        card['warnings'] = safe_warnings
    return card


def normalize_word(word):
    if not isinstance(word, str):
        raise ValueError('Enter an English word or phrase.')
    word = unicodedata.normalize('NFKC', word).strip()
    if not word or len(word) > 120 or any(ord(c) < 32 for c in word):
        raise ValueError('Enter a single-line word or phrase of 1–120 characters.')
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9 '\-’.()]*", word):
        raise ValueError('Enter an English word or phrase. Spaces, hyphens and apostrophes are allowed.')
    return ' '.join(word.split())


_ENGLISH_WRAPPERS = {'(': ')', '[': ']', '"': '"', "'": "'", '‘': '’', '“': '”'}


def english_lookup_text(raw):
    """Clean copied text for lookup; dictionary headwords and saved keys use normalize_word."""
    if not isinstance(raw, str) or len(raw) > 256:
        raise ValueError('Select an English word or phrase.')
    text = unicodedata.normalize('NFKC', raw)
    text = re.sub(r'(?<=[A-Za-z])\u00ad(?=[A-Za-z])', '', text)
    if any(unicodedata.category(c) in {'Cc', 'Cf', 'Zl', 'Zp'} for c in text):
        raise ValueError('Select a single-line English word or phrase without control characters.')
    text = text.strip()
    # A dot may be part of a dictionary entry (a.m.). Preserve it through
    # wrapper removal so the dictionary can decide whether it is punctuation.
    dots = 0
    while text:
        while text and text[-1] in '.,;:!?。':
            dots += text[-1] == '.'
            text = text[:-1].rstrip()
        if len(text) < 2 or _ENGLISH_WRAPPERS.get(text[0]) != text[-1]:
            break
        text = text[1:-1].strip()
    if (re.search(r'(?i)(?:www\.|mailto:|://)', text)
            or re.fullmatch(r'(?:[a-zA-Z0-9-]{2,}\.)+[a-zA-Z]{2,}', text)):
        raise ValueError('Select an English word or phrase outside a web address.')
    return normalize_word(text + '.' * dots)


def notebook_language(value):
    if value not in ('en', 'ja'):
        raise ValueError('Choose the English or Japanese notebook.')
    return value


_JAPANESE_SCRIPT = re.compile(r'[\u3040-\u30ff\u31f0-\u31ff\u3400-\u4dbf\u4e00-\u9fff'
                              r'\uf900-\ufaff\U00020000-\U0002ffff\U00030000-\U000323af々〆〇]')


def lookup_language(word, requested='auto'):
    if requested != 'auto':
        return notebook_language(requested)
    if not isinstance(word, str):
        raise ValueError('Enter a word to look up.')
    return 'ja' if _JAPANESE_SCRIPT.search(unicodedata.normalize('NFKC', word)) else 'en'


def japanese_word(word):
    if not isinstance(word, str) or any(unicodedata.category(c).startswith('C') for c in word):
        raise ValueError('Select a Japanese word or phrase.')
    word = unicodedata.normalize('NFKC', word).strip()
    if (not 1 <= len(word) <= 120 or not any(c.isalnum() for c in word) or
            any(not (c.isalnum() or unicodedata.category(c).startswith('M') or c in " ・々〆〇ー〜~‐‑–—-’'()./")
                for c in word) or re.search(r'(?<!\d)/|/(?!\d)', word)):
        raise ValueError('Select a word or phrase of 1–120 characters.')
    return ' '.join(word.split())


def safe_date(value):
    if not isinstance(value, str) or not re.fullmatch(r'\d{4}-\d{2}-\d{2}', value):
        raise ValueError('Enter the date in YYYY-MM-DD format.')
    datetime.strptime(value, '%Y-%m-%d')
    return value


def retain_unavailable_sources(entry, previous):
    """A failed dictionary read must not erase that book's previously saved material."""
    old = previous.get('japanese')
    missing = entry.get('unavailable_sources')
    if not old or not missing:
        return entry
    from japanese_dictionary import NAMES
    order = [NAMES[book] for book in ('kojien', 'shinmeikai', 'shogakukan')] + ['']
    current = dict(entry['japanese'])
    restored = []
    old_source = old.get('primary_source') or ''
    new_source = current.get('primary_source') or ''
    if old_source in missing and old_source in order and new_source in order and order.index(old_source) < order.index(new_source):
        current.update(primary_source=old_source, definitions=old['definitions'])
        restored.append(old_source)
    for section, book in (('examples','shogakukan'), ('specialist','yuhikaku')):
        if NAMES[book] in missing and old.get(section) and not current.get(section):
            current[section] = old[section]
            restored.append(NAMES[book])
    if restored:
        note = 'Kept material saved earlier today from ' + ', '.join(dict.fromkeys(restored)) + '.'
        return {**entry, 'japanese':current, 'warnings':[*entry.get('warnings', []), note]}
    return entry


def md_text(value):
    return re.sub(r'([\\`*_{}\[\]<>#+!|])', r'\\\1', str(value or ''))


def queried_form_details(entry):
    """Keep each intentional input's dictionary-supported form description."""
    details = {item['form'].casefold(): item for item in entry.get('queried_form_details', [])
               if isinstance(item, dict) and isinstance(item.get('form'), str)}
    for form in entry.get('queried_forms', []):
        details.setdefault(form.casefold(), {'form': form, 'reason': '', 'form_labels': []})
    form = entry.get('queried_form')
    if form:
        norm = entry.get('normalization') or {}
        if norm or form.casefold() not in details:
            details[form.casefold()] = {'form': form, 'reason': norm.get('reason',''),
                                      'form_labels': norm.get('form_labels', [])}
    return list(details.values())


def form_description(detail, word):
    labels = ', '.join(detail.get('form_labels', []))
    form = detail['form'] + (f' ({labels})' if labels else '')
    reason = detail.get('reason', '')
    method = 'base form' if reason == 'dictionary_inflection' else ('parent entry' if reason == 'dictionary_derivation' else 'headword')
    return f'Looked up {form}. Saved under the {method} {word}.'


def markdown(entries, date, lookup_source=None, *, language='en'):
    title = 'Japanese vocabulary notebook' if language == 'ja' else 'English vocabulary notebook'
    lines = [f'# {title} · {date}', '', f"{len(entries)} {'word' if len(entries) == 1 else 'words'} · {TIMEZONE}", '']
    if lookup_source is not None:
        lines += ['Filtered by lookup source: ' + LOOKUP_SOURCE_LABELS[validate_lookup_source(lookup_source)], '']
    def example(e):
        prefix = '**' + md_text(e['collocation']) + '** — ' if e.get('collocation') else ''
        lines.append('- ' + prefix + md_text(e.get('english')))
        if e.get('chinese'):
            lines[-1] += '  '
            lines.append('  ' + md_text(e['chinese']))
        if e.get('translation_source') == 'dictionary_ai':
            lines.append('  (The dictionary marks this translation as AI-generated.)')
    def image_links(item):
        for image in item.get('images', []):
            params = urlencode({'dictionary':image['dictionary'], 'path':image['path']})
            lines.append(f"[{md_text(image.get('label') or 'Original image')}](http://127.0.0.1:8774/api/ja/image?{params})")
    for entry in entries:
        lines += ['## ' + md_text(entry['word']), '',
                  md_text(entry.get('source')), '']
        sources = entry.get('lookup_sources', ['unknown'])
        lines += ['Lookup source: ' + ', '.join(LOOKUP_SOURCE_LABELS[source] for source in sources), '']
        if entry.get('lookup_count'):
            prefix = '≥' if entry.get('lookup_count_legacy') else ''
            lines += [f"Lookups: {prefix}{entry['lookup_count']}", '']
        forms = [form for form in entry.get('queried_forms', [])
                 if form.casefold() != entry['word'].casefold()]
        if forms:
            lines += ['Forms looked up: ' + ', '.join(md_text(form) for form in forms), '']
            for detail in queried_form_details(entry):
                if detail['form'].casefold() != entry['word'].casefold():
                    lines += [md_text(form_description(detail, entry['word'])), '']
        if entry.get('us_ipa'):
            lines += ['US pronunciation: ' + md_text(entry['us_ipa']), '']
        jp = entry.get('japanese', {})
        for item in jp.get('definitions', []):
            heading = ' · '.join(dict.fromkeys(s for s in (item.get('source'), item.get('headword'), item.get('reading')) if s))
            lines += ['### ' + md_text(heading), '', md_text(item['text']), '']
            image_links(item)
        examples = jp.get('examples', [])
        if examples:
            lines += ['### ' + md_text(examples[0]['source']) + ' · Examples', '']
            for item in examples:
                label = ' · '.join(dict.fromkeys(s for s in (item.get('headword'), item.get('reading')) if s))
                lines += ['- ' + (md_text(label) + ' — ' if label else '') + md_text(item['ja'])]
                if item.get('zh'):
                    lines[-1] += '  '
                    lines.append('  ' + md_text(item['zh']))
                image_links(item)
            lines.append('')
        for item in jp.get('specialist', []):
            heading = ' · '.join(s for s in (item.get('source'), item.get('headword'), item.get('english')) if s)
            lines += ['### ' + md_text(heading), '', md_text(item['text']), '']
            image_links(item)
        for s in entry.get('senses', []):
            lines += [f"### {s.get('number', '')}. {md_text(s.get('pos'))}", '',
                      md_text(s.get('english'))]
            if s.get('chinese'):
                lines[-1] += '  '
                lines.append(md_text(s['chinese']))
            lines.append('')
            if s.get('translation_source') == 'dictionary_ai':
                lines += ['The dictionary marks this translation as AI-generated.', '']
            for e in s.get('examples', []):
                example(e)
            lines.append('')
        if entry.get('more_senses'):
            lines += ['### Other senses', '']
            for s in entry['more_senses']:
                parts = [md_text(s.get('pos'))]
                parts += ['**' + md_text(p) + '**' for p in s.get('patterns', [])]
                parts += [md_text(s.get('chinese'))]
                if any(parts):
                    lines.append(f"- {s.get('number', '')}. " + ' '.join(p for p in parts if p))
        if entry.get('collocation_examples'):
            lines += ['', '### Collocation examples', '']
            for e in entry['collocation_examples']:
                example(e)
        for item in entry.get('specialist', []):
            headword = '**' + md_text(item.get('headword')) + '**'
            equivalent = item.get('english_headword', '')
            if equivalent and equivalent.casefold() != item.get('headword', '').casefold():
                headword += ' ' + md_text(equivalent)
            lines += ['', '### ' + md_text(item.get('source')), '',
                      headword + '  ', md_text(item.get('text')), '']
        if entry.get('notes'):
            lines += ['', '### My notes', '', md_text(entry['notes']), '']
        for warning in entry.get('warnings', []):
            lines += ['> ' + md_text(warning)]
        lines += ['', '---', '']
    return '\n'.join(lines)


class Notebook:
    def __init__(self, base, clock=None, *, language='en'):
        self.base = Path(base)
        self.language = notebook_language(language)
        self.data = self.base / 'data'
        if language == 'ja':
            self.data = self.data / 'ja'
        self.data.mkdir(parents=True, exist_ok=True)
        self.path = self.data / 'notebook.sqlite'
        self.lock = threading.RLock()
        self.clock = clock or (lambda: datetime.now(ZoneInfo(TIMEZONE)))
        with self.connect() as db:
            db.execute('CREATE TABLE IF NOT EXISTS entries (id INTEGER PRIMARY KEY, date TEXT NOT NULL, word_key TEXT NOT NULL, payload TEXT NOT NULL, deleted_at TEXT, UNIQUE(date,word_key))')
            if 'deleted_at' not in {row[1] for row in db.execute('PRAGMA table_info(entries)')}:
                db.execute('ALTER TABLE entries ADD COLUMN deleted_at TEXT')
            db.execute('CREATE TABLE IF NOT EXISTS lookup_stats (word_key TEXT PRIMARY KEY, lookup_count INTEGER NOT NULL CHECK(lookup_count >= 1), legacy INTEGER NOT NULL DEFAULT 0 CHECK(legacy IN (0,1)))')
            # An old daily card proves at least one lookup, but the earlier
            # program did not record same-day repetitions. Never invent them.
            db.execute('INSERT OR IGNORE INTO lookup_stats(word_key,lookup_count,legacy) SELECT word_key,COUNT(*),1 FROM entries GROUP BY word_key')

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=30)
        try:
            with db:
                yield db
        finally:
            db.close()

    def days(self, lookup_source=None):
        clause, params = source_filter(lookup_source)
        with self.connect() as db:
            rows = db.execute('SELECT date, COUNT(*) FROM entries e WHERE deleted_at IS NULL'
                              + clause + ' GROUP BY date ORDER BY date DESC', params)
            return [{'date': date, 'count': count} for date, count in rows]

    def entries(self, date=None, query='', lookup_source=None):
        return self._entries(date, query, lookup_source=lookup_source)

    def trash(self, lookup_source=None):
        return self._entries(deleted=True, lookup_source=lookup_source)

    def _entries(self, date=None, query='', deleted=False, lookup_source=None):
        clause, params = source_filter(lookup_source)
        condition = 'e.deleted_at IS NOT NULL' if deleted else 'e.deleted_at IS NULL'
        if date:
            condition += ' AND e.date=?'
            params = (safe_date(date),) + params
        with self.connect() as db:
            rows = db.execute('SELECT e.id,e.payload,s.lookup_count,s.legacy,e.deleted_at FROM entries e '
                              'JOIN lookup_stats s ON e.word_key=s.word_key WHERE ' + condition + clause
                              + ' ORDER BY e.date DESC,e.id DESC', params).fetchall()
        values = [read_card(payload) | {'id':ident,'lookup_count':count,'lookup_count_legacy':bool(legacy)}
                  | ({'deleted_at':deleted_at} if deleted else {})
                  for ident,payload,count,legacy,deleted_at in rows]
        q = unicodedata.normalize('NFKC', query).casefold().strip()
        return [e for e in values if not q or q in e['word'].casefold()
                or q in e.get('notes','').casefold()
                or any(q in form.casefold() for form in e.get('queried_forms', []))
                or any(q in unicodedata.normalize('NFKC', s.get(field) or '').casefold()
                       for section in ('definitions', 'specialist') for s in e.get('japanese', {}).get(section, [])
                       for field in ('reading', 'headword', 'english'))]

    def save(self, entry, lookup_source='unknown'):
        validate_lookup_source(lookup_source)
        normalize = japanese_word if self.language == 'ja' else normalize_word
        word = normalize(entry['word'])
        now = self.clock()
        if now.tzinfo is None:
            raise ValueError('The archive clock must include a time zone.')
        now = now.astimezone(ZoneInfo(TIMEZONE))
        date, stamp = now.date().isoformat(), now.isoformat()
        with self.lock, self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            old = db.execute('SELECT id,payload FROM entries WHERE date=? AND word_key=?',(date,word.casefold())).fetchone()
            previous = read_card(old[1]) if old else {}
            if self.language == 'ja':
                entry = retain_unavailable_sources(entry, previous)
            sources = previous.get('lookup_sources', []) + [lookup_source]
            queried = normalize(entry.get('queried_form', word))
            previous_forms = previous.get('queried_forms', [previous.get('queried_form', previous.get('word', word))]) if previous else []
            forms = list({form.casefold(): form for form in previous_forms + [queried]}.values())
            details = {item['form'].casefold(): item for item in queried_form_details(previous)}
            for item in queried_form_details(entry | {'queried_form': queried}):
                details[item['form'].casefold()] = item
            data = {k:v for k,v in entry.items() if k not in ('id','lookup_source','lookup_count','lookup_count_legacy','archive_warning','deleted_at')} | {'word':word, 'lang':self.language, 'date':date, 'created_at':previous.get('created_at',stamp),
                            'updated_at':stamp, 'notes':previous.get('notes',''),
                            'lookup_sources':list(dict.fromkeys(sources)),
                            'queried_form':queried, 'queried_forms':forms,
                            'queried_form_details':list(details.values())}
            db.execute('INSERT INTO entries(date,word_key,payload) VALUES(?,?,?) ON CONFLICT(date,word_key) DO UPDATE SET payload=excluded.payload,deleted_at=NULL', (date,word.casefold(),json.dumps(data,ensure_ascii=False)))
            db.execute('INSERT INTO lookup_stats(word_key,lookup_count,legacy) VALUES(?,1,0) ON CONFLICT(word_key) DO UPDATE SET lookup_count=lookup_stats.lookup_count+1', (word.casefold(),))
            ident = db.execute('SELECT id FROM entries WHERE date=? AND word_key=?',(date,word.casefold())).fetchone()[0]
            count,legacy = db.execute('SELECT lookup_count,legacy FROM lookup_stats WHERE word_key=?',(word.casefold(),)).fetchone()
            affected_dates = [row[0] for row in db.execute('SELECT date FROM entries WHERE word_key=?',(word.casefold(),))]
            db.commit()
            archive_status = self.refresh_archives(affected_dates)
        return data | {'id':ident,'lookup_count':count,'lookup_count_legacy':bool(legacy)} | archive_status

    def update_notes(self, ident, notes):
        if not isinstance(notes,str) or len(notes)>20000:
            raise ValueError('Enter a note of up to 20,000 characters.')
        with self.lock, self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT e.payload,s.lookup_count,s.legacy FROM entries e JOIN lookup_stats s ON e.word_key=s.word_key WHERE e.id=? AND e.deleted_at IS NULL',(ident,)).fetchone()
            if not row:
                raise KeyError('Entry not found.')
            entry = read_card(row[0]); entry['notes'] = notes
            entry['updated_at'] = self.clock().astimezone(ZoneInfo(TIMEZONE)).isoformat()
            db.execute('UPDATE entries SET payload=? WHERE id=?',(json.dumps(entry,ensure_ascii=False),ident)); db.commit()
            archive_status = self.refresh_archives([entry['date']])
        return entry | {'id':ident,'lookup_count':row[1],'lookup_count_legacy':bool(row[2])} | archive_status

    def delete(self, ident, all_dates=False):
        if type(all_dates) is not bool:
            raise ValueError('all_dates must be a boolean.')
        with self.lock, self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            anchor = db.execute('SELECT word_key,deleted_at FROM entries WHERE id=?',(ident,)).fetchone()
            if not anchor:
                raise KeyError('Entry not found.')
            # A repeated all-dates request must not reach new/recovered cards
            # through an already-deleted anchor.
            if anchor[1] is not None:
                return {'deleted':[]}
            where, value = ('word_key',anchor[0]) if all_dates else ('id',ident)
            rows = db.execute(f'SELECT id,date,payload FROM entries WHERE {where}=? AND deleted_at IS NULL ORDER BY date,id',(value,)).fetchall()
            now = self.clock()
            if now.tzinfo is None:
                raise ValueError('The archive clock must include a time zone.')
            stamp = now.astimezone(ZoneInfo(TIMEZONE)).isoformat()
            db.executemany('UPDATE entries SET deleted_at=? WHERE id=?',[(stamp,row[0]) for row in rows])
            db.commit()
            archive_status = self.refresh_archives(dict.fromkeys(row[1] for row in rows))
        return {'deleted':[{'id':row[0],'word':json.loads(row[2])['word'],'date':row[1]} for row in rows]} | archive_status

    def restore(self, ident):
        with self.lock, self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT e.payload,s.lookup_count,s.legacy FROM entries e JOIN lookup_stats s ON e.word_key=s.word_key WHERE e.id=?',(ident,)).fetchone()
            if not row:
                raise KeyError('Entry not found.')
            db.execute('UPDATE entries SET deleted_at=NULL WHERE id=?',(ident,))
            db.commit()
            entry = read_card(row[0]) | {'id':ident,'lookup_count':row[1],'lookup_count_legacy':bool(row[2])}
            archive_status = self.refresh_archives([entry['date']])
        return {'entry':entry} | archive_status

    def refresh_archives(self, dates):
        """Mirrors are secondary: never report a committed lookup as failed."""
        failed = False
        for date in dates:
            try:
                self.archive(date)
            except (OSError, sqlite3.Error):
                failed = True
        return {'archive_warning':'Your entry was saved, but the daily export could not be updated. Check disk space and file permissions.'} if failed else {}

    def archive(self, date):
        """Generated daily mirrors; SQLite remains the source of truth."""
        folder = self.data / 'days'; folder.mkdir(exist_ok=True)
        rows = self.entries(date)
        document = {'date':date,'timezone':TIMEZONE,'entries':rows}
        if self.language == 'ja':
            document['lang'] = 'ja'
        for suffix, text in [('json',json.dumps(document,ensure_ascii=False,indent=2)),('md',markdown(rows,date,language=self.language))]:
            target = folder / f'{date}.{suffix}'
            temp = target.with_suffix('.'+suffix+'.tmp')
            temp.write_text(text,encoding='utf-8');temp.replace(target)
