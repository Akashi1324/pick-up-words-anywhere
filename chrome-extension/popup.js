import { normalizeWord } from "./bridge.mjs";
const $ = id => document.getElementById(id);
let busy = false, submitted = false;
function status(message, error = false) { $("status").textContent = message; $("status").classList.toggle("error", error); }
function send(message) {
  return new Promise((resolve, reject) => {
    chrome.runtime.sendMessage(message, response => {
      if (chrome.runtime.lastError) reject(Object.assign(new Error(message.type === "open-lookup" ? "The lookup may already be saved. Open the notebook to check before trying again." : "The connection was interrupted. Close and reopen this popup."), { uncertain: message.type === "open-lookup" }));
      else if (!response?.ok) reject(Object.assign(new Error(response?.error || "Could not complete the request."), { recorded: response?.recorded, uncertain: response?.uncertain }));
      else resolve(response);
    });
  });
}
async function open(message) {
  const querying = message.type === "open-lookup";
  if (busy || (querying && submitted)) return;
  busy = true; $("submit").disabled = true; $("open-notebook").disabled = true; status(querying ? "Looking up and saving…" : "Opening…");
  try {
    const result = await send(message);
    if (querying) submitted = true;
    status(querying ? (result.archive_warning || "Saved. The entry is open.") : "Notebook opened.");
  } catch (error) {
    if (error.recorded || error.uncertain) submitted = true;
    status(error.message, true);
  } finally { busy = false; $("submit").disabled = submitted; $("open-notebook").disabled = false; }
}
$("lookup-form").addEventListener("submit", event => {
  event.preventDefault();
  if (busy || submitted) return;
  try { open({ type: "open-lookup", word: normalizeWord($("word").value) }); }
  catch (error) { status(error.message, true); $("word").focus(); }
});
$("word").addEventListener("input", () => {
  if (busy) return;
  submitted = false; $("submit").disabled = false; $("open-notebook").disabled = false; status("");
});
$("open-notebook").addEventListener("click", () => open({ type: "open-notebook" }));
send({ type: "status" }).then(result => { if (!busy && !submitted && result.error) status(result.error, true); }, () => {});
