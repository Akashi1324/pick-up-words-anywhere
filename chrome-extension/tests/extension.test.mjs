import test from "node:test";
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import fs from "node:fs";
import vm from "node:vm";
import { fileURLToPath } from "node:url";
import { normalizeWord, entryURL, validEntry, createWindowBridge, createLookupController, MENU_ID, INPUT_ERROR, APPLICATION_ID, API_VERSION, ORIGIN } from "../bridge.mjs";
const directory = fileURLToPath(new URL("..", import.meta.url));
const tick = () => new Promise(resolve => setImmediate(resolve));
const entry = { id: 7, date: "2000-01-03" };
const status = () => ({ application_id: APPLICATION_ID, api_version: API_VERSION, ready: true, csrf_token: "fixture_csrf_token_0123456789" });
function event() { const listeners = []; return { listeners, addListener(fn) { listeners.push(fn); }, fire(...args) { return listeners.map(fn => fn(...args)); } }; }
function apiFixture() {
  let sequence = 10, failCreate = false;
  const windows = new Map(), calls = [];
  const api = {
    windows: {
      async create(options) { calls.push({ method: "windows.create", options }); if (failCreate) { failCreate = false; throw new Error("fixture create failure"); } const win = { id: ++sequence, type: options.type, tabs: [{ id: sequence + 100 }] }; windows.set(win.id, win); return win; },
      async get(id, options) { calls.push({ method: "windows.get", id, options }); if (!windows.has(id)) throw new Error("closed"); return windows.get(id); },
      async update(id, options) { calls.push({ method: "windows.update", id, options }); if (!windows.has(id)) throw new Error("closed"); return windows.get(id); },
      onRemoved: event()
    },
    tabs: {
      async update(id, options) { calls.push({ method: "tabs.update", id, options }); assert.ok([...windows.values()].some(win => win.tabs.some(tab => tab.id === id))); return { id }; },
      async create(options) { calls.push({ method: "tabs.create", options }); return { id: ++sequence }; },
      onRemoved: event(), onDetached: event()
    },
    runtime: { id: "fixture-extension", getURL: path => `chrome-extension://fixture-extension/${path}`, onInstalled: event(), onStartup: event(), onMessage: event() },
    contextMenus: { onClicked: event(), removeAll(callback) { calls.push({ method: "contextMenus.removeAll" }); callback(); }, create(options, callback) { calls.push({ method: "contextMenus.create", options }); callback(); } },
    action: Object.fromEntries(["setBadgeText", "setBadgeBackgroundColor", "setTitle"].map(method => [method, options => { calls.push({ method: `action.${method}`, options }); return Promise.resolve(); }]))
  };
  return { api, calls, windows, failNextCreate() { failCreate = true; } };
}
function networkFixture() {
  const calls = []; let currentStatus = status(), responder = () => ({ entry });
  return {
    calls,
    setStatus(value) { currentStatus = value; },
    setLookup(fn) { responder = fn; },
    async fetcher(url, options) {
      calls.push({ url, options }); assert.ok([`${ORIGIN}/api/status`, `${ORIGIN}/api/lookup`].includes(url));
      const data = url.endsWith("/status") ? currentStatus : await responder(options);
      if (data instanceof Error) throw data;
      if (data?.rawResponse) return data.rawResponse;
      return { ok: true, status: 200, url, redirected: false, json: async () => data };
    }
  };
}
function fixture(options = {}) {
  const browser = apiFixture(), network = networkFixture();
  const controller = createLookupController(browser.api, { fetcher: network.fetcher, requestId: () => "fixture-nonce", ...options });
  return { ...browser, network, controller };
}
const posts = network => network.calls.filter(call => call.options.method === "POST");
const navigations = fixture => fixture.calls.filter(call => ["windows.create", "tabs.update"].includes(call.method));

test("input boundary preserves words but rejects controls, URL delimiters and unbounded selections", () => {
  for (const value of ["lantern", "fold over", "rock’n’roll", "well-being", "model2", "object (n.)", "U.S.", "水色", "ゆき", "バナナ", "2サイズ", "1/2カップ"]) assert.equal(normalizeWord(`  ${value}  `), value);
  assert.equal(normalizeWord("fold\u00a0  over"), "fold over"); assert.equal(normalizeWord("a".repeat(120)).length, 120);
  for (const value of [null, undefined, {}, 3, "", "a".repeat(121), "line\nline", "line\tline", "a\u0000b", "a\u2028b", "#lookup=word", "foo&request=evil", "https://example.com", "<script>", "単語。段落", "語\u200b", "1word"]) assert.throws(() => normalizeWord(value), /English or Japanese word or phrase/);
});

test("selected English text drops surrounding prose punctuation while preserving lookup periods", () => {
  const cases = [
    ["bluebirds", "bluebirds"], ["bluebirds,", "bluebirds"], ["bluebirds.", "bluebirds."],
    ["“bluebirds,”", "bluebirds"], ["（‘bluebirds’）！", "bluebirds"], ['"bluebirds"', "bluebirds"],
    ["(bluebirds).", "bluebirds."], ["‘blue\u00adbirds’.", "bluebirds."], ["(Mr.)", "Mr."],
    ["[a.m.]", "a.m."], ["object (n.)", "object (n.)"], ["rock’n’roll", "rock’n’roll"],
  ];
  for (const [raw, expected] of cases) {
    assert.equal(normalizeWord(raw), expected);
    assert.equal(normalizeWord(expected), expected);
  }
  for (const invalid of ["blue,birds", "blue\u200bbirds", "\u00adbluebirds", "bluebirds\u00ad",
    "foo\u00ad-bar", "blue\n birds", "blue\u2029birds", "“https://example.org”", "(www.example.org).",
    "mailto:", "(mailto:someone@example.org)", "（単語。）", "水\u00ad色", "水色、", "単語!"]) {
    assert.throws(() => normalizeWord(invalid), error => error.code === "invalid-input");
  }
});

test("selection menu submits the cleaned spelling exactly once to the local dictionary", async () => {
  for (const [raw, expected] of [["“(blue\u00adbirds),”", "bluebirds"], ["(bluebirds).", "bluebirds."]]) {
    const f = backgroundFixture();
    f.api.contextMenus.onClicked.fire({ menuItemId: MENU_ID, selectionText: raw });
    await tick(); await tick();
    assert.deepEqual(posts(f.network).map(call => JSON.parse(call.options.body)),
      [{ word: expected, lookup_source: "chrome", lang: "auto" }]);
  }
});

test("result URL only contains a validated record and nonce, never a lookup instruction", () => {
  const url = new URL(entryURL(entry, "fixture-request_123"));
  assert.equal(url.origin, ORIGIN); assert.equal(url.pathname, "/"); assert.equal(url.search, "");
  const params = new URLSearchParams(url.hash.slice(1));
  assert.equal(params.get("entry"), "7"); assert.equal(params.get("date"), entry.date); assert.equal(params.get("lookup"), null); assert.equal(params.get("lang"), "en"); assert.equal([...params].length, 4);
  for (const value of [{ id: 0, date: entry.date }, { id: 1.1, date: entry.date }, { id: Number.MAX_SAFE_INTEGER + 1, date: entry.date }, { id: 1, date: "2026-02-29" }, { id: 1, date: "0000-01-01" }, { id: 1, date: "2026-11-31" }]) assert.equal(validEntry(value), false);
  assert.equal(validEntry({ id: 1, date: "2024-02-29" }), true);
  assert.throws(() => entryURL(entry, "nonce&lookup=evil"), /ID/);
});

test("one explicit lookup validates status, sends CSRF once, then opens a GET-only result URL", async () => {
  const f = fixture(); const result = await f.controller.lookup("rock’n’roll mix (n.)");
  assert.equal(result.recorded, true); assert.equal(f.network.calls.length, 2); assert.equal(posts(f.network).length, 1);
  const post = posts(f.network)[0]; assert.equal(post.options.headers["X-CSRF-Token"], status().csrf_token); assert.deepEqual(JSON.parse(post.options.body), { word: "rock’n’roll mix (n.)", lookup_source: "chrome", lang: "auto" });
  for (const { options } of f.network.calls) { assert.equal(options.redirect, "error"); assert.equal(options.credentials, "omit"); assert.equal(options.cache, "no-store"); assert.equal(options.referrerPolicy, "no-referrer"); assert.ok(options.signal); }
  assert.equal(navigations(f).length, 1); assert.match(navigations(f)[0].options.url, /#entry=7&date=2000-01-03&lang=en&request=/);
  assert.equal(navigations(f)[0].options.type, "popup"); assert.equal(navigations(f)[0].options.width, 540); assert.equal(navigations(f)[0].options.height, 790);
});

test("Japanese selections use Japanese readiness and open their own language archive", async () => {
  const f = fixture();
  f.network.setStatus({ ...status(), ready: false, languages: { ja: { ready: true }, en: { ready: false } } });
  f.network.setLookup(() => ({ entry: { ...entry, lang: "ja" } }));
  const result = await f.controller.lookup("ﾊﾞﾅﾅ");
  assert.equal(result.entry.lang, "ja");
  assert.deepEqual(JSON.parse(posts(f.network)[0].options.body), { word: "バナナ", lookup_source: "chrome", lang: "auto" });
  assert.match(navigations(f)[0].options.url, /&lang=ja&/);
  const cold = fixture();
  cold.network.setStatus({ ...status(), languages: { ja: { ready: false } } });
  cold.network.setLookup(() => ({ entry: { ...entry, lang: "ja" } }));
  const delayed = cold.controller.lookup("水色");
  await tick();
  assert.equal(posts(cold.network).length, 0);
  cold.network.setStatus({ ...status(), languages: { ja: { ready: true } } });
  await delayed;
  assert.equal(posts(cold.network).length, 1);
  const old = fixture();
  await assert.rejects(old.controller.lookup("水色"), error => error.code === "not-ready");
  assert.equal(posts(old.network).length, 0);
});

test("invalid application, API, readiness and token responses prevent POST entirely", async () => {
  for (const invalid of [{ ...status(), application_id: "other-app" }, { ...status(), api_version: 2 }, { ...status(), api_version: "1" }, { ...status(), ready: false }, { ...status(), ready: "true" }, { ...status(), csrf_token: "" }, { ...status(), csrf_token: "token\r\ninjection" }, null]) {
    const f = fixture(); f.network.setStatus(invalid); await assert.rejects(f.controller.lookup("word")); assert.equal(posts(f.network).length, 0); assert.equal(navigations(f).length, 0);
  }
  const f = fixture(); f.network.setStatus(new Error("connection refused")); await assert.rejects(f.controller.lookup("word"), error => error.code === "service-unavailable"); assert.equal(posts(f.network).length, 0);
});

test("in-flight and rapid duplicate clicks share one mutation; a later explicit lookup can count again", async () => {
  let now = 100, release; const gate = new Promise(resolve => { release = resolve; }); const f = fixture({ now: () => now });
  f.network.setLookup(async () => { await gate; return { entry }; });
  const one = f.controller.lookup("word"), two = f.controller.lookup(" word "); assert.equal(one, two); await tick(); assert.equal(posts(f.network).length, 1);
  release(); await one; assert.equal((await f.controller.lookup("word")).duplicate, true); assert.equal(posts(f.network).length, 1);
  now += 1001; await f.controller.lookup("word"); assert.equal(posts(f.network).length, 2);
});

test("case-distinct us and US remain separate requests and result cards within the cooldown", async () => {
  const f = fixture();
  f.network.setLookup(options => ({ entry: { ...entry, id: JSON.parse(options.body).word === "us" ? 7 : 8 } }));
  const lower = f.controller.lookup("us"), upper = f.controller.lookup("US");
  assert.notEqual(lower, upper);
  const results = await Promise.all([lower, upper]);
  assert.deepEqual(results.map(result => result.entry.id), [7, 8]);
  assert.deepEqual(posts(f.network).map(call => JSON.parse(call.options.body).word), ["us", "US"]);
  assert.equal(new URL(navigations(f).at(-1).options.url).hash.includes("entry=8"), true);
});

test("confirmed save plus failed window is recovered without another status request or POST", async () => {
  let now = 0; const f = fixture({ now: () => now }); f.failNextCreate();
  await assert.rejects(f.controller.lookup("word"), error => error.code === "display-failed" && error.recorded && validEntry(error.entry));
  assert.equal(posts(f.network).length, 1); now += 60000;
  const result = await f.controller.lookup("word"); assert.equal(result.recorded, true); assert.equal(result.duplicate, true);
  assert.equal(posts(f.network).length, 1); assert.equal(f.network.calls.length, 2); assert.equal(navigations(f).length, 2);
});

test("ambiguous POST results are never retried, even when the user repeats the word in this worker", async () => {
  const ambiguous = [new Error("response lost"), { rawResponse: { ok: false, status: 500, json: async () => ({ error: "after commit" }) } }, { rawResponse: { ok: true, status: 200, json: async () => { throw new Error("invalid JSON"); } } }, { entry: { id: 7, date: "2026-02-29" } }, { entry: { id: -1, date: entry.date } }];
  for (const response of ambiguous) {
    const f = fixture(); f.network.setLookup(() => response);
    await assert.rejects(f.controller.lookup("word"), error => error.code === "lookup-uncertain" && error.uncertain);
    await assert.rejects(f.controller.lookup("word"), error => error.code === "lookup-uncertain");
    assert.equal(posts(f.network).length, 1); assert.equal(navigations(f).length, 0);
    await f.controller.openNotebook(); assert.equal(posts(f.network).length, 1); assert.equal(navigations(f)[0].options.url, `${ORIGIN}/`);
  }
});

test("explicit 4xx rejection is not automatically retried but permits a later corrected user action", async () => {
  const f = fixture(); f.network.setLookup(() => ({ rawResponse: { ok: false, status: 404, json: async () => ({ error: "Missing fixture entry" }) } }));
  await assert.rejects(f.controller.lookup("word"), error => error.code === "lookup-rejected"); assert.equal(posts(f.network).length, 1);
  f.network.setLookup(() => ({ entry })); await f.controller.lookup("word"); assert.equal(posts(f.network).length, 2);
});

test("manual browse makes no network request; moving or closing the owned popup never navigates unrelated tabs", async () => {
  const f = fixture(); await f.controller.openNotebook(); assert.equal(f.network.calls.length, 0);
  const first = [...f.windows.values()][0]; first.tabs.push({ id: 999 }); await f.controller.lookup("one");
  assert.equal(f.calls.filter(call => call.method === "tabs.update").length, 0); assert.equal(f.calls.filter(call => call.method === "windows.create").length, 2);
  const second = [...f.windows.values()].at(-1); f.controller.forgetTab(second.tabs[0].id); await f.controller.lookup("two");
  assert.equal(f.calls.filter(call => call.method === "windows.create").length, 3);
  const third = [...f.windows.values()].at(-1); f.windows.delete(third.id); await f.controller.lookup("three");
  assert.equal(f.calls.filter(call => call.method === "windows.create").length, 4); assert.ok(f.windows.has(first.id));
});

function backgroundFixture() {
  const f = fixture(); const source = fs.readFileSync(`${directory}/background.js`, "utf8").replace(/^import[^\n]+\n/, "");
  vm.runInNewContext(source, { chrome: f.api, createLookupController: () => f.controller, normalizeWord, validEntry, MENU_ID, INPUT_ERROR, URLSearchParams, console });
  return f;
}

test("background uses selected text only on an explicit click and ignores other menu events", async () => {
  const f = backgroundFixture(); f.api.runtime.onInstalled.fire({ reason: "update" });
  const menu = f.calls.find(call => call.method === "contextMenus.create").options; assert.equal(menu.id, MENU_ID); assert.equal(JSON.stringify(menu.contexts), '["selection"]');
  assert.equal(f.network.calls.length, 0); f.api.contextMenus.onClicked.fire({ menuItemId: "other", selectionText: "ignore" }); await tick(); assert.equal(f.network.calls.length, 0);
  const info = { menuItemId: MENU_ID, selectionText: "fold over", get pageUrl() { throw new Error("Must not read page URL"); }, get frameUrl() { throw new Error("Must not read frame URL"); } };
  f.api.contextMenus.onClicked.fire(info); f.api.contextMenus.onClicked.fire(info); await tick(); await tick();
  assert.equal(posts(f.network).length, 1); assert.deepEqual(JSON.parse(posts(f.network)[0].options.body), { word: "fold over", lookup_source: "chrome", lang: "auto" });
});

test("only exact popup sender may request lookup; failures expose safe result links without embedding text", async () => {
  const f = backgroundFixture(), handler = f.api.runtime.onMessage.listeners[0]; let response;
  const sender = { id: f.api.runtime.id, url: f.api.runtime.getURL("popup.html") };
  for (const outsider of [{ ...sender, id: "other" }, { ...sender, url: "https://example.org" }, { ...sender, url: f.api.runtime.getURL("help.html") }]) assert.equal(handler({ type: "open-lookup", word: "word" }, outsider, value => { response = value; }), false);
  await tick(); assert.equal(f.network.calls.length, 0); assert.equal(response, undefined);
  assert.equal(handler({ type: "open-lookup", word: "word" }, sender, value => { response = value; }), true); await tick(); await tick(); assert.equal(response.ok, true); assert.equal(posts(f.network).length, 1);
  handler({ type: "open-lookup", word: null }, sender, value => { response = value; }); await tick(); assert.equal(response.ok, false); assert.equal(posts(f.network).length, 1);
  const failed = backgroundFixture(); failed.failNextCreate(); failed.api.contextMenus.onClicked.fire({ menuItemId: MENU_ID, selectionText: "word" }); await tick(); await tick();
  const help = failed.calls.find(call => call.method === "tabs.create"); const url = new URL(help.options.url); const params = new URLSearchParams(url.hash.slice(1));
  assert.equal(params.get("reason"), "display-failed"); assert.equal(params.get("entry"), "7"); assert.equal(params.get("date"), entry.date); assert.equal(params.has("word"), false); assert.equal(posts(failed.network).length, 1);
});

test("toolbar submits once, and an uncertain result disables lookup while keeping read-only browse available", async () => {
  const ids = new Map();
  for (const id of ["status", "word", "submit", "open-notebook", "lookup-form"]) ids.set(id, { value: "", disabled: false, textContent: "", classList: { toggle() {} }, events: {}, addEventListener(name, fn) { this.events[name] = fn; }, focus() {}, set innerHTML(_) { throw new Error("Unsafe HTML"); } });
  const messages = [], chrome = { runtime: { sendMessage(message, callback) { messages.push({ message, callback }); if (message.type === "status") callback({ ok: true, error: "" }); } } };
  vm.runInNewContext(fs.readFileSync(`${directory}/popup.js`, "utf8").replace(/^import[^\n]+\n/, ""), { chrome, document: { getElementById: id => ids.get(id) }, normalizeWord });
  assert.equal(messages.length, 1); const submit = () => ids.get("lookup-form").events.submit({ preventDefault() {} });
  ids.get("word").value = "word"; submit(); submit(); assert.equal(messages.length, 2);
  messages[1].callback({ ok: false, uncertain: true, error: "Check the notebook first" }); await tick(); submit(); assert.equal(messages.length, 2); assert.equal(ids.get("submit").disabled, true); assert.equal(ids.get("open-notebook").disabled, false);
  ids.get("open-notebook").events.click(); assert.equal(messages[2].message.type, "open-notebook"); messages[2].callback({ ok: true }); await tick();
  ids.get("word").value = "other word"; ids.get("word").events.input(); submit(); assert.equal(messages.length, 4); messages[3].callback({ ok: true, recorded: true }); await tick(); submit(); assert.equal(messages.length, 4);
});

test("manifest limits host permission and CSP to localhost:8774, with no injected script or external message API", () => {
  const manifest = JSON.parse(fs.readFileSync(`${directory}/manifest.json`, "utf8"));
  const digest = createHash("sha256").update(Buffer.from(manifest.key, "base64")).digest("hex").slice(0, 32);
  const extensionID = [...digest].map(nibble => String.fromCharCode(97 + parseInt(nibble, 16))).join("");
  assert.equal(extensionID, "cafcjibdmoaoejpjkjofhfnkfhnmmije");
  assert.equal(manifest.manifest_version, 3); assert.equal(manifest.version, "0.3.1"); assert.deepEqual(manifest.permissions, ["contextMenus"]); assert.deepEqual(manifest.host_permissions, ["http://127.0.0.1:8774/*"]);
  for (const key of ["optional_permissions", "content_scripts", "externally_connectable", "web_accessible_resources"]) assert.equal(manifest[key], undefined);
  assert.match(manifest.content_security_policy.extension_pages, /connect-src http:\/\/127\.0\.0\.1:8774;/);
  for (const file of ["background.js", "bridge.mjs", "popup.js", "help.js"]) assert.doesNotMatch(fs.readFileSync(`${directory}/${file}`, "utf8"), /XMLHttpRequest|nativeMessaging|executeScript|innerHTML\s*=|onMessageExternal/);
});
