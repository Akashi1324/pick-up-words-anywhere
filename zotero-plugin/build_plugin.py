#!/usr/bin/env python3
"""Build a Zotero add-on for this computer from the notebook source."""
import argparse
import json
from pathlib import Path
import zipfile


def main():
    plugin_dir = Path(__file__).resolve().parent
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, default=plugin_dir.parent,
                        help='Directory containing server.py and .venv/bin/python')
    parser.add_argument('--port', type=int, default=8774)
    parser.add_argument('--notebook-root', type=Path,
                        help='Optional isolated notebook archive directory; omitted for normal use')
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    # Zotero 10 rejects missing update_url as a generic compatibility error.
    manifest = json.loads((plugin_dir / 'source' / 'manifest.json').read_text())
    compatibility = manifest.get('applications', {}).get('zotero', {})
    for field in ('id', 'update_url', 'strict_min_version', 'strict_max_version'):
        if not compatibility.get(field):
            parser.error(f'manifest applications.zotero.{field} is required')
    if not compatibility['update_url'].startswith('https://127.0.0.1:'):
        parser.error('this local-only build requires an HTTPS loopback update placeholder')
    if not 1 <= args.port <= 65535:
        parser.error('port must be 1–65535')
    root = args.root.expanduser().resolve()
    if not (root / 'server.py').is_file() or not (root / '.venv/bin/python').is_file():
        parser.error('root must contain server.py and .venv/bin/python')
    config = {'root': str(root), 'port': args.port, 'origin': f'http://127.0.0.1:{args.port}'}
    if args.notebook_root is not None:
        config['notebookRoot'] = str(args.notebook_root.expanduser().resolve())
    output = args.output or plugin_dir / 'dist' / f'pick-up-words-anywhere-{args.port}.xpi'
    output.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(output, 'w', compression=zipfile.ZIP_DEFLATED) as package:
        for filename in ('manifest.json', 'bootstrap.js'):
            package.write(plugin_dir / 'source' / filename, filename)
        package.writestr('config.js', 'var VocabularyNotebookConfig = Object.freeze('
                          + json.dumps(config, ensure_ascii=False) + ');\n')
    print(output.resolve())


if __name__ == '__main__':
    main()
