"""Persistent headword/offset index. All article bytes stay in the original MDX."""
from contextlib import closing, contextmanager
import fcntl
import json
import os
from pathlib import Path
import sqlite3
from tempfile import NamedTemporaryFile
import unicodedata
from urllib.parse import unquote

from mdict_utils.base.readmdict import MDX
from mdict_utils.reader import get_record


def key(text):
    return unicodedata.normalize("NFKC", text).casefold().strip()


def fingerprint(path):
    info = path.stat()
    return json.dumps([str(path.resolve()), info.st_ino, info.st_size, info.st_mtime_ns])


class _Reader(MDX):
    """mdict-utils 1.3.14 random access requires just two saved directory fields."""

    def __init__(self, path, directory):
        self.directory = directory
        super().__init__(str(path))

    def _read_keys(self):
        self._record_block_offset, self._num_entries = self.directory
        return ()


def _existing(index, version):
    if not index.is_file():
        return None
    with closing(sqlite3.connect(index)) as db:
        try:
            return db.execute("SELECT records_offset, entry_count FROM source WHERE version=?", (version,)).fetchone()
        except sqlite3.DatabaseError:
            # A damaged generated index can be rebuilt from the read-only source.
            return None


def _build(path, index, version):
    mdx = MDX(str(path))
    offsets = mdx._key_list
    directory = mdx._record_block_offset, len(offsets)
    def rows():
        for i, (start, word) in enumerate(offsets):
            size = offsets[i+1][0] - start if i+1 < len(offsets) else -1
            yield key(word.decode("utf-8")), start, size

    with NamedTemporaryFile(dir=index.parent, prefix=".building-", delete=False) as handle:
        staging = Path(handle.name)
    try:
        with closing(sqlite3.connect(staging)) as db:
            db.execute("PRAGMA journal_mode=OFF")
            db.execute("CREATE TABLE source(version TEXT, records_offset INTEGER, entry_count INTEGER)")
            db.execute("CREATE TABLE keys(word TEXT, pos INTEGER, size INTEGER, PRIMARY KEY(word,pos)) WITHOUT ROWID")
            db.executemany("INSERT OR IGNORE INTO keys VALUES(?,?,?)", rows())
            db.execute("INSERT INTO source VALUES(?,?,?)", (version, *directory))
            db.commit()
        if fingerprint(path) != version:
            raise OSError("The dictionary changed during indexing. Try again.")
        os.replace(staging, index)
    finally:
        staging.unlink(missing_ok=True)
    return directory


class LocalIndex:
    def __init__(self, path, index, version):
        self.path = path
        self.index = index
        self.version = version
        index.parent.mkdir(parents=True, exist_ok=True)
        with index.with_suffix(".lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            directory = _existing(index, version) or _build(path, index, version)
        self.reader = _Reader(path, directory)

    @contextmanager
    def open(self):
        with closing(sqlite3.connect(self.index)) as db:
            db.execute("BEGIN")
            if not db.execute("SELECT 1 FROM source WHERE version=?", (self.version,)).fetchone():
                raise OSError("The dictionary index changed. Try again.")
            yield lambda term: self._articles(db, term)

    def _articles(self, db, term):
        output, visited = [], set()
        def resolve(target):
            norm = key(target)
            if norm in visited:
                return
            visited.add(norm)
            for start, size in db.execute("SELECT pos,size FROM keys WHERE word=? ORDER BY pos", (norm,)):
                if size == 0:
                    continue
                raw = get_record(self.reader, target, start, size).strip("\x00\r\n ")
                if raw.startswith("@@@LINK="):
                    destination = unquote(raw[8:].strip()).removeprefix("entry://")
                    resolve(destination)
                elif raw:
                    output.append((target, raw))
        resolve(term)
        if fingerprint(self.path) != self.version:
            raise OSError("The dictionary changed during lookup. Try again.")
        return output
