"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const source = fs.readFileSync(path.join(__dirname, "../static/app.js"), "utf8");
const html = fs.readFileSync(path.join(__dirname, "../static/index.html"), "utf8");
const tick = async () => { for (let i = 0; i < 5; i++) await new Promise(resolve => setImmediate(resolve)); };
const card = (id, word, date = "2024-03-12", count = 3) => ({ id, word, date, lookup_count: count, source: "oxford", senses: [], more_senses: [], specialist: [] });
function descendants(element) { return [element, ...element.children.flatMap(descendants)]; }
function find(element, tag, text) { const node = descendants(element).find(item => item.tagName === tag && (text === undefined || item.textContent === text)); assert.ok(node, `Missing ${tag} ${text}`); return node; }
function fixture(hash = "#entry=1&date=2024-03-12", languages = { en: { ready: true }, ja: { ready: true } }) {
  const ids = new Map(), handlers = new Map(), calls = [], pending = [], timers = new Map(), replacements = [];
  let sequence = 0;
  class Element {
    constructor(tag = "div") { this.tagName = tag; this.children = []; this.events = {}; this.attributes = {}; this.value = ""; this.hidden = false; this.disabled = false; this.checked = false; this.open = false; this._text = ""; this.classes = new Set(); this.classList = { toggle: (name, active) => active ? this.classes.add(name) : this.classes.delete(name) }; }
    set id(id) { this._id = id; ids.set(id, this); } get id() { return this._id; }
    set textContent(value) { this._text = String(value); this.children = []; } get textContent() { return this._text + this.children.map(child => child.textContent).join(""); }
    set innerHTML(_) { throw new Error("Unsafe innerHTML in UI"); }
    get childNodes() { return this.children; }
    append(...nodes) { this.children.push(...nodes); }
    replaceChildren(...nodes) { this.children = nodes; this._text = ""; }
    setAttribute(name, value) { this.attributes[name] = value; }
    addEventListener(name, fn) { (this.events[name] ||= []).push(fn); }
    querySelector(selector) { return descendants(this).slice(1).find(node => node.tagName === selector) || null; }
    focus() {} select() {}
    async fire(name) { await Promise.all((this.events[name] || []).map(fn => fn({ preventDefault() {} }))); }
  }
  const root = new Element();
  for (const match of html.matchAll(/id="([^"]+)"/g)) { const node = new Element(); node.id = match[1]; root.append(node); }
  ids.get("trash-section").append(new Element("summary"));
  const window = { location: { hash, pathname: "/", search: "" }, history: { replaceState(_state, _title, url) { replacements.push(url); window.location.hash = url.startsWith("#") ? url : ""; } }, addEventListener(name, fn) { if (!handlers.has(name)) handlers.set(name, []); handlers.get(name).push(fn); } };
  vm.runInNewContext(source, {
    document: { getElementById: id => ids.get(id), createElement: tag => new Element(tag), querySelectorAll: selector => { assert.equal(selector, "[data-entry-mutation]"); return descendants(root).filter(node => Object.hasOwn(node.attributes, "data-entry-mutation")); } },
    window, URLSearchParams, Date, Intl,
    setTimeout(fn) { timers.set(++sequence, fn); return sequence; }, clearTimeout(id) { timers.delete(id); },
    fetch(url, options = {}) {
      calls.push({ url, options });
      if (url === "/api/status") return Promise.resolve({ ok: true, json: async () => ({ ready: languages.en.ready, languages, csrf_token: "fixture-csrf" }) });
      return new Promise(resolve => pending.push({ url, options, reply(data, ok = true, status = ok ? 200 : 400) { resolve({ ok, status, json: async () => data }); } }));
    }
  });
  return {
    ids, root, window, calls, pending, replacements,
    async focus() { await Promise.all((handlers.get("focus") || []).map(fn => fn())); },
    take(prefix) { const index = pending.findIndex(item => item.url.startsWith(prefix)); assert.notEqual(index, -1, `No pending ${prefix}; got ${pending.map(item => item.url)}`); return pending.splice(index, 1)[0]; },
    reply(prefix, data, ok = true) { this.take(prefix).reply(data, ok); },
    async hash(value) { window.location.hash = value; (handlers.get("hashchange") || []).forEach(fn => fn()); await tick(); },
    async filter(value) { ids.get("lookup-source").value = value; await ids.get("lookup-source").fire("change"); },
    async search(value) { ids.get("history-search").value = value; await ids.get("history-search").fire("input"); const callbacks = [...timers.values()]; timers.clear(); callbacks.forEach(fn => fn()); await tick(); },
    async trash(rows) { ids.get("trash-section").open = true; await ids.get("trash-section").fire("toggle"); this.reply("/api/trash", { entries: rows }); await tick(); }
  };
}
async function finishView(app, entries, days = null) {
  const counts = new Map(); entries.forEach(entry => counts.set(entry.date, (counts.get(entry.date) || 0) + 1));
  app.reply("/api/days", { days: days || [...counts].map(([date, count]) => ({ date, count })) }); await tick();
  app.reply("/api/entries", { entries }); await tick();
}
async function ready(entries, hash) { const app = fixture(hash); await finishView(app, entries); return app; }
async function deletePrompt(app) {
  const view = app.ids.get("entry-view"); await find(view, "button", "Delete").fire("click");
  return { confirm: find(view, "button", "Confirm deletion"), cancel: find(view, "button", "Cancel"), scope: find(view, "input"), view };
}
const posts = app => app.calls.filter(call => call.options.method === "POST");

test("returning to an old tab or refreshing an expired session does not resubmit the word", async () => {
  const app = await ready([]);
  await app.focus();
  assert.equal(app.calls.filter(x => x.url === "/api/status").length, 2);
  app.ids.get("word-input").value = "intrusion";
  const action = app.ids.get("lookup-form").fire("submit");
  app.take("/api/lookup").reply({error: "Refresh the page and try again."}, false, 403);
  await action;
  await tick();
  assert.equal(app.calls.filter(x => x.url === "/api/status").length, 3);
  assert.equal(posts(app).length, 1);
});

test("untrusted lookup links only prefill; Enter explicitly saves exactly once under canonical word", async () => {
  const app = await ready([], "#lookup=studies&request=one");
  assert.equal(app.ids.get("word-input").value, "studies");
  assert.equal(posts(app).length,0);
  assert.match(app.ids.get("lookup-feedback").textContent,/Press Enter/);
  await app.hash("#lookup=studies&request=two");
  assert.equal(posts(app).length,0);
  const submit=app.ids.get("lookup-form").fire("submit");
  await app.ids.get("lookup-form").fire("submit");
  const saved=card(4,"study","2024-03-13",1);
  saved.queried_forms=["studies"];
  saved.queried_form="studies";
  saved.normalization={reason:"dictionary_inflection",form_labels:["plural","third-person singular"]};
  const request=app.take("/api/lookup");
  assert.deepEqual(JSON.parse(request.options.body), { word: "studies", lookup_source: "manual", lang: "en" });
  assert.equal(request.options.headers["X-CSRF-Token"],"fixture-csrf");
  request.reply({entry:saved}); await tick();
  await finishView(app,[saved]); await submit;
  assert.equal(posts(app).length,1);
  assert.match(app.ids.get("entry-view").textContent,/Looked up “studies \(plural, third-person singular\)” and saved it under the base form “study”/);
  assert.equal(app.window.location.hash,"#entry=4&date=2024-03-13");
});

test("saved routes show form types and redirects without creating another lookup", async () => {
  const saved=card(1,"inspect","2024-03-13",1);
  saved.queried_form="inspectable";
  saved.normalization={reason:"dictionary_redirect",form_labels:["dictionary redirect"]};
  const app=await ready([saved],"#entry=1&date=2024-03-13&request=chrome");
  assert.match(app.ids.get("entry-view").textContent,/Looked up “inspectable \(dictionary redirect\)” and saved it under the dictionary headword “inspect”/);
  assert.equal(posts(app).length,0);
  saved.word="child"; saved.queried_form="child"; saved.normalization={reason:"exact_headword",form_labels:[]};
  saved.queried_form_details=[{form:"children",reason:"dictionary_inflection",form_labels:["plural"]}];
  await app.hash("#entry=1&date=2024-03-13&request=next"); await finishView(app,[saved]);
  assert.match(app.ids.get("entry-view").textContent,/Looked up “children \(plural\)” and saved it under the base form “child”/);
  assert.equal(posts(app).length,0);
});

test("untrusted lookup routes reject scripts, controls and duplicate/mixed fields without any POST", async () => {
  const app=await ready([]);
  app.ids.get("word-input").value="unchanged";
  for (const hash of ["#lookup=%3Cscript%3E", "#lookup=word%0Aother", "#lookup=a&lookup=b", "#lookup=word&entry=1&date=2024-03-12", `#lookup=${'a'.repeat(121)}`]) {
    await app.hash(hash);
    assert.equal(app.ids.get("word-input").value,"unchanged");
  }
  assert.equal(posts(app).length,0);
  await app.hash("#lookup=children&request=next");
  assert.equal(app.ids.get("word-input").value,"children");
  assert.equal(posts(app).length,0);
});

test("initial and repeated Zotero hash navigation only GET; invalid dates/IDs are ignored", async () => {
  const app = await ready([card(1, "first"), card(2, "second")], "#entry=2&date=2024-03-12&request=one");
  assert.match(app.ids.get("entry-view").textContent, /second3 lookups/);
  app.ids.get("history-search").value = "old search";
  await app.hash("#entry=2&date=2024-03-12&request=two");
  await finishView(app, [card(2, "second", "2024-03-12", 4)]);
  assert.match(app.ids.get("entry-view").textContent, /4 lookups/); assert.equal(app.ids.get("history-search").value, "");
  const count = app.calls.length;
  for (const hash of ["#entry=0&date=2024-03-12", "#entry=9007199254740992&date=2024-03-12", "#entry=1&date=2023-02-29", "#entry=1&entry=2&date=2024-03-12"]) await app.hash(hash);
  assert.equal(app.calls.length, count); assert.equal(posts(app).length, 0);
});

test("single-date deletion defaults narrow, confirms exact card, blocks double clicks, selects next card", async () => {
  const first = card(1, "proposition"), second = card(2, "bank");
  const app = await ready([first, second]); const prompt = await deletePrompt(app);
  assert.equal(prompt.scope.checked, false); assert.match(prompt.view.textContent, /Delete “proposition” from 2024-03-12/);
  assert.match(prompt.view.textContent, /Your lookup count is kept/);
  prompt.scope.checked = true; await prompt.cancel.fire("click"); const reopened = await deletePrompt(app); assert.equal(reopened.scope.checked, false);
  const work = reopened.confirm.fire("click"); await reopened.confirm.fire("click");
  const deletion = app.take("/api/entries/1/delete");
  assert.deepEqual(JSON.parse(deletion.options.body), { all_dates: false }); assert.equal(deletion.options.headers["X-CSRF-Token"], "fixture-csrf");
  deletion.reply({ deleted: [first] }); await tick();
  assert.match(app.ids.get("entry-view").textContent, /bank/); assert.doesNotMatch(app.ids.get("word-tabs").textContent, /proposition/);
  assert.equal(app.window.location.hash, "#entry=2&date=2024-03-12");
  await finishView(app, [second]); await work;
  assert.equal(posts(app).length, 1); assert.equal(app.ids.get("collection-count").textContent, "1 word");
  assert.match(app.ids.get("export-md").href, /date=2024-03-12/); assert.match(app.ids.get("entry-view").textContent, /3 lookups/);
  assert.equal(app.calls.some(call => call.url.startsWith("/api/trash")), false);
});

test("last deletion clears the entry hash; lazy trash and restored archive survive a fresh UI session", async () => {
  const item = card(1, "proposition"); const app = await ready([item]); const prompt = await deletePrompt(app);
  const deletion = prompt.confirm.fire("click"); app.reply("/api/entries/1/delete", { deleted: [item] }); await tick();
  assert.equal(app.window.location.hash, ""); assert.equal(app.ids.get("empty-state").hidden, false);
  await finishView(app, []); await deletion;
  const reloaded = await ready([], "#entry=1&date=2024-03-12"); await reloaded.trash([item]);
  assert.match(reloaded.ids.get("trash-list").textContent, /proposition2024-03-12Restore/);
  const restore = find(reloaded.ids.get("trash-list"), "button", "Restore"); const restoration = restore.fire("click"); await restore.fire("click");
  const request = reloaded.take("/api/entries/1/restore"); assert.equal(request.options.headers["X-CSRF-Token"], "fixture-csrf"); request.reply({ entry: item }); await tick();
  assert.doesNotMatch(reloaded.ids.get("trash-list").textContent, /proposition/);
  await finishView(reloaded, [item]); reloaded.reply("/api/trash", { entries: [] }); await tick(); await restoration;
  assert.equal(posts(reloaded).length, 1); assert.match(reloaded.ids.get("entry-view").textContent, /proposition3 lookups/);
  assert.equal(reloaded.window.location.hash, "#entry=1&date=2024-03-12");
});

test("all-date deletion preserves cross-date search and removes only IDs confirmed by backend", async () => {
  const one = card(1, "bank"), two = card(2, "bank", "2024-03-11"), three = card(3, "banking", "2024-03-10");
  const app = await ready([one]); await app.search("bank"); app.reply("/api/entries?q=bank", { entries: [one, two, three] }); await tick();
  const prompt = await deletePrompt(app); prompt.scope.checked = true; const work = prompt.confirm.fire("click");
  const deletion = app.take("/api/entries/1/delete"); assert.equal(JSON.parse(deletion.options.body).all_dates, true); deletion.reply({ deleted: [one, two] }); await tick();
  assert.equal(app.ids.get("history-search").value, "bank"); assert.match(app.ids.get("entry-view").textContent, /banking/);
  assert.ok(app.pending.some(item => item.url === "/api/entries?q=bank&lang=en"));
  await finishView(app, [three]); await work;
  assert.equal(app.ids.get("collection-count").textContent, "1 word · All dates");
  assert.equal(app.ids.get("archive-date").value, "2024-03-12"); assert.equal(app.window.location.hash, "#entry=3&date=2024-03-10");
});

test("navigation during deletion is preserved and stale pre-delete lists cannot resurrect a card", async () => {
  const first = card(1, "remove"), other = card(2, "keep", "2024-03-11");
  const app = await ready([first]); const prompt = await deletePrompt(app); const work = prompt.confirm.fire("click");
  const deletion = app.take("/api/entries/1/delete");
  await app.hash("#entry=2&date=2024-03-11&request=later"); app.reply("/api/days", { days: [{ date: other.date, count: 1 }] }); await tick();
  const staleList = app.take("/api/entries"); deletion.reply({ deleted: [first] }); await tick();
  assert.equal(app.window.location.hash, "#entry=2&date=2024-03-11&request=later");
  await finishView(app, [other]); await work;
  staleList.reply({ entries: [first] }); await tick();
  assert.match(app.ids.get("entry-view").textContent, /keep/); assert.doesNotMatch(app.ids.get("entry-view").textContent, /remove/);
  assert.equal(app.ids.get("archive-date").value, "2024-03-11");
});

test("failed delete/restore remains retryable without automatic POST retries or losing active content", async () => {
  const item = card(1, "keep"); const app = await ready([item]); const prompt = await deletePrompt(app); const work = prompt.confirm.fire("click");
  app.reply("/api/entries/1/delete", { error: "fixture rejection" }, false); await work;
  assert.match(app.ids.get("entry-action-feedback").textContent, /fixture rejection/); assert.match(app.ids.get("entry-view").textContent, /keep/); assert.equal(prompt.confirm.disabled, false);
  await app.trash([card(2, "trashed")]); const button = find(app.ids.get("trash-list"), "button", "Restore"); const restoring = button.fire("click");
  app.reply("/api/entries/2/restore", { error: "fixture rejection" }, false); await restoring;
  assert.equal(button.disabled, false); assert.match(app.ids.get("trash-list").textContent, /trashed/); assert.equal(posts(app).length, 2);
});

test("restoring another date preserves the current search and ignores an old trash response", async () => {
  const active = card(1, "present"), trashed = card(2, "absent", "2024-02-01");
  const app = await ready([active]); await app.search("present"); app.reply("/api/entries?q=present", { entries: [active] }); await tick();
  await app.trash([trashed]);
  await app.ids.get("trash-section").fire("toggle"); const oldTrash = app.take("/api/trash");
  const work = find(app.ids.get("trash-list"), "button", "Restore").fire("click");
  app.reply("/api/entries/2/restore", { entry: trashed }); await tick();
  assert.ok(app.pending.some(item => item.url === "/api/entries?q=present&lang=en"));
  await finishView(app, [active], [{ date: active.date, count: 1 }, { date: trashed.date, count: 1 }]);
  app.reply("/api/trash", { entries: [] }); await tick(); await work;
  oldTrash.reply({ entries: [trashed] }); await tick();
  assert.equal(app.ids.get("history-search").value, "present"); assert.equal(app.ids.get("archive-date").value, active.date);
  assert.match(app.ids.get("entry-view").textContent, /present/); assert.doesNotMatch(app.ids.get("trash-list").textContent, /absent/);
  assert.equal(app.window.location.hash, "#entry=1&date=2024-03-12");
});

test("stale startup and history responses cannot replace the latest Zotero route", async () => {
  const app = fixture(); const oldDays = app.take("/api/days");
  await app.hash("#entry=2&date=2024-02-29&request=leap"); await finishView(app, [card(2, "new", "2024-02-29")]);
  oldDays.reply({ days: [{ date: "2000-01-01", count: 1 }] }); await tick();
  assert.equal(app.ids.get("archive-date").value, "2024-02-29"); assert.equal(app.pending.length, 0);
  await app.search("old"); const oldSearch = app.take("/api/entries?q=old");
  await app.hash("#entry=3&date=2024-03-12&request=latest"); await finishView(app, [card(3, "latest")]);
  oldSearch.reply({ entries: [card(4, "old")] }); await tick();
  assert.match(app.ids.get("entry-view").textContent, /latest/); assert.equal(posts(app).length, 0);
});

test("manual lookup still posts once and updates the refreshable hash without triggering a second lookup", async () => {
  const app = await ready([card(1, "first")]); app.ids.get("word-input").value = "second";
  const work = app.ids.get("lookup-form").fire("submit"); app.reply("/api/lookup", { entry: card(2, "second") }); await tick();
  assert.equal(app.window.location.hash, "#entry=2&date=2024-03-12"); await finishView(app, [card(1, "first"), card(2, "second")]); await work;
  assert.equal(posts(app).length, 1); assert.match(app.ids.get("entry-view").textContent, /second/);
});

test("source selector filters archive counts, dates, cross-date searches and both daily exports", async () => {
  const shared = { ...card(1, "shared"), lookup_sources: ["zotero", "chrome", "powerpoint"] };
  const app = await ready([shared, card(2, "older")]);
  const archive = app.ids.get("archive-date");
  assert.match(app.ids.get("entry-view").textContent, /Lookup source · Zotero, Chrome, PowerPoint/);
  assert.match(app.ids.get("entry-view").textContent, /Oxford Advanced Learner’s Dictionary/);
  assert.equal(app.ids.get("lookup-source").value, "");
  assert.ok(app.calls.every(({ url }) => !url.includes("lookup_source")));
  for (const value of ["zotero", "chrome", "word", "powerpoint", "manual", "unknown", ""]) {
    await app.filter(value);
    const filter = value ? `&lookup_source=${value}` : "";
    app.reply(value ? `/api/days?lookup_source=${value}` : "/api/days", { days: [{ date: shared.date, count: 1 }] });
    app.reply(`/api/entries?date=${shared.date}${filter}`, { entries: [value === "unknown" ? card(2, "older") : shared] });
    await tick();
    assert.match(archive.textContent, /2024-03-12 \(1\)/);
    if (value === "unknown") assert.match(app.ids.get("entry-view").textContent, /Unknown/);
    for (const format of ["md", "json"]) {
      assert.equal(app.ids.get(`export-${format}`).href, `/api/export?date=${shared.date}&format=${format}${filter}&lang=en`);
    }
  }
  await app.filter("chrome"); await finishView(app, [shared]);
  archive.value = "2024-03-11"; await archive.fire("change");
  app.reply("/api/days?lookup_source=chrome", { days: [] }); await tick();
  app.reply("/api/entries?date=2024-03-11&lookup_source=chrome", { entries: [] }); await tick();
  assert.match(app.ids.get("empty-state").textContent, /Chrome on this date/);
  await app.search("sample"); app.reply("/api/entries?q=sample&lookup_source=chrome", { entries: [] }); await tick();
  assert.match(app.ids.get("empty-state").textContent, /No matching words.*Chrome/);
  assert.equal(app.ids.get("export-label").textContent, "Export selected day");
  await app.filter("zotero");
  app.reply("/api/days?lookup_source=zotero", { days: [{ date: shared.date, count: 1 }] });
  app.reply("/api/entries?q=sample&lookup_source=zotero", { entries: [card(3, "sample")] }); await tick();
  assert.equal(app.ids.get("history-search").value, "sample");
  assert.equal(app.ids.get("export-md").href, "/api/export?date=2024-03-11&format=md&lookup_source=zotero&lang=en");
  assert.equal(posts(app).length, 0);
});

test("stale filter responses cannot change the latest list, archive counts or export", async () => {
  const app = await ready([]);
  await app.filter("chrome");
  const oldDays = app.take("/api/days?lookup_source=chrome"), oldList = app.take("/api/entries?date=2024-03-12&lookup_source=chrome");
  await app.filter("zotero");
  await app.search("found");
  app.reply("/api/entries?q=found&lookup_source=zotero", { entries: [card(3, "found")] }); await tick();
  app.reply("/api/days?lookup_source=zotero", { days: [{ date: "2024-03-12", count: 2 }] });
  app.reply("/api/entries?date=2024-03-12&lookup_source=zotero", { entries: [] });
  oldDays.reply({ days: [{ date: "2000-01-01", count: 99 }] }); oldList.reply({ entries: [card(2, "old")] }); await tick();
  assert.match(app.ids.get("entry-view").textContent, /found/);
  assert.doesNotMatch(app.ids.get("archive-date").textContent, /2000/);
  assert.match(app.ids.get("archive-date").textContent, /2024-03-12 \(2\)/);
  assert.match(app.ids.get("export-json").href, /lookup_source=zotero/);
});

test("manual and plugin navigation reveal a specific card outside the active source filter", async () => {
  const app = await ready([]), saved = { ...card(4, "manual"), lookup_sources: ["manual"] };
  await app.filter("chrome"); await finishView(app, []);
  app.ids.get("word-input").value = "manual";
  const work = app.ids.get("lookup-form").fire("submit");
  const save = app.take("/api/lookup");
  assert.deepEqual(JSON.parse(save.options.body), { word: "manual", lookup_source: "manual", lang: "en" });
  save.reply({ entry: saved }); await tick();
  await finishView(app, []); await finishView(app, [saved]); await work;
  assert.equal(app.ids.get("lookup-source").value, "");
  assert.match(app.ids.get("entry-view").textContent, /Lookup source · Manual lookup/);
  await app.filter("chrome"); await finishView(app, []);
  await app.hash("#entry=5&date=2024-03-12&request=zotero");
  await finishView(app, []); await finishView(app, [saved, card(5, "via-link")]);
  assert.equal(app.ids.get("lookup-source").value, "");
  assert.match(app.ids.get("entry-view").textContent, /via-link/);
  assert.equal(posts(app).length, 1);
});

function jpCard(id, word = "灯台", date = "2024-03-12") {
  return {
    id, word, date, lang: "ja", lookup_count: 7, lookup_sources: ["word"],
    japanese: {
      primary_source: "Sample Japanese glossary", definitions: [{ source: "Sample Japanese glossary", headword: word, reading: "とうだい", text: "岬にまるい光がともる。\n海からも光が見える。" }],
      examples: [{ source: "Sample bilingual glossary", headword: word, reading: "とうだい", ja: "白い灯台を紙に描いた。", zh: "我在纸上画了一座白色灯塔。" }],
      specialist: [{ source: "Sample technical glossary", headword: word, english: "lighthouse", text: "この見本では、灯台の明るさを三つの丸で示す。",
        images: [{dictionary: "yuhikaku", path: "examples/lighthouse-diagram.png", label: "Diagram"}, {dictionary: "unknown", path: "test.svg"}, {dictionary: "yuhikaku", path: "https://external.invalid/a.png"}] }]
    }
  };
}

test("Japanese entry links open the saved card without a lookup and render only local, on-demand dictionary images", async () => {
  const app = await ready([jpCard(1), card(1, "English-only")], "#entry=1&date=2024-03-12&lang=ja&request=open");
  const view = app.ids.get("entry-view");
  assert.equal(app.ids.get("notebook-ja").attributes["aria-pressed"], "true");
  assert.ok(app.calls.filter(call => call.url !== "/api/status").every(call => call.url.includes("lang=ja")));
  assert.doesNotMatch(view.textContent, /English-only/);
  for (const text of ["灯台", "とうだい", "7 lookups", "Word", "岬にまるい光がともる。\n海からも光が見える。", "白い灯台を紙に描いた。", "我在纸上画了一座白色灯塔。", "lighthouse", "この見本では、灯台の明るさを三つの丸で示す。"]) assert.ok(view.textContent.includes(text));
  const images = descendants(view).find(node => node.className === "dictionary-images");
  assert.equal(images.textContent, "View images (1)");
  assert.equal(view.querySelector("img"), null);
  images.open = true; await images.fire("toggle");
  const img = find(view, "img"), imageUrl = new URL(img.src, "http://localhost");
  assert.equal(imageUrl.pathname, "/api/ja/image");
  assert.deepEqual(Object.fromEntries(imageUrl.searchParams), { dictionary: "yuhikaku", path: "examples/lighthouse-diagram.png" });
  assert.equal(posts(app).length, 0);
  for (const hash of ["#entry=2&date=2024-03-12&lang=fr", "#entry=2&date=2024-03-12&lang=en&lang=ja"]) {
    const before = app.calls.length; await app.hash(hash); assert.equal(app.calls.length, before);
  }
});

test("typed words choose the right notebook across scripts and allow explicit Japanese overrides", async () => {
  assert.match(html, /<html lang="en">/);
  assert.match(html, /<title>Pick Up Words Anywhere<\/title>/);
  for (const [word, choice, lang] of [
    ["lighthouse", "auto", "en"], ["ＰＤＦ", "auto", "en"], ["灯台", "auto", "ja"], ["まなぶ", "auto", "ja"],
    ["カメラ", "auto", "ja"], ["ﾏﾅｰ", "auto", "ja"], ["AI研究", "auto", "ja"], ["AI", "ja", "ja"]
  ]) {
    const app = await ready([], lang === "en" ? "#lang=ja" : "#lang=en");
    app.ids.get("word-input").value = word; app.ids.get("lookup-language").value = choice;
    const work = app.ids.get("lookup-form").fire("submit"), save = app.take("/api/lookup");
    assert.deepEqual(JSON.parse(save.options.body), { word, lookup_source: "manual", lang });
    const row = lang === "ja" ? jpCard(2, word) : card(2, word);
    save.reply({ entry: row }); await tick();
    await finishView(app, [row]); await work;
    assert.equal(app.ids.get("notebook-" + lang).attributes["aria-pressed"], "true");
    const heading = find(app.ids.get("entry-view"), "h1");
    assert.equal(heading.lang, lang);
    assert.equal(heading.textContent.startsWith(word), true);
    assert.equal(posts(app).length, 1);
  }
});

test("shared lookup links prefill Japanese without recording and language readiness is independent", async () => {
  const app = fixture("#lookup=AI%E7%A0%94%E7%A9%B6", { en: { ready: false, error: "Test dictionary unavailable" }, ja: { ready: true } });
  await finishView(app, []);
  assert.equal(app.ids.get("word-input").value, "AI研究");
  assert.equal(app.ids.get("lookup-button").disabled, false);
  await app.hash("#lookup=ai&lang=ja");
  assert.equal(app.ids.get("lookup-language").value, "ja");
  assert.equal(app.ids.get("lookup-button").disabled, false);
  await app.hash("#lookup=ai&lang=en"); await finishView(app, []);
  assert.equal(app.ids.get("lookup-language").value, "en");
  assert.equal(app.ids.get("lookup-button").disabled, true);
  assert.equal(posts(app).length, 0);
});

test("switching notebooks isolates dates, sources, searches, exports and late archive or trash reads with overlapping IDs", async () => {
  const english = card(1, "English-only"), japanese = jpCard(1);
  const app = await ready([english]);
  await app.filter("chrome"); await finishView(app, [english]);
  await app.search("English"); const oldSearch = app.take("/api/entries?q=English&lookup_source=chrome&lang=en");
  app.ids.get("trash-section").open = true; await app.ids.get("trash-section").fire("toggle");
  const oldTrash = app.take("/api/trash?lang=en");
  await app.hash("#entry=1&date=2024-03-12&lang=ja&request=word");
  assert.equal(app.ids.get("entry-view").textContent, "");
  assert.equal(app.ids.get("lookup-source").value, "");
  await finishView(app, [japanese]); await app.filter("word"); await finishView(app, [japanese]);
  oldSearch.reply({entries: [english]}); oldTrash.reply({entries: [english]}); await tick();
  assert.doesNotMatch(app.ids.get("word-tabs").textContent, /English/);
  assert.equal(app.ids.get("trash-list").textContent, "");
  assert.equal(app.ids.get("export-md").href, "/api/export?date=2024-03-12&format=md&lookup_source=word&lang=ja");
  await app.ids.get("notebook-en").fire("click");
  assert.equal(app.ids.get("history-search").value, "English");
  assert.equal(app.ids.get("lookup-source").value, "chrome");
  await finishView(app, [english]);
  assert.match(app.ids.get("entry-view").textContent, /English-only/);
});

test("late lookup, note, delete and restore responses stay in their originating notebook", async () => {
  const english = card(1, "English-only"), japanese = jpCard(1);
  for (const action of ["lookup", "notes", "delete", "restore"]) {
    const app = await ready([english]);
    let pending, work;
    if (action === "lookup") {
      app.ids.get("word-input").value = "English-only";
      work = app.ids.get("lookup-form").fire("submit"); pending = app.take("/api/lookup");
    } else if (action === "notes") {
      const form = find(app.ids.get("entry-view"), "form"); find(form, "textarea").value = "English note";
      work = form.fire("submit"); pending = app.take("/api/entries/1?lang=en");
      assert.deepEqual(JSON.parse(pending.options.body), { notes: "English note" });
    } else if (action === "delete") {
      work = (await deletePrompt(app)).confirm.fire("click"); pending = app.take("/api/entries/1/delete?lang=en");
    } else {
      await app.trash([english]); work = find(app.ids.get("trash-list"), "button", "Restore").fire("click");
      pending = app.take("/api/entries/1/restore?lang=en");
    }
    await app.hash("#entry=1&date=2024-03-12&lang=ja&request=chrome"); await finishView(app, [japanese]);
    pending.reply(action === "delete" ? { deleted: [english] } : { entry: { ...english, notes: "English note" } });
    await work;
    assert.equal(app.pending.length, 0);
    assert.match(app.ids.get("entry-view").textContent, /灯台/);
    assert.doesNotMatch(app.ids.get("entry-view").textContent, /English/);
    assert.equal(app.ids.get("entry-action-feedback").textContent, "");
    assert.equal(app.ids.get("entry-notes").value, "");
    assert.match(app.window.location.hash, /lang=ja/);
    assert.equal(app.ids.get("lookup-button").disabled, false);
  }
});
