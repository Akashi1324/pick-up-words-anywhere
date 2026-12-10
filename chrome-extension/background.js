import { createLookupController, normalizeWord, validEntry, MENU_ID, INPUT_ERROR } from "./bridge.mjs";

const bridge = createLookupController(chrome);
const POPUP_URL = chrome.runtime.getURL("popup.html");
let lastError = "";

function clearError() {
  lastError = "";
  chrome.action.setBadgeText({ text: "" });
  chrome.action.setTitle({ title: "Pick Up Words Anywhere" });
}
function reportError(error, showHelp = false) {
  lastError = error?.message || "Could not open the notebook. Open the toolbar extension for help.";
  chrome.action.setBadgeText({ text: "!" });
  chrome.action.setBadgeBackgroundColor({ color: "#8b4538" });
  chrome.action.setTitle({ title: lastError });
  if (showHelp) {
    const reasons = new Set(["invalid-input", "service-unavailable", "wrong-service", "not-ready", "lookup-rejected", "lookup-uncertain", "display-failed"]);
    const reason = reasons.has(error?.code) ? error.code : lastError === INPUT_ERROR ? "invalid-input" : "open-failed";
    const params = new URLSearchParams({ reason });
    if (error?.recorded && validEntry(error.entry)) { params.set("entry", String(error.entry.id)); params.set("date", error.entry.date); params.set("lang", error.entry.lang || "en"); }
    chrome.tabs.create({ url: chrome.runtime.getURL(`help.html#${params}`) }).catch(() => {});
  }
}
function registerMenu() {
  // Only this extension's menu items are removed. No browser settings are changed.
  chrome.contextMenus.removeAll(() => {
    if (chrome.runtime.lastError) { reportError(chrome.runtime.lastError); return; }
    chrome.contextMenus.create({ id: MENU_ID, title: "Save to Pick Up Words Anywhere", contexts: ["selection"] }, () => {
      if (chrome.runtime.lastError) reportError(chrome.runtime.lastError);
    });
  });
}

chrome.runtime.onInstalled.addListener(registerMenu);
chrome.runtime.onStartup.addListener(registerMenu);
chrome.windows.onRemoved.addListener(id => bridge.forgetWindow(id));
chrome.tabs.onRemoved.addListener(id => bridge.forgetTab(id));
chrome.tabs.onDetached.addListener(id => bridge.forgetTab(id));
chrome.contextMenus.onClicked.addListener(info => {
  if (info.menuItemId !== MENU_ID) return;
  Promise.resolve().then(() => bridge.lookup(normalizeWord(info.selectionText))).then(clearError, error => reportError(error, true));
});
chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
  // Only our own toolbar popup may invoke the bridge. No external-message API.
  if (sender.id !== chrome.runtime.id || sender.url !== POPUP_URL) return false;
  if (message?.type === "status") { sendResponse({ ok: true, error: lastError }); return false; }
  if (message?.type !== "open-lookup" && message?.type !== "open-notebook") return false;
  Promise.resolve().then(() => message.type === "open-notebook" ? bridge.openNotebook() : bridge.lookup(normalizeWord(message.word))).then(result => {
    clearError(); sendResponse({ ok: true, ...result });
  }, error => {
    reportError(error); sendResponse({ ok: false, error: lastError, code: error?.code, recorded: Boolean(error?.recorded), uncertain: Boolean(error?.uncertain) });
  });
  return true;
});
