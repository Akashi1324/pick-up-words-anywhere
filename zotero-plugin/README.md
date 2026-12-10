# Zotero reader add-on

This add-on provides a **Notebook** button in the Zotero 10.0.x reader. Clicking it on a highlighted English word or phrase looks it up, saves it once, and opens the entry. The toolbar button browses saved entries. Each reader reuses its own result window.

## Build and install on macOS

1. Complete the [notebook setup](../README.md), including the project’s `.venv` and English dictionaries.
2. From the project folder, run `python3 zotero-plugin/build_plugin.py`.
3. Open Zotero’s **Tools → Plugins**. In the gear menu, choose **Install Plugin From File** and select `zotero-plugin/dist/pick-up-words-anywhere-8774.xpi`.

Build the package on the computer where you will use it. It contains the absolute path of your local notebook installation so Zotero can start the Python service when needed. A custom `--notebook-root` embeds that private archive path as well. Keep the XPI local and rebuild it after moving the project. When the add-on stops, it closes only a server it started itself.

For a separate test instance, use `--port`, `--root`, `--notebook-root`, and `--output` to select the local paths and port. The default port is 8774. The add-on sends only the selected word and its source to the local notebook. An interrupted lookup may already have been saved, so open the notebook before repeating it.

Run the bridge tests from the project root with `node --test zotero-plugin/tests/bridge.test.cjs`. They simulate the Zotero reader, HTTP responses and process lifecycle.
