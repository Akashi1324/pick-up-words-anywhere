/* Local-only Zotero 10 bridge. No dictionary or document text leaves localhost. */
"use strict";

const NOTEBOOK_APPLICATION_ID = "pick-up-words-anywhere";
const NOTEBOOK_PLUGIN_ID = "pick-up-words-anywhere@addons.local";
var notebookBridge = null;

class VocabularyNotebookBridge {
  constructor(config) {
    if (!config || !Number.isInteger(config.port) || config.port < 1 || config.port > 65535
        || typeof config.root !== "string" || !config.root.startsWith("/")
        || /[\r\n\0]/.test(config.root)
        || config.origin !== `http://127.0.0.1:${config.port}`
        || (config.notebookRoot !== undefined && (typeof config.notebookRoot !== "string"
          || !config.notebookRoot.startsWith("/") || /[\r\n\0]/.test(config.notebookRoot)))) {
      throw new Error("Invalid notebook configuration. Rebuild the add-on in your project folder.");
    }
    this.config = Object.freeze({ ...config });
    this.alive = true;
    this.records = new Map();
    this.servicePromise = null;
    this.ownedProcess = null;
    this.requestNumber = 0;
    this.readerNumber = 0;
    this.notifierID = null;
    this.injectedButtons = new Set();
    this.selectionHandler = event => this.addSelectionButton(event);
    this.toolbarHandler = event => this.addToolbarButton(event);
  }

  start() {
    Zotero.Reader.registerEventListener("renderTextSelectionPopup", this.selectionHandler, NOTEBOOK_PLUGIN_ID);
    Zotero.Reader.registerEventListener("renderToolbar", this.toolbarHandler, NOTEBOOK_PLUGIN_ID);
    this.notifierID = Zotero.Notifier.registerObserver({
      notify: (event, type, ids) => {
        if (event !== "close" || type !== "tab") return;
        const closed = new Set(ids.map(String));
        for (const record of this.records.values()) {
          if (record.reader.tabID && closed.has(String(record.reader.tabID))) this.closeRecord(record);
        }
      }
    }, ["tab"], "pick-up-words-anywhere");
  }

  addSelectionButton({ reader, doc, params, append }) {
    const word = String(params?.annotation?.text || "").replace(/\s+/g, " ").trim();
    // Match the server's English-word/phrase boundary without altering a word's meaning.
    if (!word || word.length > 120 || !/^[A-Za-z][A-Za-z0-9 '\-’.()]*$/.test(word)) return;
    this.addButton({ reader, doc, append }, "Look up and save the selected word", () => this.lookup(reader, word));
  }

  addToolbarButton(event) {
    this.addButton(event, "Browse your notebook", () => this.openManual(event.reader));
  }

  addButton({ reader, doc, append }, title, action) {
    if (!this.alive) return;
    const button = doc.createElement("button");
    button.type = "button";
    button.className = "toolbar-button pick-up-words-anywhere";
    button.setAttribute("style", "width:auto;min-width:max-content;white-space:nowrap;padding:0 6px;");
    button.textContent = "Notebook";
    button.title = title;
    button.setAttribute("data-tabstop", "1");
    button.addEventListener("click", async event => {
      event.preventDefault();
      event.stopPropagation();
      if (button.disabled || !this.alive) return;
      button.disabled = true;
      try { await action(); }
      catch (error) { this.showError(reader, error); }
      finally { try { button.disabled = false; } catch (_) {} }
    });
    // Selection popups are short lived; do not retain their detached DOM indefinitely.
    for (const old of this.injectedButtons) {
      try { if (!old.isConnected) this.injectedButtons.delete(old); }
      catch (_) { this.injectedButtons.delete(old); }
    }
    this.injectedButtons.add(button);
    append(button);
  }

  showError(reader, error) {
    if (!this.alive || error?.cancelled) return;
    Zotero.logError(error);
    Services.prompt.alert(reader?._window || null, "Pick Up Words Anywhere", error?.message || String(error));
  }

  assertAlive(record) {
    if (!this.alive || record?.closed) {
      const error = new Error("The reader was closed or the add-on was disabled.");
      error.cancelled = true;
      throw error;
    }
  }

  recordFor(reader) {
    this.assertAlive();
    let record = this.records.get(reader);
    if (record) return record;
    record = { reader, identity: ++this.readerNumber, viewer: null, closed: false, queue: Promise.resolve(), readerWindow: reader._window };
    record.ownerUnload = event => {
      if (event.target === record.readerWindow?.document) this.closeRecord(record);
    };
    record.readerWindow?.addEventListener("unload", record.ownerUnload);
    this.records.set(reader, record);
    return record;
  }

  enqueue(reader, operation) {
    const record = this.recordFor(reader);
    const next = record.queue.catch(() => {}).then(async () => {
      this.assertAlive(record);
      return operation(record);
    });
    record.queue = next;
    return next;
  }

  openManual(reader) {
    return this.enqueue(reader, async record => {
      await this.ensureService();
      this.assertAlive(record);
      await this.showViewer(record, this.config.origin + "/#reader="
        + encodeURIComponent(reader.tabID || `window-${record.identity}`));
    });
  }

  lookup(reader, word) {
    return this.enqueue(reader, async record => {
      const status = await this.ensureService();
      this.assertAlive(record);
      let response;
      try {
        response = await Zotero.HTTP.request("POST", this.config.origin + "/api/lookup", {
          responseType: "json", timeout: 30000,
          errorDelayMax: 0, noRetryOnThrottle: true, followRedirects: false,
          headers: { "Content-Type": "application/json", "X-CSRF-Token": status.csrf_token },
          body: JSON.stringify({ word, lookup_source: "zotero" })
        });
      }
      catch (error) {
        // Never retry a mutation automatically: the response may have been lost after commit.
        const detail = this.errorResponse(error);
        throw new Error(detail || "The lookup may already be saved. Check the notebook before repeating it.");
      }
      const data = this.responseJSON(response);
      const entry = data?.entry;
      if (!Number.isSafeInteger(entry?.id) || entry.id < 1 || !/^\d{4}-\d{2}-\d{2}$/.test(entry.date)) {
        throw new Error("The lookup returned an invalid entry. Check the notebook before repeating it.");
      }
      this.assertAlive(record);
      const params = new URLSearchParams({
        entry: String(entry.id), date: entry.date,
        request: `${Date.now().toString(36)}-${++this.requestNumber}`
      });
      await this.showViewer(record, this.config.origin + "/#" + params.toString());
      if (entry.archive_warning) Services.prompt.alert(record.readerWindow || null, "Pick Up Words Anywhere", entry.archive_warning);
    });
  }

  responseJSON(response) {
    return typeof response.response === "string" ? JSON.parse(response.response) : response.response;
  }

  errorResponse(error) {
    try {
      const response = error.xmlhttp || error.xhr;
      const body = response?.response;
      const data = typeof body === "string" ? JSON.parse(body) : body;
      return typeof data?.error === "string" ? data.error : "";
    }
    catch (_) { return ""; }
  }

  async probe() {
    this.assertAlive();
    let response;
    try {
      response = await Zotero.HTTP.request("GET", this.config.origin + "/api/status", {
        responseType: "json", timeout: 1500,
        errorDelayMax: 0, noRetryOnThrottle: true, followRedirects: false
      });
    }
    catch (error) {
      if (error.status > 0 || error.xmlhttp?.status > 0) {
        throw new Error("The local port returned an unexpected response. Check which program is listening on that port.");
      }
      return null;
    }
    let status;
    try { status = this.responseJSON(response); }
    catch (_) { throw new Error("The local port returned unrecognized data."); }
    if (status?.application_id !== NOTEBOOK_APPLICATION_ID || status.api_version !== 1
        || typeof status.csrf_token !== "string" || !status.csrf_token) {
      throw new Error("The local port is running an incompatible service.");
    }
    if (status.error) throw new Error("The local dictionary could not start: " + status.error);
    return status;
  }

  ensureService() {
    this.assertAlive();
    if (!this.servicePromise) {
      this.servicePromise = this.prepareService().finally(() => { this.servicePromise = null; });
    }
    return this.servicePromise;
  }

  async prepareService() {
    let status = await this.probe();
    if (!status && !this.ownedProcess) await this.spawnService();
    const connectDeadline = Date.now() + 10000;
    while (!status && Date.now() < connectDeadline) {
      await this.pause(250);
      status = await this.probe();
    }
    if (!status) throw new Error("The notebook did not start within 10 seconds. Check the project path or start the notebook manually.");
    const indexDeadline = Date.now() + 20000;
    while (!status.ready && Date.now() < indexDeadline) {
      await this.pause(300);
      status = await this.probe();
      if (!status) throw new Error("The notebook stopped. Check its terminal for details.");
    }
    if (!status.ready) throw new Error("The dictionary is still indexing. Try again after it is ready.");
    return status;
  }

  async spawnService() {
    this.assertAlive();
    const { Subprocess } = ChromeUtils.importESModule("resource://gre/modules/Subprocess.sys.mjs");
    const root = this.config.root.replace(/\/$/, "");
    const args = [root + "/server.py", "--port", String(this.config.port), "--parent-pid", String(Services.appinfo.processID)];
    if (this.config.notebookRoot) args.push("--notebook-root", this.config.notebookRoot);
    const proc = await Subprocess.call({
      command: root + "/.venv/bin/python",
      arguments: args,
      workdir: root,
      stderr: "stdout"
    });
    this.ownedProcess = proc;
    if (!this.alive) {
      await proc.kill();
      this.ownedProcess = null;
      this.assertAlive();
    }
    // Pipes must be drained while the long-lived server runs. No log content is uploaded.
    (async () => {
      try { while (await proc.stdout.readString()) {} }
      catch (_) {}
    })();
    try { await proc.stdin.close(); } catch (_) {}
    proc.wait().then(() => {
      if (this.ownedProcess === proc) this.ownedProcess = null;
    }, error => Zotero.logError(error));
  }

  pause(ms) {
    return new Promise(resolve => setTimeout(resolve, ms));
  }

  async showViewer(record, uri) {
    this.assertAlive(record);
    let viewer = record.viewer;
    if (!viewer || viewer.closed) {
      viewer = Zotero.openInViewer(uri, { allowJavaScript: true });
      record.viewer = viewer;
      const viewerUnload = event => {
        if (event.target !== viewer.document) return;
        // openWindow first unloads about:blank; that is not a window close.
        setTimeout(() => {
          if (!viewer.closed) return;
          viewer.removeEventListener("unload", viewerUnload);
          if (record.viewer === viewer) record.viewer = null;
        }, 0);
      };
      viewer.addEventListener("unload", viewerUnload);
      await this.waitForViewer(viewer);
      // Let basicViewer.xhtml's onload=sizeToContent finish before resizing.
      await this.pause(0);
      this.assertAlive(record);
      if (viewer.closed) {
        const error = new Error("The notebook window was closed."); error.cancelled = true; throw error;
      }
      const root = viewer.document.documentElement;
      root.style.minWidth = "360px";
      root.style.minHeight = "300px";
      root.getBoundingClientRect(); // Flush XUL's original 1000px minimum width.
      viewer.resizeTo(540, 790);
    }
    else {
      await this.waitForViewer(viewer);
      this.assertAlive(record);
      viewer.loadURI(Services.io.newURI(uri), { allowJavaScript: true });
    }
    viewer.focus();
  }

  waitForViewer(viewer) {
    return new Promise((resolve, reject) => {
      const deadline = Date.now() + 10000;
      const check = () => {
        if (viewer.closed) {
          const error = new Error("The notebook window was closed."); error.cancelled = true; reject(error); return;
        }
        // basicViewer.js may initialize browser after our load callback would run.
        // A completed document also permits DOM lookup across the window wrapper.
        const ready = typeof viewer.loadURI === "function" && (viewer.browser
          || (viewer.document?.readyState === "complete" && viewer.document.querySelector?.("browser")));
        if (ready) { resolve(); return; }
        if (Date.now() >= deadline) {
          reject(new Error("The notebook window timed out. Open Notebook in the toolbar to check your entries before repeating the lookup.")); return;
        }
        setTimeout(check, 25);
      };
      check();
    });
  }

  closeRecord(record) {
    if (record.closed) return;
    record.closed = true;
    record.readerWindow?.removeEventListener("unload", record.ownerUnload);
    try { if (record.viewer && !record.viewer.closed) record.viewer.close(); } catch (_) {}
    record.viewer = null;
    this.records.delete(record.reader);
  }

  async stop() {
    if (!this.alive) return;
    this.alive = false;
    Zotero.Reader.unregisterEventListener("renderTextSelectionPopup", this.selectionHandler);
    Zotero.Reader.unregisterEventListener("renderToolbar", this.toolbarHandler);
    if (this.notifierID) Zotero.Notifier.unregisterObserver(this.notifierID);
    for (const record of this.records.values()) this.closeRecord(record);
    for (const button of this.injectedButtons) { try { button.remove(); } catch (_) {} }
    this.injectedButtons.clear();
    const proc = this.ownedProcess;
    this.ownedProcess = null;
    if (proc) { try { await proc.kill(); } catch (error) { Zotero.logError(error); } }
  }
}

async function startup({ rootURI }) {
  const scope = {};
  Services.scriptloader.loadSubScript(rootURI + "config.js", scope);
  notebookBridge = new VocabularyNotebookBridge(scope.VocabularyNotebookConfig);
  notebookBridge.start();
}

async function shutdown() {
  const bridge = notebookBridge;
  notebookBridge = null;
  if (bridge) await bridge.stop();
}

function install() {}
function uninstall() {}
