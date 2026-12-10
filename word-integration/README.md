# Look up words in Microsoft Office on macOS

Install the macOS Command Line Tools (including Swift), Word or PowerPoint, and the [local notebook](../README.md). Create the project's Python environment in `.venv` first. Double-click **Install Office Services.command** in this folder or run it from Terminal. It compiles the window helper and installs a separate workflow for each app in `~/Library/Services`.

Highlight a single English or Japanese word or phrase. In the application menu, choose **Services → Look Up in Pick Up Words Anywhere (Word)** or **Services → Look Up in Pick Up Words Anywhere (PowerPoint)**. The service starts the local server if needed and opens the saved entry in a small window. To assign a shortcut, use **System Settings → Keyboard → Keyboard Shortcuts → Services**.

In PowerPoint, select characters within a text box. The service uses macOS Accessibility if already available, or asks PowerPoint for the highlighted range. macOS may ask whether the requesting app can control PowerPoint. Review that permission in **Privacy & Security → Automation**. If the highlight changes while you grant permission, repeat the selection. A whole text box supplied by the Services menu is never submitted as a substitute.

If you move the project, run the installer from the new folder to update the workflows' local paths. To uninstall, remove the two **Look Up in Pick Up Words Anywhere** workflows from `~/Library/Services`. For the automated checks, use `python3 -m unittest discover -s word-integration` from the project root. Native menus and window placement require a Mac with the target Office app installed.
