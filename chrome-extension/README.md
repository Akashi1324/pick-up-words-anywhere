# Chrome extension

Open `chrome://extensions`, turn on **Developer mode**, choose **Load unpacked**, and select this `chrome-extension` folder. To update after pulling changes, click **Reload** on the extension card.

Start Pick Up Words Anywhere following the [project setup](../README.md). Highlight an English or Japanese word on a page, right-click, and choose **Save to Pick Up Words Anywhere**. You can also pin the extension to the toolbar and type a word or phrase, up to 120 characters. **Open notebook** browses saved entries without recording a lookup.

Only the selected text or the word you enter goes to the local server at `http://127.0.0.1:8774`. The extension checks the server identity and security token before sending a lookup. After an interrupted request, check the notebook before repeating it. If the extension saved an entry but could not open it, the help page offers a link to the saved result.

The manifest grants a selection context menu and loopback access. The bundled public key gives the unpacked extension a stable ID, `cafcjibdmoaoejpjkjofhfnkfhnmmije`, which the server accepts on the same computer.

Run the tests from the project root with `node --test chrome-extension/tests/extension.test.mjs`. They use simulated Chrome windows and a simulated local server.
