"use strict";
(() => {
  const $ = id => document.getElementById(id);
  const names = { oxford: "Oxford Advanced Learner’s Dictionary (10th ed.)", cobuild: "COBUILD 2024", yuhikaku: "有斐閣現代心理学辞典", odp: "Oxford Dictionary of Psychology" };
  const lookupSourceNames = { zotero: "Zotero", chrome: "Chrome", word: "Word", powerpoint: "PowerPoint", manual: "Manual lookup", unknown: "Unknown" };
  const languages = { en: "English", ja: "Japanese" };
  const japaneseScript = /[\p{Script=Han}\p{Script=Hiragana}\p{Script=Katakana}々〆ー]/u;
  const today = new Intl.DateTimeFormat("en-CA", { timeZone: "Asia/Tokyo", year: "numeric", month: "2-digit", day: "2-digit" }).format(new Date());
  const state = { lang: "en", date: today, query: "", lookupSource: "", entries: [], days: [], selected: null, token: "", dictionaries: {}, listRequest: 0, viewRequest: 0, renderedView: -1, daysRequest: 0, dataVersion: 0, trashRequest: 0, trash: [], poll: null };
  const archives = new Map(), pendingLookups = new Set(), pendingMutations = new Set();
  let searchTimer, statusRequest = 0;
  const el = (tag, className, text) => { const n = document.createElement(tag); if (className) n.className = className; if (text !== undefined && text !== null) n.textContent = String(text); return n; };
  const textValue = value => Array.isArray(value) ? value.filter(Boolean).join(" · ") : String(value ?? "");
  const sourceName = value => names[value] || textValue(value) || "Local dictionary";
  const entryLanguage = entry => entry.lang || entry.language || "en";
  function detectedLanguage(word) { return japaneseScript.test(word.normalize("NFKC")) ? "ja" : "en"; }
  function lookupLanguage() {
    const choice = $("lookup-language").value, word = $("word-input").value.trim();
    return Object.hasOwn(languages, choice) ? choice : word ? detectedLanguage(word) : state.lang;
  }
  function validRouteLanguage(params) {
    return !params.has("lang") || (params.getAll("lang").length === 1 && Object.hasOwn(languages, params.get("lang")));
  }
  function archiveHash() { return state.lang === "ja" ? "#lang=ja" : window.location.pathname + window.location.search; }
  function entryRoute(hash) {
    if (typeof hash !== "string" || !hash.startsWith("#") || hash.length > 4096) return null;
    const params = new URLSearchParams(hash.slice(1));
    if (!validRouteLanguage(params) || params.has("lookup") || params.getAll("entry").length !== 1 || params.getAll("date").length !== 1) return null;
    const rawId = params.get("entry"), date = params.get("date");
    if (!/^[1-9]\d*$/.test(rawId) || !Number.isSafeInteger(Number(rawId))) return null;
    if (!/^\d{4}-\d{2}-\d{2}$/.test(date) || Number(date.slice(0, 4)) < 1) return null;
    const parsedDate = new Date(`${date}T00:00:00Z`);
    if (!Number.isFinite(parsedDate.getTime()) || parsedDate.toISOString().slice(0, 10) !== date) return null;
    return { id: Number(rawId), date, lang: params.get("lang") || "en" };
  }
  function lookupRoute(hash) {
    if (typeof hash !== "string" || !hash.startsWith("#") || hash.length > 4096) return null;
    const params = new URLSearchParams(hash.slice(1));
    if (!validRouteLanguage(params) || params.getAll("lookup").length !== 1 || params.has("entry") || params.has("date")) return null;
    const raw = params.get("lookup");
    if (/[\p{C}\p{Zl}\p{Zp}]/u.test(raw)) return null;
    const word = raw.normalize("NFKC").trim().replace(/\s+/g, " ");
    const lang = params.get("lang") || detectedLanguage(word);
    if (!word || [...word].length > 120) return null;
    if (lang === "en" && !/^[A-Za-z][A-Za-z0-9 '\-’.()]*$/.test(word)) return null;
    if (lang === "ja" && (!/^[\p{L}\p{M}\p{N} ・々〆〇ー〜~‐‑–—\-'’()./]+$/u.test(word) || !/[\p{L}\p{N}]/u.test(word) || /(?<!\d)\/|\/(?!\d)/u.test(word))) return null;
    return { word, lang, choice: params.get("lang") || "auto" };
  }
  function prefillLookup({word, choice}) {
    // A URL can be created by any website. It is input, never permission to
    // save a word: only an explicit form submission may call POST /api/lookup.
    $("word-input").value = word;
    $("lookup-language").value = choice;
    renderLookupStatus();
    $("word-input").focus();
    feedback(`Press Enter to look up and save “${word}”.`);
    window.history.replaceState(null, "", archiveHash());
  }
  function replaceEntryHash(entry) {
    const params = new URLSearchParams({ entry: String(entry.id), date: String(entry.date) });
    if (state.lang === "ja") params.set("lang", "ja");
    const hash = `#${params}`;
    if (entryRoute(hash)) window.history.replaceState(null, "", hash);
  }
  function syncEntryHash(entry) {
    const route = entryRoute(window.location.hash);
    if (entry) {
      if (!route || route.lang !== state.lang || route.id !== Number(entry.id) || route.date !== entry.date) replaceEntryHash(entry);
    } else if (route) {
      window.history.replaceState(null, "", archiveHash());
    }
  }
  function translationNotice(value) {
    if (!value || ["dictionary", "original", "词典原文", "missing"].includes(value)) return null;
    const notice = el("span", "translation-origin", value === "dictionary_ai" ? "Labeled as an AI translation by the dictionary" : textValue(value));
    if (value === "dictionary_ai") notice.lang = "en";
    return notice;
  }
  function feedback(message, error = false) { $("lookup-feedback").textContent = message; $("lookup-feedback").classList.toggle("error", error); }
  async function request(url, options = {}) {
    const headers = { ...options.headers };
    if (options.body) headers["Content-Type"] = "application/json";
    if (options.method && options.method !== "GET") headers["X-CSRF-Token"] = state.token;
    let response;
    try { response = await fetch(url, { ...options, headers, credentials: "same-origin" }); }
    catch (_) { throw Object.assign(new Error("Couldn’t connect to Pick Up Words Anywhere. Start the app on this computer, then try again."), { connectionLost: true }); }
    let data;
    try { data = await response.json(); } catch (_) { throw new Error("The app sent an unreadable response. Try again."); }
    if (!response.ok) throw Object.assign(new Error(typeof data.error === "string" ? data.error : "The request failed. Try again."), { status: response.status });
    return data;
  }
  function showSourceStatus(message, error = false) {
    $("source-status").textContent = message;
    $("source-status-row").hidden = !message;
    $("source-status-row").classList.toggle("error", error);
    $("refresh-status").hidden = !error;
  }
  function renderLookupStatus() {
    const lang = lookupLanguage(), status = state.dictionaries[lang];
    const label = languages[lang] + " dictionary";
    const waiting = pendingLookups.has(lang);
    $("lookup-button").disabled = waiting || !status?.ready;
    $("lookup-button").textContent = waiting ? "Looking up…" : "Look up and save";
    if (!status) showSourceStatus("Connecting to the " + label + "…");
    else showSourceStatus(status.error ? label + " — " + textValue(status.error) : status.ready ? "" : "Indexing the " + label + "…", Boolean(status.error));
  }
  async function loadStatus() {
    const serial = ++statusRequest;
    clearTimeout(state.poll);
    try {
      const data = await request("/api/status");
      if (serial !== statusRequest) return;
      state.token = data.csrf_token || "";
      state.dictionaries = data.languages || { en: data, ja: { ready: false, error: "Restart the updated app on this computer." } };
      if (Object.values(state.dictionaries).some(status => !status.ready && !status.error)) state.poll = setTimeout(loadStatus, 3000);
    } catch (e) {
      if (serial !== statusRequest) return;
      state.token = "";
      const status = { ready: false, error: e.message };
      state.dictionaries = { en: status, ja: status };
    }
    renderLookupStatus();
    renderMutationButtons();
  }
  function renderDays(loading = false) {
    const select = $("archive-date"); select.replaceChildren();
    const days = [...state.days];
    if (!days.some(d => d.date === today)) days.push({ date: today, count: 0 });
    if (!days.some(d => d.date === state.date)) days.push({ date: state.date, count: 0 });
    days.sort((a, b) => String(b.date).localeCompare(String(a.date)));
    days.forEach(day => { const option = el("option", null, `${day.date}${day.date === today ? " · Today" : ""}${loading ? "" : ` (${day.count})`}`); option.value = day.date; select.append(option); });
    select.value = state.date;
  }
  function filteredUrl(path, fields = {}) {
    const params = new URLSearchParams(fields);
    if (state.lookupSource) params.set("lookup_source", state.lookupSource);
    params.set("lang", state.lang);
    return `${path}?${params}`;
  }
  function switchLanguage(lang) {
    if (state.lang === lang) return false;
    archives.set(state.lang, { date: state.date, query: $("history-search").value.trim(), lookupSource: state.lookupSource, selected: state.selected });
    Object.assign(state, archives.get(lang) || { date: today, query: "", lookupSource: "", selected: null });
    state.lang = lang;
    ++state.viewRequest; ++state.listRequest; ++state.daysRequest; ++state.trashRequest;
    clearTimeout(searchTimer);
    $("notebook-en").setAttribute("aria-pressed", String(lang === "en"));
    $("notebook-ja").setAttribute("aria-pressed", String(lang === "ja"));
    $("history-search").value = state.query;
    setLookupSource(state.lookupSource);
    $("list-error").hidden = true;
    $("entry-action-feedback").replaceChildren();
    $("trash-section").open = false;
    state.trash = []; $("trash-list").replaceChildren(); $("trash-status").textContent = "";
    feedback("");
    window.history.replaceState(null, "", archiveHash());
    renderLookupStatus();
    return true;
  }
  function setLookupSource(value) {
    state.lookupSource = value;
    $("lookup-source").value = value;
    state.days = []; state.entries = [];
    renderDays(true); renderTabs(); renderToolbar();
    $("collection-count").textContent = "";
    $("entry-view").replaceChildren();
    $("empty-state").hidden = true;
  }
  async function loadDays() {
    const serial = ++state.daysRequest, version = state.dataVersion;
    try {
      const data = await request(filteredUrl("/api/days"));
      if (serial !== state.daysRequest || version !== state.dataVersion) return false;
      state.days = data.days || []; renderDays(); return true;
    } catch (e) {
      if (serial !== state.daysRequest || version !== state.dataVersion) return false;
      throw e;
    }
  }
  async function selectArchive(date, preferredId = null, syncHash = false) {
    const viewRequest = ++state.viewRequest; ++state.listRequest; clearTimeout(searchTimer);
    state.date = date; state.query = ""; state.selected = preferredId;
    $("history-search").value = ""; feedback(""); $("list-error").hidden = true;
    renderToolbar();
    if (syncHash) replaceEntryHash({ id: preferredId, date });
    try {
      if (!await loadDays() || viewRequest !== state.viewRequest) return false;
      return await loadEntries(preferredId, viewRequest, preferredId !== null);
    } catch (e) { if (viewRequest === state.viewRequest) { $("list-error").textContent = e.message; $("list-error").hidden = false; } return false; }
  }
  function renderToolbar() {
    $("collection-count").textContent = `${state.entries.length} ${state.entries.length === 1 ? "word" : "words"}${state.query ? " · All dates" : ""}`;
    ["md", "json"].forEach(format => { const link = $(`export-${format}`); link.href = filteredUrl("/api/export", { date: state.date, format }); link.setAttribute("download", ""); });
    $("export-label").textContent = state.query ? "Export selected day" : "Export day";
    $("export-label").title = `${state.date} · ${lookupSourceNames[state.lookupSource] || "All sources"}`;
  }
  function renderTabs() {
    const tabs = $("word-tabs"); tabs.replaceChildren();
    state.entries.forEach(entry => { const button = el("button", "word-tab", `${entry.word}${state.query ? ` · ${entry.date}` : ""}`); button.type = "button"; button.setAttribute("aria-pressed", String(String(entry.id) === String(state.selected))); button.addEventListener("click", () => { ++state.viewRequest; ++state.listRequest; clearTimeout(searchTimer); state.selected = entry.id; replaceEntryHash(entry); renderTabs(); renderEntry(entry); state.renderedView = state.viewRequest; }); tabs.append(button); });
  }
  function renderEntries(preferredId = state.selected) {
    const selected = state.entries.find(e => String(e.id) === String(preferredId)) || state.entries[0];
    state.selected = selected ? selected.id : null;
    renderToolbar(); renderTabs(); $("empty-state").hidden = Boolean(selected);
    if (selected) renderEntry(selected);
    else {
      $("entry-view").replaceChildren();
      const label = lookupSourceNames[state.lookupSource];
      $("empty-state").textContent = state.query ? (label ? `No matching words for this source (${label}).` : "No matching words.")
        : (label ? `No words from ${label} on this date.` : "No words saved on this date.");
    }
    state.renderedView = state.viewRequest; syncEntryHash(selected);
  }
  async function loadEntries(preferredId = null, viewRequest = state.viewRequest, revealEntry = false) {
    const serial = ++state.listRequest, version = state.dataVersion; $("list-error").hidden = true;
    try {
      const fields = state.query ? { q: state.query } : { date: state.date };
      const data = await request(filteredUrl("/api/entries", fields)); if (serial !== state.listRequest || viewRequest !== state.viewRequest || version !== state.dataVersion) return false;
      state.entries = (data.entries || []).filter(entry => entryLanguage(entry) === state.lang);
      if (revealEntry && state.lookupSource && !state.entries.some(entry => String(entry.id) === String(preferredId))) {
        setLookupSource("");
        return selectArchive(state.date, preferredId);
      }
      renderEntries(preferredId ?? state.selected); return true;
    } catch (e) { if (serial !== state.listRequest || viewRequest !== state.viewRequest || version !== state.dataVersion) return false; $("list-error").textContent = e.message; $("list-error").hidden = false; return false; }
  }
  function mutationButton(label, className = "link-button") {
    const button = el("button", className, label); button.type = "button";
    button.setAttribute("data-entry-mutation", ""); button.disabled = pendingMutations.has(state.lang) || !state.token;
    return button;
  }
  function renderMutationButtons() {
    const busy = pendingMutations.has(state.lang);
    document.querySelectorAll("[data-entry-mutation]").forEach(button => { button.disabled = busy || !state.token; });
  }
  function actionFeedback(message, error = false, recovery = false) {
    const status = $("entry-action-feedback"); status.replaceChildren(); status.classList.toggle("error", error);
    status.append(el("span", null, message));
    if (recovery) {
      const button = el("button", "link-button", "View deleted entries"); button.type = "button";
      button.addEventListener("click", () => {
        if ($("trash-section").open) loadTrash(); else $("trash-section").open = true;
        $("trash-section").querySelector("summary").focus();
      });
      status.append(button);
    }
  }
  async function refreshCurrentEntries(preferredId = state.selected) {
    const viewRequest = state.viewRequest, version = state.dataVersion;
    const results = await Promise.allSettled([loadDays(), loadEntries(preferredId, viewRequest)]);
    if (viewRequest !== state.viewRequest || version !== state.dataVersion) return;
    const failed = results.find(result => result.status === "rejected");
    if (failed) { $("list-error").textContent = failed.reason.message; $("list-error").hidden = false; }
  }
  function renderTrash() {
    const list = $("trash-list"); list.replaceChildren();
    $("trash-status").classList.toggle("error", false);
    $("trash-status").textContent = state.trash.length ? "" : "No deleted entries.";
    state.trash.forEach(entry => {
      const row = el("li", "trash-item"), restore = mutationButton("Restore");
      row.append(el("span", "trash-word", entry.word), el("span", "trash-date", entry.date), restore);
      restore.setAttribute("aria-label", `Restore ${entry.word} from ${entry.date}`);
      restore.addEventListener("click", () => restoreEntry(entry)); list.append(row);
    });
  }
  async function loadTrash() {
    const serial = ++state.trashRequest, version = state.dataVersion;
    $("trash-status").classList.toggle("error", false); $("trash-status").textContent = "Loading…";
    try {
      const data = await request("/api/trash?lang=" + state.lang);
      if (serial !== state.trashRequest || version !== state.dataVersion) return;
      state.trash = (data.entries || []).filter(entry => entryLanguage(entry) === state.lang); renderTrash();
    } catch (e) {
      if (serial !== state.trashRequest || version !== state.dataVersion) return;
      $("trash-status").textContent = e.message; $("trash-status").classList.toggle("error", true);
    }
  }
  async function deleteEntry(entry, allDates) {
    const lang = state.lang;
    if (pendingMutations.has(lang) || !state.token) return;
    pendingMutations.add(lang); renderMutationButtons();
    try {
      const result = await request(`/api/entries/${encodeURIComponent(entry.id)}/delete?lang=${lang}`, { method: "POST", body: JSON.stringify({ all_dates: allDates }) });
      if (state.lang !== lang) return;
      if (!Array.isArray(result.deleted)) throw new Error("Deletion was not confirmed. Refresh to check the entry.");
      ++state.dataVersion; ++state.trashRequest;
      const ids = new Set(result.deleted.map(item => String(item.id)));
      const selectedIndex = state.entries.findIndex(item => String(item.id) === String(state.selected));
      state.entries = state.entries.filter(item => !ids.has(String(item.id)));
      if (state.renderedView === state.viewRequest) {
        const next = ids.has(String(state.selected)) ? state.entries[Math.min(Math.max(selectedIndex, 0), state.entries.length - 1)]?.id : state.selected;
        renderEntries(next);
      }
      if (!state.lookupSource) {
        state.days = state.days.map(day => ({ ...day, count: Math.max(0, day.count - result.deleted.filter(item => item.date === day.date).length) }));
        renderDays();
      }
      const message = result.deleted.length ? (allDates ? `Deleted “${entry.word}” from ${result.deleted.length} ${result.deleted.length === 1 ? "date" : "dates"}.` : `Deleted “${entry.word}” from ${entry.date}.`) : "This entry was already deleted.";
      actionFeedback(message + (result.archive_warning ? ` ${result.archive_warning}` : ""), false, true);
      await Promise.all([refreshCurrentEntries(), $("trash-section").open ? loadTrash() : Promise.resolve()]);
    } catch (e) {
      if (state.lang === lang) actionFeedback(`Couldn’t confirm deletion of “${entry.word}” (${entry.date}). ${e.message}`, true);
    } finally { pendingMutations.delete(lang); renderMutationButtons(); }
  }
  async function restoreEntry(entry) {
    const lang = state.lang;
    if (pendingMutations.has(lang) || !state.token) return;
    pendingMutations.add(lang); renderMutationButtons();
    try {
      const result = await request(`/api/entries/${encodeURIComponent(entry.id)}/restore?lang=${lang}`, { method: "POST", body: JSON.stringify({}) });
      if (state.lang !== lang) return;
      if (!result.entry) throw new Error("Restoration was not confirmed. Refresh to check the entry.");
      ++state.dataVersion; ++state.trashRequest;
      state.trash = state.trash.filter(item => String(item.id) !== String(entry.id)); renderTrash();
      const warning = result.archive_warning || result.entry.archive_warning;
      actionFeedback(`Restored “${entry.word}” to ${entry.date}.${warning ? ` ${warning}` : ""}`);
      await Promise.all([refreshCurrentEntries(), $("trash-section").open ? loadTrash() : Promise.resolve()]);
    } catch (e) {
      if (state.lang === lang) actionFeedback(`Couldn’t confirm restoration of “${entry.word}” (${entry.date}). ${e.message}`, true);
    } finally { pendingMutations.delete(lang); renderMutationButtons(); }
  }
  function deleteControls(entry, header, view) {
    const open = mutationButton("Delete", "link-button delete-entry"), box = el("section", "delete-confirmation");
    box.id = `delete-confirm-${entry.id}`; box.hidden = true;
    open.setAttribute("aria-expanded", "false"); open.setAttribute("aria-controls", box.id);
    const scope = el("label", "delete-scope"), allDates = el("input"); allDates.type = "checkbox"; allDates.checked = false;
    scope.append(allDates, el("span", null, "Delete this word from all dates"));
    const actions = el("div", "delete-actions"), confirm = mutationButton("Confirm deletion", "small-button"), cancel = el("button", "link-button", "Cancel"); cancel.type = "button";
    actions.append(confirm, cancel);
    box.append(el("p", null, `Delete “${entry.word}” from ${entry.date}?`), scope, el("p", "delete-note", "You can restore this entry under Deleted entries. Your lookup count is kept."), actions);
    open.addEventListener("click", () => { allDates.checked = false; box.hidden = false; open.setAttribute("aria-expanded", "true"); confirm.focus(); });
    cancel.addEventListener("click", () => { box.hidden = true; open.setAttribute("aria-expanded", "false"); open.focus(); });
    confirm.addEventListener("click", async () => {
      if (pendingMutations.has(state.lang)) return;
      allDates.disabled = true; cancel.disabled = true;
      try { await deleteEntry(entry, allDates.checked); }
      finally { allDates.disabled = false; cancel.disabled = false; }
    });
    header.append(open); view.append(box);
  }
  function renderExamples(items) {
    const list = el("ul", "examples");
    (items || []).forEach(example => {
      const item = el("li", "example");
      if (example.english || example.collocation) {
        const line = el("p", "example-en");
        if (example.collocation) line.append(el("span", "collocation", textValue(example.collocation)));
        if (example.english) line.append(el("span", null, textValue(example.english)));
        item.append(line);
      }
      if (example.chinese) { const line = el("p", "example-zh", textValue(example.chinese)); line.lang = "zh"; const notice = translationNotice(example.translation_source); if (notice) line.append(notice); item.append(line); }
      if (item.childNodes.length) list.append(item);
    });
    return list;
  }
  function japaneseGroups(rows) {
    const groups = new Map();
    for (const row of rows || []) {
      const key = JSON.stringify([row.source, row.headword, row.reading]);
      if (!groups.has(key)) groups.set(key, []);
      groups.get(key).push(row);
    }
    return groups.values();
  }
  function japaneseHeading(tag, headword, reading) {
    const heading = el(tag, null, headword);
    heading.lang = "ja";
    if (reading && reading !== headword) heading.append(el("span", "ja-reading", reading));
    return heading;
  }
  const imageDictionaries = new Set(["kojien", "shogakukan", "shinmeikai", "yuhikaku"]);
  function appendImages(container, images) {
    const files = (images || []).filter(image => imageDictionaries.has(image?.dictionary) && typeof image.path === "string" && image.path &&
      !/[:\x00-\x1f]|^[\\/]|(?:^|[\\/])\.\.(?:[\\/]|$)/.test(image.path));
    if (!files.length) return;
    const details = el("details", "dictionary-images");
    details.append(el("summary", null, `View images (${files.length})`));
    details.addEventListener("toggle", () => {
      if (!details.open || details.childNodes.length > 1) return;
      files.forEach((file, index) => {
        const figure = el("figure"), img = el("img");
        const label = "Figure " + (index + 1) + (file.label ? " · " + file.label : "");
        img.alt = label; img.loading = "lazy";
        img.src = "/api/ja/image?" + new URLSearchParams({ dictionary: file.dictionary, path: file.path });
        figure.append(img, el("figcaption", null, label)); details.append(figure);
      });
    });
    container.append(details);
  }
  function renderJapanese(view, entry, title) {
    const dictionary = entry.japanese || {};
    const definitions = dictionary.definitions || [], first = definitions[0];
    const sharedHeading = first && entry.word === first.headword && definitions.every(row => row.headword === first.headword && row.reading === first.reading);
    if (sharedHeading && first.reading && first.reading !== entry.word) title.append(el("span", "ja-reading", first.reading));
    for (const rows of japaneseGroups(definitions)) {
      const {headword, reading, source} = rows[0];
      const section = el("section", "ja-group");
      if (!sharedHeading && (headword || reading)) section.append(japaneseHeading("h2", headword, reading));
      if (source && source !== dictionary.primary_source) section.append(el("p", "ja-source", source));
      for (const row of rows) {
        if (row.text) { const definition = el("p", "ja-definition", row.text); definition.lang = "ja"; section.append(definition); }
        appendImages(section, row.images);
      }
      view.append(section);
    }
    if (dictionary.examples?.length) {
      const examples = el("details", "ja-examples");
      examples.open = dictionary.examples.length <= 3;
      examples.append(el("summary", null, `Japanese–Chinese examples (${dictionary.examples.length})`));
      for (const rows of japaneseGroups(dictionary.examples)) {
        const {headword, reading, source} = rows[0];
        if (headword || reading) examples.append(japaneseHeading("h3", headword, reading));
        if (source) examples.append(el("p", "ja-source", source));
        const list = el("ul", "examples");
        for (const example of rows) {
          const item = el("li", "example");
          if (example.ja) { const line = el("p", "example-en", example.ja); line.lang = "ja"; item.append(line); }
          if (example.zh) { const line = el("p", "example-zh", example.zh); line.lang = "zh"; item.append(line); }
          appendImages(item, example.images);
          list.append(item);
        }
        examples.append(list);
      }
      view.append(examples);
    }
    for (const item of dictionary.specialist || []) {
      const section = el("section", "specialist-section");
      if (item.source) section.append(el("p", "specialist-source", item.source));
      const heading = el("h2", "specialist-headword");
      if (item.headword) heading.append(el("strong", null, item.headword));
      if (item.english && item.english !== item.headword) heading.append(el("span", null, " " + item.english));
      if (heading.childNodes.length) section.append(heading);
      if (item.text) { const text = el("p", "specialist-text", item.text); text.lang = "ja"; section.append(text); }
      appendImages(section, item.images);
      view.append(section);
    }
  }
  function renderEntry(entry) {
    const lang = state.lang;
    const view = $("entry-view"); view.replaceChildren();
    const header = el("header", "entry-header");
    const title = el("h1", "entry-headword", entry.word); title.lang = lang; header.append(title);
    if (Number.isSafeInteger(entry.lookup_count) && entry.lookup_count >= 0) {
      const count = el("span", "lookup-count", `${entry.lookup_count_legacy ? "At least " : ""}${entry.lookup_count} ${entry.lookup_count === 1 ? "lookup" : "lookups"}`);
      count.title = entry.lookup_count_legacy ? "This entry predates lookup counts. The total is a lower bound." : "Counts each lookup that saved this word.";
      header.append(count);
    }
    if (textValue(entry.us_ipa).trim()) { const pronunciation = el("div", "pronunciation"); pronunciation.append(el("span", "label", "US"), el("span", "ipa", textValue(entry.us_ipa))); header.append(pronunciation); }
    const origins = (entry.lookup_sources || []).filter(key => Object.hasOwn(lookupSourceNames, key)).map(key => lookupSourceNames[key]);
    const source = origins.length ? origins.join(", ") : lookupSourceNames.unknown;
    header.append(el("span", "lookup-origin", `Lookup source · ${source}`));
    const dictionaryName = lang === "ja" ? entry.japanese?.primary_source : sourceName(entry.source);
    if (dictionaryName) header.append(el("span", "entry-source", dictionaryName));
    view.append(header);
    deleteControls(entry, header, view);
    if (lang === "ja") renderJapanese(view, entry, title);
    else renderEnglish(view, entry);
    if (entry.warnings?.length) { const warnings = el("ul", "entry-warnings"); entry.warnings.forEach(warning => warnings.append(el("li", null, textValue(warning)))); view.append(warnings); }
    renderNotes(view, entry, lang);
  }
  function renderEnglish(view, entry) {
    const details = new Map((entry.queried_form_details || []).filter(item => item && typeof item.form === "string").map(item => [item.form.toLowerCase(), item]));
    for (const form of entry.queried_forms || []) {
      if (typeof form === "string" && !details.has(form.toLowerCase())) details.set(form.toLowerCase(), { form });
    }
    if (entry.queried_form && entry.normalization) details.set(entry.queried_form.toLowerCase(), { form: entry.queried_form, ...entry.normalization });
    for (const [key, detail] of details) {
      if (key === entry.word.toLowerCase()) continue;
      const labels = (detail.form_labels || []).filter(label => typeof label === "string").join(", ");
      const form = detail.form + (labels ? ` (${labels})` : "");
      const method = detail.reason === "dictionary_inflection" ? "base form" : detail.reason === "dictionary_derivation" ? "parent entry" : "dictionary headword";
      view.append(el("p", "queried-forms", `Looked up “${form}” and saved it under the ${method} “${entry.word}”.`));
    }
    (entry.senses || []).slice(0, 2).forEach((sense, index) => {
      const section = el("section", "sense"), heading = el("div", "sense-heading"), body = el("div", "sense-body");
      heading.append(el("span", "sense-number", `${sense.number ?? index + 1}.`));
      if (sense.pos) heading.append(el("span", "sense-pos", textValue(sense.pos)));
      if (sense.english) heading.append(el("p", "definition-en", textValue(sense.english)));
      if (sense.chinese) { const line = el("p", "definition-zh", textValue(sense.chinese)); line.lang = "zh"; const notice = translationNotice(sense.translation_source); if (notice) line.append(notice); body.append(line); }
      if (sense.examples?.length) body.append(renderExamples(sense.examples));
      section.append(heading, body); view.append(section);
    });
    const extraSenses = (entry.more_senses || []).map((sense, index) => ({ ...sense, number: sense.number ?? index + 3,
      patterns: Array.isArray(sense.patterns) ? sense.patterns.map(textValue).filter(pattern => pattern.trim()) : []
    })).filter(sense => textValue(sense.chinese).trim() || textValue(sense.pos).trim() || sense.patterns.length);
    if (extraSenses.length) {
      const more = el("section", "more-senses"), list = el("ul");
      extraSenses.forEach(sense => {
        const item = el("li"); item.append(el("span", "more-number", `${sense.number}.`));
        if (sense.pos) item.append(el("span", "sense-pos", textValue(sense.pos)));
        sense.patterns.forEach(pattern => item.append(el("span", "collocation", pattern)));
        if (sense.chinese) { const translation = el("span", null, textValue(sense.chinese)); translation.lang = "zh"; item.append(translation); const notice = translationNotice(sense.translation_source); if (notice) item.append(notice); }
        list.append(item);
      });
      more.append(list); view.append(more);
    }
    if (entry.collocation_examples?.length) {
      const details = el("details", "collocation-section");
      details.append(el("summary", null, `Collocation examples (${entry.collocation_examples.length})`), renderExamples(entry.collocation_examples)); view.append(details);
    }
    (entry.specialist || []).forEach(specialist => {
      const section = el("section", "specialist-section");
      section.append(el("p", "specialist-source", sourceName(specialist.source)));
      const headword = textValue(specialist.headword).trim(), english = textValue(specialist.english_headword).trim();
      if (headword || english) {
        const heading = el("h2", "specialist-headword");
        if (headword) heading.append(el("strong", null, headword));
        if (english && english.toLocaleLowerCase() !== headword.toLocaleLowerCase()) heading.append(el("span", null, `${headword ? " " : ""}${english}`));
        section.append(heading);
      }
      if (specialist.text) section.append(el("p", "specialist-text", textValue(specialist.text)));
      view.append(section);
    });
  }
  function renderNotes(view, entry, lang) {
    const notes = el("details", "notes-area"); notes.open = Boolean(entry.notes); notes.append(el("summary", null, "Notes"));
    const form = el("form", "notes-form"), label = el("label", "sr-only", "Your notes on this entry"), textarea = el("textarea"); textarea.id = "entry-notes"; label.htmlFor = textarea.id; textarea.value = entry.notes || ""; textarea.maxLength = 20000; textarea.placeholder = "Add a note";
    const actions = el("div", "notes-actions"), save = el("button", "save-note", "Save"), status = el("span", "notes-status"); save.type = "submit"; status.setAttribute("role", "status"); actions.append(save, status); form.append(label, textarea, actions);
    form.addEventListener("submit", async event => {
      event.preventDefault();
      if (save.disabled) return;
      save.disabled = true; status.textContent = "Saving…";
      try {
        const result = await request(`/api/entries/${encodeURIComponent(entry.id)}?lang=${lang}`, { method: "PATCH", body: JSON.stringify({ notes: textarea.value }) });
        entry.notes = result.entry?.notes ?? textarea.value;
        status.textContent = result.entry?.archive_warning || "Saved";
      } catch (e) { status.textContent = e.message; }
      finally { save.disabled = false; }
    });
    notes.append(form); view.append(notes);
  }
  $("lookup-form").addEventListener("submit", async event => {
    event.preventDefault();
    const word = $("word-input").value.trim(), lang = lookupLanguage();
    if (!word) { $("word-input").focus(); return; }
    if (pendingLookups.has(lang)) return;
    if (!state.dictionaries[lang]?.ready) { feedback("The " + languages[lang] + " dictionary is not ready.", true); return; }
    const switched = switchLanguage(lang);
    const submittedView = ++state.viewRequest; ++state.listRequest; clearTimeout(searchTimer);
    pendingLookups.add(lang); renderLookupStatus(); feedback("Searching the " + languages[lang] + " dictionary…");
    try {
      const result = await request("/api/lookup", { method: "POST", body: JSON.stringify({ word, lookup_source: "manual", lang }) });
      const entry = result.entry;
      if (!entry || entryLanguage(entry) !== lang) throw new Error("No entry came back for the selected language. Refresh to check the archive.");
      if (submittedView !== state.viewRequest) return;
      const displayed = await selectArchive(entry.date || today, entry.id, true);
      if (displayed) { feedback(entry.archive_warning || ""); $("word-input").select(); }
    } catch (e) {
      // Recover from a restarted local server without resubmitting a lookup.
      if (e.status === 403 || e.connectionLost) void loadStatus();
      if (submittedView === state.viewRequest) {
        feedback(e.message, true);
        if (switched) refreshCurrentEntries();
      }
    } finally { pendingLookups.delete(lang); renderLookupStatus(); }
  });
  $("word-input").addEventListener("input", renderLookupStatus);
  $("lookup-language").addEventListener("change", renderLookupStatus);
  for (const lang of Object.keys(languages)) {
    $("notebook-" + lang).addEventListener("click", () => {
      if (state.lang === lang) return;
      $("word-input").value = ""; $("lookup-language").value = "auto";
      switchLanguage(lang);
      refreshCurrentEntries();
    });
  }
  $("archive-date").addEventListener("change", () => { selectArchive($("archive-date").value); });
  $("lookup-source").addEventListener("change", () => {
    ++state.viewRequest; clearTimeout(searchTimer);
    state.query = $("history-search").value.trim();
    setLookupSource($("lookup-source").value);
    refreshCurrentEntries();
  });
  $("history-search").addEventListener("input", () => { clearTimeout(searchTimer); const viewRequest = ++state.viewRequest; ++state.listRequest; searchTimer = setTimeout(() => { if (viewRequest !== state.viewRequest) return; state.query = $("history-search").value.trim(); state.selected = null; loadEntries(null, viewRequest); }, 250); });
  $("refresh-status").addEventListener("click", loadStatus);
  window.addEventListener("focus", loadStatus);
  $("trash-section").addEventListener("toggle", () => { if ($("trash-section").open) loadTrash(); else ++state.trashRequest; });
  window.addEventListener("pagehide", () => { clearTimeout(state.poll); clearTimeout(searchTimer); });
  function openRoute(initial = false) {
    const hash = window.location.hash, lookup = lookupRoute(hash), entry = entryRoute(hash);
    const lang = lookup?.lang || entry?.lang || (hash === "#lang=ja" ? "ja" : "en");
    if (!initial && !lookup && !entry && hash !== "#lang=ja" && hash !== "#lang=en" && hash !== "") return;
    const switched = switchLanguage(lang);
    if (entry) {
      $("word-input").value = ""; $("lookup-language").value = "auto"; renderLookupStatus();
      selectArchive(entry.date, entry.id);
    } else if (lookup) {
      if (initial || switched) selectArchive(state.date);
      prefillLookup(lookup);
    } else if (initial || switched) selectArchive(state.date);
  }
  window.addEventListener("hashchange", () => openRoute());
  loadStatus();
  openRoute(true);
})();
