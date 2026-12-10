// Only explicit extension actions may call lookup. URL hashes never authorize writes.
export const ORIGIN = "http://127.0.0.1:8774";
export const APPLICATION_ID = "pick-up-words-anywhere";
export const API_VERSION = 1;
export const MENU_ID = "pick-up-words-anywhere-selection";
export const INPUT_ERROR = "Select an English or Japanese word or phrase of up to 120 characters. Exclude line breaks and URLs.";

function failure(code, message, details = {}) { return Object.assign(new Error(message), { code, ...details }); }
const japaneseScript = /[\u3040-\u30ff\u31f0-\u31ff\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\u{20000}-\u{2ffff}\u{30000}-\u{323af}々〆〇]/u;
function languageFor(word) { return japaneseScript.test(word) ? "ja" : "en"; }

const closingMark = new Map([['"', '"'], ["'", "'"], ["“", "”"], ["‘", "’"], ["(", ")"], ["[", "]"]]);
function englishSelection(word) {
  let start = 0, end = word.length, periods = 0;
  while (start < end) {
    const last = word[end - 1];
    if (",;:!?。 ".includes(last)) { end--; continue; }
    if (last === ".") { periods++; end--; continue; }
    if (word[start] === " ") { start++; continue; }
    if (closingMark.get(word[start]) !== last) break;
    start++; end--;
  }
  // Dots can be part of the dictionary headword (e.g. Mr. and a.m.).
  return word.slice(start, end) + ".".repeat(periods);
}

export function normalizeWord(value) {
  if (typeof value !== "string" || /[\p{Cc}\p{Zl}\p{Zp}]/u.test(value)) throw failure("invalid-input", INPUT_ERROR);
  let word = value.normalize("NFKC");
  const language = languageFor(word);
  if (language === "en") word = word.replace(/(?<=[A-Za-z])\u00ad(?=[A-Za-z])/gu, "");
  if (/\p{Cf}/u.test(word) || /(?:www\.|mailto:|:\/\/)/iu.test(word)) throw failure("invalid-input", INPUT_ERROR);
  word = word.replace(/ +/g, " ").trim();
  if (language === "en") word = englishSelection(word);
  if (!word || [...word].length > 120) throw failure("invalid-input", INPUT_ERROR);
  if (language === "ja") {
    const allowed = /^[\p{L}\p{N}\p{M} ・々〆〇ー〜~‐‑–—’'()./\-]+$/u;
    if (!allowed.test(word) || !/[\p{L}\p{N}]/u.test(word) || /(?<!\p{Nd})\/|\/(?!\p{Nd})/u.test(word)) throw failure("invalid-input", INPUT_ERROR);
  } else if (!/^[A-Za-z][A-Za-z0-9 '\-’.()]*$/u.test(word)) throw failure("invalid-input", INPUT_ERROR);
  return word;
}
export function createRequestId() {
  return Array.from(globalThis.crypto.getRandomValues(new Uint8Array(16)), byte => byte.toString(16).padStart(2, "0")).join("");
}
export function validEntry(entry) {
  if (!Number.isSafeInteger(entry?.id) || entry.id < 1 || typeof entry.date !== "string" || !/^\d{4}-\d{2}-\d{2}$/u.test(entry.date) || Number(entry.date.slice(0, 4)) < 1) return false;
  const date = new Date(`${entry.date}T00:00:00Z`);
  return (entry.lang === undefined || entry.lang === "en" || entry.lang === "ja") && Number.isFinite(date.getTime()) && date.toISOString().slice(0, 10) === entry.date;
}
export function entryURL(entry, requestId = createRequestId()) {
  if (!validEntry(entry)) throw failure("invalid-entry", "The notebook returned an invalid entry ID.");
  if (typeof requestId !== "string" || !/^[A-Za-z0-9_-]{1,96}$/u.test(requestId)) throw failure("invalid-entry", "Invalid request ID.");
  return `${ORIGIN}/#${new URLSearchParams({ entry: String(entry.id), date: entry.date, lang: entry.lang || "en", request: requestId })}`;
}

export function createWindowBridge(api, { requestId = createRequestId } = {}) {
  let owned = null, queue = Promise.resolve();
  async function navigate(url) {
    if (owned) {
      try {
        const current = await api.windows.get(owned.windowId, { populate: true });
        if (current.type !== "popup" || current.tabs?.length !== 1 || current.tabs[0].id !== owned.tabId) throw new Error("Window changed");
        await api.tabs.update(owned.tabId, { url, active: true });
        await api.windows.update(owned.windowId, { focused: true });
        return { reused: true };
      } catch (_) { owned = null; }
    }
    const created = await api.windows.create({ url, type: "popup", width: 540, height: 790, focused: true });
    if (!Number.isInteger(created?.id)) throw new Error("Chrome did not confirm that the window opened.");
    const current = created.tabs?.length ? created : await api.windows.get(created.id, { populate: true });
    if (current.tabs?.length === 1 && Number.isInteger(current.tabs[0].id)) owned = { windowId: created.id, tabId: current.tabs[0].id };
    return { reused: false };
  }
  function open(url) { const task = queue.catch(() => {}).then(() => navigate(url)); queue = task; return task; }
  return {
    openEntry(entry) { return open(entryURL(entry, requestId())); },
    openNotebook() { return open(`${ORIGIN}/`); },
    forgetWindow(id) { if (owned?.windowId === id) owned = null; },
    forgetTab(id) { if (owned?.tabId === id) owned = null; }
  };
}

export function createLookupController(api, { fetcher = (...args) => globalThis.fetch(...args), now = () => Date.now(), requestId = createRequestId, cooldownMs = 1000 } = {}) {
  const windows = createWindowBridge(api, { requestId });
  const pending = new Map(), recovery = new Map();
  let queue = Promise.resolve(), lastSuccess = null;

  async function requestJSON(path, options, timeoutMs) {
    const controller = new AbortController(), timer = setTimeout(() => controller.abort(), timeoutMs);
    let response;
    try {
      response = await fetcher(`${ORIGIN}${path}`, { ...options, signal: controller.signal, credentials: "omit", cache: "no-store", redirect: "error", referrerPolicy: "no-referrer" });
      if (response.redirected || (response.url && response.url !== `${ORIGIN}${path}`)) throw new Error("Unexpected redirect from the local notebook.");
      let data;
      try { data = await response.json(); }
      catch (_) { throw Object.assign(new Error("The local notebook returned invalid JSON."), { httpStatus: response.status }); }
      if (!response.ok) {
        const message = typeof data?.error === "string" ? data.error.slice(0, 800) : "The local notebook rejected the request.";
        throw Object.assign(new Error(message), { httpStatus: response.status });
      }
      return data;
    } finally { clearTimeout(timer); }
  }

  async function readStatus() {
    let result;
    try { result = await requestJSON("/api/status", { method: "GET", headers: { Accept: "application/json" } }, 8000); }
    catch (_) { throw failure("service-unavailable", "Could not connect. Start the notebook from your project folder and keep its terminal open. No lookup has been submitted."); }
    if (result?.application_id !== APPLICATION_ID || result.api_version !== API_VERSION) throw failure("wrong-service", "Port 8774 is running an incompatible service. No lookup has been submitted.");
    if (typeof result.csrf_token !== "string" || !/^[A-Za-z0-9_-]{16,256}$/u.test(result.csrf_token)) throw failure("wrong-service", "The notebook returned an invalid security token. No lookup has been submitted.");
    return result;
  }

  async function readyFor(lang) {
    const deadline = Date.now() + 90000;
    for (;;) {
      const result = await readStatus();
      const language = result.languages?.[lang];
      if (language?.ready === true || (!language && lang === "en" && result.ready === true)) return result;
      if (!language || language.error || Date.now() >= deadline) {
        const message = language?.error || (lang === "ja" && !language ? "Restart the updated notebook to use this language." : "The dictionary is still loading. Try again shortly.");
        throw failure("not-ready", String(message));
      }
      await new Promise(resolve => setTimeout(resolve, 1000));
    }
  }

  async function display(saved, duplicate = false) {
    try {
      const result = { ...await windows.openEntry(saved.entry), ...saved, recorded: true, duplicate };
      recovery.delete(saved.key);
      lastSuccess = { key: saved.key, at: now(), saved };
      return result;
    } catch (_) {
      recovery.set(saved.key, { saved });
      throw failure("display-failed", `Saved “${saved.word}”. The result window could not open. Select Open notebook to see the saved entry.`, { recorded: true, entry: saved.entry });
    }
  }

  function enqueue(key, operation) {
    if (pending.has(key)) return pending.get(key);
    const task = queue.catch(() => {}).then(operation);
    pending.set(key, task); queue = task;
    task.then(() => pending.delete(key), () => pending.delete(key));
    return task;
  }

  function lookup(value) {
    const word = normalizeWord(value), key = word; // us and US can resolve to different dictionary entries.
    return enqueue(`lookup:${key}`, async () => {
      const retained = recovery.get(key);
      if (retained?.error) throw retained.error;
      if (retained?.saved) return display(retained.saved, true);
      if (lastSuccess?.key === key && now() - lastSuccess.at < cooldownMs) return display(lastSuccess.saved, true);
      const lang = languageFor(word);
      const service = await readyFor(lang);
      let data;
      try {
        // Exactly one mutation. Never retry after a timeout, lost response or 5xx.
        data = await requestJSON("/api/lookup", { method: "POST", headers: { "Content-Type": "application/json", Accept: "application/json", "X-CSRF-Token": service.csrf_token }, body: JSON.stringify({ word, lookup_source: "chrome", lang: "auto" }) }, 90000);
        if (!validEntry(data?.entry) || (data.entry.lang || "en") !== lang) throw new Error("The response contains an invalid entry ID.");
      } catch (error) {
        if (error.httpStatus >= 400 && error.httpStatus < 500) throw failure("lookup-rejected", `Lookup rejected: ${error.message}`);
        const uncertain = failure("lookup-uncertain", `The lookup for “${word}” may already be saved. Open the notebook to check before trying again.`, { uncertain: true });
        recovery.set(key, { error: uncertain }); throw uncertain;
      }
      const saved = { key, word, entry: { id: data.entry.id, date: data.entry.date, lang: data.entry.lang || "en" }, archive_warning: typeof data.entry.archive_warning === "string" ? data.entry.archive_warning : typeof data.archive_warning === "string" ? data.archive_warning : "" };
      recovery.set(key, { saved }); // Commit acknowledgement survives a display failure.
      return display(saved);
    });
  }

  return {
    lookup,
    openNotebook() { return enqueue("notebook:", () => windows.openNotebook()); },
    forgetWindow: id => windows.forgetWindow(id),
    forgetTab: id => windows.forgetTab(id)
  };
}
