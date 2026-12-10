# How to contribute and publish updates

Start from this public repository. To port a fix from a personal installation, reapply the relevant code change here and add a small test with an entry you wrote yourself. Keep the public app's paths, identifiers, and English interface consistent.

1. Run the tests below in the project folder. The Python tests create their own temporary data.
2. Stage the specific source files you changed. Read `git diff --cached --name-status` and `git diff --cached` before publishing. For the first release, review the complete contents of every file.
3. Keep dictionary files and copied entries, private paths and settings, cards, local databases, logs, browser or Zotero profiles, backups, and locally built plugins out of the commit. Write fresh sample text for examples and tests. If an update might reveal personal data or require a change to someone's active installation, get their approval first.
4. Push the reviewed commit to the public repository. Compare the published commit with the reviewed version before sharing it. Changes made in a personal installation do not upload automatically.

## Checks

```sh
.venv/bin/python -m unittest discover -s tests -p 'test_*.py'
.venv/bin/python -m unittest discover -s word-integration -p 'test_*.py'
node --test tests/*.test.cjs chrome-extension/tests/*.test.mjs zotero-plugin/tests/*.test.cjs
```

The JavaScript checks need Node.js. The native Office panel uses the macOS developer tools. See the integration guides for installation and platform details.
