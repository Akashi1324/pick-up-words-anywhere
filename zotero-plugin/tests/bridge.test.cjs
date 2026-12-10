"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const source = fs.readFileSync(path.join(__dirname, "../source/bootstrap.js"), "utf8");

class Events {
  constructor() { this.listeners = new Map(); }
  addEventListener(type, listener) {
    if (!this.listeners.has(type)) this.listeners.set(type, new Set());
    this.listeners.get(type).add(listener);
  }
  removeEventListener(type, listener) { this.listeners.get(type)?.delete(listener); }
  emit(type, values = {}) {
    for (const handler of [...(this.listeners.get(type) || [])]) {
      handler({ type, target: this.document || this, preventDefault() {}, stopPropagation() {}, ...values });
    }
  }
}

function fixture(config = {}, clock = {}) {
  const calls = [], viewers = [], listeners = [], alerts = [], errors = [], subprocesses = [];
  const status = { application_id: "pick-up-words-anywhere", api_version: 1, ready: true, csrf_token: "token" };
  let responder = async (method, url) => ({ response: method === "GET" ? status : { entry: { id: 7, date: "2000-01-02" } } });
  let observer, spawnCount = 0, killCount = 0, closeStdin = 0;
  const context = vm.createContext({
    console, URLSearchParams,
    setTimeout: clock.setTimeout || setTimeout,
    clearTimeout: clock.clearTimeout || clearTimeout,
    Date: clock.Date || Date,
    Services: {
      appinfo: { processID: 1234 },
      io: { newURI: uri => ({ spec: uri }) },
      prompt: { alert: (_window, _title, message) => alerts.push(message) }
    },
    Zotero: {
      logError: error => errors.push(error),
      Reader: {
        registerEventListener: (type, handler, id) => listeners.push({ type, handler, id }),
        unregisterEventListener: (type, handler) => {
          const index = listeners.findIndex(x => x.type === type && x.handler === handler);
          if (index >= 0) listeners.splice(index, 1);
        }
      },
      Notifier: {
        registerObserver: value => { observer = value; return "observer-id"; },
        unregisterObserver: () => { observer = null; }
      },
      HTTP: { request: async (method, url, options) => {
        calls.push({ method, url, options }); return responder(method, url, options);
      } },
      openInViewer: uri => {
        const viewer = new Events();
        viewer.closed = false;
        viewer.sizing = [];
        viewer.document = { documentElement: { style: {}, getBoundingClientRect: () => { viewer.sizing.push("layout"); return {}; } } };
        viewer.browser = {};
        viewer.urls = [uri];
        viewer.focus = () => {};
        viewer.resizeTo = (width, height) => viewer.sizing.push([width, height]);
        viewer.loadURI = value => viewer.urls.push(value.spec);
        viewer.close = () => { viewer.closed = true; viewer.emit("unload"); };
        viewers.push(viewer);
        return viewer;
      }
    },
    ChromeUtils: { importESModule: () => ({ Subprocess: { call: async options => {
      spawnCount++;
      let resolveWait;
      const completion = new Promise(resolve => { resolveWait = resolve; });
      const proc = {
        stdout: { readString: async () => "" },
        stdin: { close: async () => { closeStdin++; } },
        wait: () => completion,
        kill: async () => { killCount++; resolveWait({ exitCode: 0 }); }
      };
      subprocesses.push({ options, proc });
      return proc;
    } } }) }
  });
  vm.runInContext(source + "\nglobalThis.Bridge = VocabularyNotebookBridge;", context);
  const bridge = new context.Bridge({ root: "/fixture/portable test project", port: 8877, origin: "http://127.0.0.1:8877", ...config });
  const owner = new Events(); owner.document = {};
  const reader = { tabID: "tab-1", itemID: 123, _window: owner };
  const doc = { createElement: () => {
    const button = new Events();
    button.setAttribute = () => {};
    button.isConnected = true;
    button.remove = () => { button.isConnected = false; };
    return button;
  } };
  return {
    bridge, reader, owner, doc, calls, viewers, listeners, alerts, errors, status, subprocesses,
    setResponder: fn => { responder = fn; },
    notify: (...args) => observer.notify(...args),
    get spawnCount() { return spawnCount; },
    get killCount() { return killCount; },
    get closeStdin() { return closeStdin; }
  };
}

test("rendering a popup does not query; one click queries once and reuses the reader window", async () => {
  const f = fixture(); f.bridge.start();
  let button;
  f.bridge.addSelectionButton({ reader: f.reader, doc: f.doc, params: { annotation: { text: " lantern " } }, append: value => { button = value; } });
  assert.equal(f.calls.length, 0);
  button.emit("click"); button.emit("click");
  await f.bridge.records.get(f.reader).queue;
  assert.equal(f.calls.filter(c => c.method === "POST").length, 1);
  assert.deepEqual(JSON.parse(f.calls.find(c => c.method === "POST").options.body), { word: "lantern", lookup_source: "zotero" });
  assert.equal(f.calls.find(c => c.method === "POST").options.headers["X-CSRF-Token"], "token");
  for (const { options } of f.calls) {
    assert.equal(options.errorDelayMax, 0);
    assert.equal(options.noRetryOnThrottle, true);
    assert.equal(options.followRedirects, false);
  }
  assert.match(f.viewers[0].urls[0], /#entry=7&date=2000-01-02&request=/);
  await f.bridge.lookup(f.reader, "bank");
  assert.equal(f.viewers.length, 1);
  assert.equal(f.viewers[0].urls.length, 2);
  assert.notEqual(f.viewers[0].urls[0], f.viewers[0].urls[1]);
  assert.deepEqual(f.viewers[0].sizing, ["layout", [540, 790]]);
  await f.bridge.stop();
});

test("manual opening does not query; closing one tab leaves the other reader open", async () => {
  const f = fixture(); f.bridge.start();
  const other = { ...f.reader, tabID: "tab-2" };
  await f.bridge.openManual(f.reader); await f.bridge.openManual(other);
  assert.equal(f.calls.filter(c => c.method === "POST").length, 0);
  assert.equal(f.spawnCount, 0);
  f.notify("close", "tab", ["tab-1"]);
  assert.equal(f.viewers[0].closed, true);
  assert.equal(f.viewers[1].closed, false);
  await f.bridge.stop();
  assert.equal(f.viewers[1].closed, true);
  assert.equal(f.listeners.length, 0);
  assert.equal(f.killCount, 0);
});

test("standalone owner unload closes its viewer; same-file standalone readers have distinct URLs", async () => {
  const f = fixture(); f.bridge.start();
  delete f.reader.tabID;
  const otherOwner = new Events(); otherOwner.document = {};
  const other = { itemID: f.reader.itemID, _window: otherOwner };
  await f.bridge.openManual(f.reader); await f.bridge.openManual(other);
  assert.notEqual(f.viewers[0].urls[0], f.viewers[1].urls[0]);
  f.owner.emit("unload");
  assert.equal(f.viewers[0].closed, true);
  assert.equal(f.viewers[1].closed, false);
  await f.bridge.stop();
});

test("startup is shared and fixed arguments have no shell; only owned process is killed", async () => {
  const f = fixture();
  f.bridge.pause = async () => {};
  f.setResponder(async () => {
    if (!f.spawnCount) throw Object.assign(new Error("connection refused"), { status: 0 });
    return { response: f.status };
  });
  const first = f.bridge.ensureService(), second = f.bridge.ensureService();
  assert.equal(first, second);
  await Promise.all([first, second]);
  assert.equal(f.spawnCount, 1);
  const options = f.subprocesses[0].options;
  assert.equal(options.command, "/fixture/portable test project/.venv/bin/python");
  assert.deepEqual(Array.from(options.arguments), ["/fixture/portable test project/server.py", "--port", "8877", "--parent-pid", "1234"]);
  assert.equal(options.workdir, "/fixture/portable test project");
  assert.equal(f.closeStdin, 1);
  await f.bridge.stop();
  assert.equal(f.killCount, 1);
});

test("identity mismatch prevents queries and process creation", async () => {
  const f = fixture();
  f.status.application_id = "different-service";
  await assert.rejects(f.bridge.lookup(f.reader, "lantern"), /incompatible/);
  assert.equal(f.calls.filter(c => c.method === "POST").length, 0);
  assert.equal(f.spawnCount, 0);
  await f.bridge.stop();
});

test("a lost POST response is not retried or treated as proof that nothing was saved", async () => {
  const f = fixture();
  f.setResponder(async method => {
    if (method === "POST") throw new Error("response lost");
    return { response: f.status };
  });
  await assert.rejects(f.bridge.lookup(f.reader, "lantern"), /Check the notebook/);
  assert.equal(f.calls.filter(c => c.method === "POST").length, 1);
  assert.equal(f.viewers.length, 0);
  await f.bridge.stop();
});

test("closed reader during server preparation prevents mutation", async () => {
  const f = fixture(); f.bridge.start();
  let release, markEntered;
  const entered = new Promise(resolve => { markEntered = resolve; });
  f.setResponder(async () => {
    const pending = new Promise(resolve => { release = resolve; });
    markEntered(); await pending; return { response: f.status };
  });
  const work = f.bridge.lookup(f.reader, "lantern");
  const rejected = assert.rejects(work, /reader was closed/);
  await entered;
  f.notify("close", "tab", ["tab-1"]);
  release();
  await rejected;
  assert.equal(f.calls.filter(c => c.method === "POST").length, 0);
  await f.bridge.stop();
});

test("child-document unload neither closes owner companion nor loses viewer reuse", async () => {
  const f = fixture(); f.bridge.start();
  await f.bridge.openManual(f.reader);
  f.owner.emit("unload", { target: {} });
  f.viewers[0].emit("unload", { target: {} });
  assert.equal(f.viewers[0].closed, false);
  await f.bridge.openManual(f.reader);
  assert.equal(f.viewers.length, 1);
  await f.bridge.stop();
});

test("initial about:blank unload retains the viewer; only a confirmed close clears it", async () => {
  const f = fixture(); f.bridge.start();
  const wait = f.bridge.waitForViewer.bind(f.bridge);
  let first = true;
  f.bridge.waitForViewer = viewer => {
    if (first) { first = false; viewer.emit("unload"); }
    return wait(viewer);
  };
  await f.bridge.openManual(f.reader);
  const viewer = f.viewers[0];
  assert.equal(f.bridge.records.get(f.reader).viewer, viewer);
  await f.bridge.openManual(f.reader);
  assert.equal(f.viewers.length, 1);
  viewer.emit("unload");
  viewer.closed = true; // Gecko can set closed after the unload listener returns.
  await new Promise(resolve => setTimeout(resolve, 0));
  assert.equal(f.bridge.records.get(f.reader).viewer, null);
  assert.equal(viewer.listeners.get("unload").size, 0);
  await f.bridge.openManual(f.reader);
  assert.equal(f.viewers.length, 2);
  await f.bridge.stop();
});

function fakeClock() {
  let now = 0, sequence = 0;
  const timers = new Map();
  return {
    Date: class extends Date { static now() { return now; } },
    setTimeout(callback, delay) { const id = ++sequence; timers.set(id, { callback, at: now + delay }); return id; },
    clearTimeout(id) { timers.delete(id); },
    advance(ms) {
      const end = now + ms;
      for (;;) {
        const next = [...timers].sort((a, b) => a[1].at - b[1].at)[0];
        if (!next || next[1].at > end) break;
        timers.delete(next[0]); now = next[1].at; next[1].callback();
      }
      now = end;
    },
    get pending() { return timers.size; }
  };
}

test("viewer readiness polling survives early load and about:blank unload; actual close rejects", async () => {
  const clock = fakeClock(), f = fixture({}, clock);
  const viewer = new Events(); viewer.document = {}; viewer.closed = false;
  let settled = false;
  const ready = f.bridge.waitForViewer(viewer).then(() => { settled = true; });
  viewer.emit("load"); // Our old callback ran before basicViewer assigned browser.
  viewer.emit("unload");
  clock.advance(25); await Promise.resolve();
  assert.equal(settled, false);
  viewer.document = {}; viewer.browser = {}; viewer.loadURI = () => {};
  clock.advance(24); await Promise.resolve();
  assert.equal(settled, false);
  clock.advance(1); // No second load event is necessary.
  await ready;
  assert.equal(settled, true);
  assert.equal(clock.pending, 0);
  const closing = new Events(); closing.document = {}; closing.closed = false;
  const rejected = assert.rejects(f.bridge.waitForViewer(closing), error => error.cancelled === true);
  closing.emit("unload"); closing.closed = true;
  clock.advance(25);
  await rejected;
  assert.equal(clock.pending, 0);
  await f.bridge.stop();
});

test("viewer DOM fallback requires callable loadURI and complete document; timeout stops at ten seconds", async () => {
  const clock = fakeClock(), f = fixture({}, clock);
  const viewer = { closed: false, document: { readyState: "loading", querySelector: () => ({}) } };
  let settled = false;
  const ready = f.bridge.waitForViewer(viewer).then(() => { settled = true; });
  clock.advance(25); await Promise.resolve(); assert.equal(settled, false);
  viewer.loadURI = () => {};
  clock.advance(25); await Promise.resolve(); assert.equal(settled, false);
  viewer.document.readyState = "complete"; clock.advance(25);
  await ready; assert.equal(clock.pending, 0);
  const pending = f.bridge.waitForViewer({ closed: false, document: {} });
  let timedOut = false;
  pending.catch(() => { timedOut = true; });
  const rejected = assert.rejects(pending, /window timed out.*before repeating/);
  clock.advance(9999); await Promise.resolve(); assert.equal(timedOut, false);
  clock.advance(1); await rejected;
  assert.equal(timedOut, true); assert.equal(clock.pending, 0);
  await f.bridge.stop();
});

test("isolated notebook directory is passed only when explicitly configured", async () => {
  const f = fixture({ notebookRoot: "/fixture/isolated-notebook" });
  f.bridge.pause = async () => {};
  f.setResponder(async () => {
    if (!f.spawnCount) throw new Error("connection refused");
    return { response: f.status };
  });
  await f.bridge.ensureService();
  assert.deepEqual(Array.from(f.subprocesses[0].options.arguments).slice(-2), ["--notebook-root", "/fixture/isolated-notebook"]);
  await f.bridge.stop();
});

test("selection validation rejects paragraph/control input before lookup", async () => {
  const f = fixture();
  let count = 0;
  for (const text of ["", "漢字", "<script>", "a".repeat(121)]) {
    f.bridge.addSelectionButton({ reader: f.reader, doc: f.doc, params: { annotation: { text } }, append: () => count++ });
  }
  assert.equal(count, 0);
  assert.equal(f.calls.length, 0);
  await f.bridge.stop();
});
