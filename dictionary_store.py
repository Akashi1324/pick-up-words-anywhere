"""Local, read-only MDX source access with an atomic SQLite text index.

No dictionary JavaScript is executed and no MDD resources are loaded. The index
contains private dictionary text and is not intended for publication.
"""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
import fcntl
import json
from pathlib import Path
import re
import sqlite3
import threading
import time
import unicodedata
from urllib.parse import unquote
import zlib

from mdict_utils.base.readmdict import MDX


ROOT = Path(__file__).resolve().parent
SOURCE_NAMES = {
    "oxford": "Oxford Advanced Learner’s English–Chinese Dictionary (10th ed.)",
    "cobuild": "Collins COBUILD 2024",
    "yuhikaku": "有斐閣現代心理学辞典",
    "odp": "Oxford Dictionary of Psychology",
}
JAPANESE_IDS = ("kojien", "shinmeikai", "shogakukan", "yuhikaku")


def dictionary_files(base=ROOT):
    """Read optional local overrides. Relative paths are relative to dictionaries.json."""
    base = Path(base).resolve()
    ids = dict.fromkeys((*SOURCE_NAMES, *JAPANESE_IDS))
    files = {book: {kind: base / "dictionaries" / f"{book}.{kind}" for kind in ("mdx", "mdd")}
             for book in ids}
    config = base / "dictionaries.json"
    if not config.exists():
        return files
    try:
        overrides = json.loads(config.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError("Check that dictionaries.json is readable and contains valid JSON.") from exc
    if not isinstance(overrides, dict):
        raise ValueError("dictionaries.json must contain an object keyed by dictionary ID.")
    for book, paths in overrides.items():
        if book not in files or not isinstance(paths, dict):
            raise ValueError("Check the dictionary IDs and path settings in dictionaries.json.")
        for kind, path in paths.items():
            if kind not in files[book] or not isinstance(path, str) or not path.strip():
                raise ValueError(f"Set mdx or mdd to a file path for {book} in dictionaries.json.")
            files[book][kind] = base / Path(path).expanduser()
    return files


_THREAD_LOCK = threading.RLock()
_LINK = re.compile(r"^@@@LINK=(.*?)\s*$", re.S)


class DictionaryError(RuntimeError):
    pass


def dictionary_failure(name, error):
    """Return an actionable message safe to include in a card or export."""
    if isinstance(error, FileNotFoundError):
        action = "The MDX file is missing. Check its location in dictionaries.json."
    elif isinstance(error, PermissionError):
        action = "Permission denied. Check the dictionary and index folder permissions."
    elif isinstance(error, sqlite3.DatabaseError):
        action = "The local index could not be opened. Check disk space and rebuild the index."
    else:
        action = "Could not read the dictionary. Check the MDX edition and file integrity, then restart."
    return f"{name}: {action}"


def normalize(value: str) -> str:
    return unicodedata.normalize("NFC", value).strip().casefold()


class Store:
    def __init__(self, base=ROOT, sources=None):
        self.base = Path(base).resolve()
        if sources is None:
            paths = dictionary_files(self.base)
            sources = {book: {"name": name, "path": paths[book]["mdx"]} for book, name in SOURCE_NAMES.items()}
        self.sources = sources
        self.data = self.base / "data"
        self.data.mkdir(parents=True, exist_ok=True)
        self.db = self.data / "dictionaries.sqlite"
        self.lock_path = self.data / ".dictionary-index.lock"
        self._errors = {}
        with self._connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS sources (
                    source TEXT PRIMARY KEY, path TEXT NOT NULL,
                    mtime_ns INTEGER NOT NULL, size INTEGER NOT NULL,
                    entries INTEGER NOT NULL, indexed_at TEXT NOT NULL,
                    header TEXT NOT NULL, seconds REAL NOT NULL);
                CREATE TABLE IF NOT EXISTS entries (
                    id INTEGER PRIMARY KEY, source TEXT NOT NULL,
                    headword TEXT NOT NULL, normalized TEXT NOT NULL,
                    html BLOB NOT NULL);
                CREATE INDEX IF NOT EXISTS entries_lookup
                    ON entries(source, normalized);
            """)

    @contextmanager
    def _connect(self):
        db = sqlite3.connect(self.db, timeout=120)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    @contextmanager
    def _locked(self):
        with _THREAD_LOCK, self.lock_path.open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(lock, fcntl.LOCK_UN)

    def _info(self, source):
        if source not in self.sources:
            raise ValueError("Unknown dictionary source")
        item = self.sources[source]
        if isinstance(item, (str, Path)):
            return {"name": source, "path": str(item)}
        return item

    @staticmethod
    def _same(row, path, stat):
        return bool(row and row["path"] == str(path)
                    and row["mtime_ns"] == stat.st_mtime_ns
                    and row["size"] == stat.st_size)

    def _ensure_one(self, source):
        info = self._info(source)
        path = Path(info["path"]).expanduser().resolve()
        if not path.is_file():
            raise DictionaryError(dictionary_failure(info["name"], FileNotFoundError()))
        stat = path.stat()
        with self._connect() as db:
            current = db.execute("SELECT * FROM sources WHERE source=?", (source,)).fetchone()
            if self._same(current, path, stat):
                self._errors.pop(source, None)
                return
        with self._locked(), self._connect() as db:
            stat = path.stat()
            current = db.execute("SELECT * FROM sources WHERE source=?", (source,)).fetchone()
            if self._same(current, path, stat):
                self._errors.pop(source, None)
                return
            started = time.monotonic()
            try:
                mdx = MDX(str(path))
                db.execute("BEGIN IMMEDIATE")
                db.execute("DELETE FROM entries WHERE source=?", (source,))
                batch = []
                count = 0
                for key, raw in mdx.items():
                    headword = key.decode("utf-8") if isinstance(key, bytes) else key
                    data = raw if isinstance(raw, bytes) else raw.encode("utf-8")
                    # Validate UTF-8 before indexing instead of hiding damaged text.
                    data.decode("utf-8")
                    batch.append((source, headword, normalize(headword), zlib.compress(data)))
                    count += 1
                    if len(batch) == 2000:
                        db.executemany("INSERT INTO entries(source,headword,normalized,html) VALUES(?,?,?,?)", batch)
                        batch.clear()
                if batch:
                    db.executemany("INSERT INTO entries(source,headword,normalized,html) VALUES(?,?,?,?)", batch)
                final = path.stat()
                if (stat.st_mtime_ns, stat.st_size) != (final.st_mtime_ns, final.st_size):
                    raise DictionaryError("The dictionary changed during indexing. Try again.")
                header = {(k.decode("utf-8", errors="replace") if isinstance(k, bytes) else k):
                          (v.decode("utf-8", errors="replace") if isinstance(v, bytes) else v)
                          for k, v in mdx.header.items()}
                db.execute("INSERT OR REPLACE INTO sources VALUES(?,?,?,?,?,?,?,?)",
                           (source, str(path), stat.st_mtime_ns, stat.st_size, count,
                            datetime.now(timezone.utc).isoformat(),
                            json.dumps(header, ensure_ascii=False), time.monotonic() - started))
                db.commit()
                self._errors.pop(source, None)
            except DictionaryError:
                db.rollback()
                raise
            except Exception as exc:
                db.rollback()
                raise DictionaryError(dictionary_failure(info["name"], exc)) from exc

    def ensure_index(self, source=None):
        """Index each present source; existing current indexes are reused.

        With a source argument, a read/index failure is raised. For startup of
        all sources, failures are reported in status so other dictionaries stay
        usable; lookup never silently uses stale records for a changed source.
        """
        if source is not None:
            self._ensure_one(source)
        else:
            for key in self.sources:
                try:
                    self._ensure_one(key)
                except DictionaryError as exc:
                    self._errors[key] = str(exc)
        return self.status()

    def status(self):
        with self._connect() as db:
            saved = {r["source"]: r for r in db.execute("SELECT * FROM sources")}
        result = []
        for key in self.sources:
            info = self._info(key)
            path = Path(info["path"]).expanduser().resolve()
            row = saved.get(key)
            exists = path.is_file()
            ready = exists and self._same(row, path, path.stat())
            result.append({"source": key, "name": info["name"], "path": str(path),
                           "exists": exists, "ready": bool(ready),
                           "entries": row["entries"] if row else 0,
                           "indexed_at": row["indexed_at"] if row else None,
                           "index_seconds": row["seconds"] if row else None,
                           "error": self._errors.get(key) if exists else "Dictionary file missing at the configured path."})
        return result

    def lookup(self, source, word):
        if not isinstance(word, str) or not word.strip():
            return []
        # An uninstalled dictionary is optional. Losing a previously indexed
        # dictionary must never silently erase saved material on re-lookup.
        info = self._info(source)
        path = Path(info["path"]).expanduser()
        if not path.is_file():
            with self._connect() as db:
                indexed = db.execute("SELECT 1 FROM sources WHERE source=?", (source,)).fetchone()
            if not indexed:
                return []
        self._ensure_one(source)
        found, seen_results = [], set()
        with self._connect() as db:
            def resolve(query, matched=None, chain=(), depth=0):
                norm = normalize(query)
                if norm in chain or depth > 16:
                    raise DictionaryError(f"{info['name']}: a redirect is circular or too long. Check the MDX file.")
                rows = db.execute("SELECT headword, html FROM entries WHERE source=? AND normalized=? ORDER BY id",
                                  (source, norm)).fetchall()
                if not rows and depth:
                    raise DictionaryError(f"{info['name']}: a redirect target is missing. Check the MDX file.")
                for row in rows:
                    headword = row["headword"]
                    html = zlib.decompress(row["html"]).decode("utf-8").strip("\x00")
                    matched_word = matched or headword
                    link = _LINK.match(html.strip())
                    if link:
                        target = unquote(link.group(1).strip())
                        if target.startswith("entry://"):
                            target = target[8:]
                        resolve(target, matched_word, chain + (norm,), depth + 1)
                    else:
                        identity = (headword, html)
                        if identity not in seen_results:
                            seen_results.add(identity)
                            found.append({"source": source, "headword": headword,
                                          "matched_headword": matched_word, "html": html,
                                          "lookup_chain": list(chain) + [headword]})
            resolve(word)
        return found


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("word", nargs="?")
    parser.add_argument("--source", choices=list(SOURCE_NAMES))
    args = parser.parse_args()
    store = Store()
    store.ensure_index()
    print(json.dumps(store.lookup(args.source or "oxford", args.word) if args.word else store.status(),
                     ensure_ascii=False, indent=2))
