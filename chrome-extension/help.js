import { entryURL, validEntry } from "./bridge.mjs";
const messages = {
  "invalid-input": "Select a single English or Japanese word or phrase, or type it in the toolbar popup.",
  "open-failed": "Could not open the notebook. Use the notebook link below to browse saved entries.",
  "service-unavailable": "Could not connect. Start the local notebook using the steps below, then try the lookup again.",
  "wrong-service": "The service on port 8774 is incompatible or returned an invalid token. Start the current version of Pick Up Words Anywhere.",
  "not-ready": "The dictionary is still loading. Wait for indexing to finish, then try again.",
  "lookup-rejected": "The notebook rejected the lookup. Open the toolbar popup for details.",
  "lookup-uncertain": "The lookup may already be saved. Check your notebook before trying again.",
  "display-failed": "The entry was saved. Open it using the link below."
};
const params = new URLSearchParams(window.location.hash.slice(1));
const reason = params.get("reason") || window.location.hash.slice(1);
document.getElementById("reason").textContent = messages[reason] || "";
const entry = { id: Number(params.get("entry")), date: params.get("date"), lang: params.get("lang") || "en" };
if (reason === "display-failed" && validEntry(entry)) {
  document.getElementById("saved-result-link").href = entryURL(entry);
  document.getElementById("saved-result").hidden = false;
}
