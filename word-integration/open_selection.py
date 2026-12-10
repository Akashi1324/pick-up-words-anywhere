"""Save an Office selection once and open its archive entry in the notebook."""
import argparse
import fcntl
import http.client
import io
import json
from pathlib import Path
import re
import subprocess
import sys
import time
import unicodedata
from urllib.parse import urlencode
from panel_helper import OFFICE_HOSTS, ensure_panel, show_card, start_panel

PROJECT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT))
from notebook import japanese_word, lookup_language, normalize_word, safe_date
from server import API_VERSION, APPLICATION_ID

PORT = 8774


class LookupRejected(RuntimeError):
    """The verified notebook responded without saving a new entry."""


def read_selection(stream):
    raw = stream.read(4097)
    if len(raw) > 4096:
        raise ValueError("Select an English or Japanese word or phrase of up to 120 characters.")
    # Automator terminates its single text input with a line ending.
    word = raw.decode("utf-8").removesuffix("\n").removesuffix("\r")
    if any(unicodedata.category(c) in {"Cc", "Cf", "Zl", "Zp"} for c in word):
        raise ValueError("Select one word or phrase on a single line.")
    if re.search(r"(?:www\.|mailto:|://)", word, re.I):
        raise ValueError("Select a word or phrase without a URL.")
    if lookup_language(word) == "ja":
        return japanese_word(word)
    return normalize_word(word)


def existing_accessibility_selection():
    try:
        result = subprocess.run([str(ensure_panel()), "--powerpoint-selection"], stdin=subprocess.DEVNULL,
                                capture_output=True, timeout=3)
    except subprocess.TimeoutExpired:
        return None
    return result.stdout if result.returncode == 0 and result.stdout.strip() else None


def powerpoint_word():
    # PowerPoint's Services payload can include the entire shape. Capture
    # the live text range before opening a window or starting the dictionary.
    highlighted = existing_accessibility_selection()
    if highlighted is not None:
        return read_selection(io.BytesIO(highlighted))
    script = Path(__file__).with_name("powerpoint_selection.applescript")
    try:
        result = subprocess.run(["/usr/bin/osascript", str(script)], stdin=subprocess.DEVNULL,
                                capture_output=True, timeout=90)
    except subprocess.TimeoutExpired as error:
        raise ValueError("Reading the selection timed out. Complete the system permission prompt and highlight the word again.") from error
    if result.returncode:
        reason = result.stderr.decode(errors="replace")
        if re.search(r"\(-(1743|1744|10004)\)", reason):
            raise ValueError("Open System Settings → Privacy & Security → Automation. Allow the requesting app to read the PowerPoint selection, then highlight the word again.")
        if "(-1712)" in reason:
            raise ValueError("PowerPoint timed out while reading the selection. Check for a system prompt, then select the word again.")
        if "(-2700)" in reason:
            raise ValueError("Highlight a single word or phrase inside a PowerPoint text box.")
        raise ValueError("PowerPoint could not read the text selection. Return to the slide and highlight the word again.")
    return read_selection(io.BytesIO(result.stdout))


def selected_word(host, supplied):
    if host == "word":
        return read_selection(supplied)
    word = powerpoint_word()
    # The service's snapshot can catch a focus change during a permission prompt.
    # It is evidence of context, never a fallback query. Large boxes are allowed.
    snapshot = supplied.read(65537)
    if len(snapshot) <= 65536:
        context = " ".join(unicodedata.normalize("NFKC", snapshot.decode("utf-8", "replace")).split())
        if context and word not in context:
            raise ValueError("The PowerPoint selection changed. Highlight the word and run the service again.")
    return word


def request(port, method, route, data=None, token=None):
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=90 if method == "POST" else 3)
    headers = {"Accept": "application/json"}
    body = None
    if data is not None:
        headers.update({"Content-Type": "application/json", "X-CSRF-Token": token})
        body = json.dumps(data).encode()
    try:
        connection.request(method, route, body=body, headers=headers)
        response = connection.getresponse()
        return response.status, json.loads(response.read())
    finally:
        connection.close()


def probe(port):
    try:
        status, info = request(port, "GET", "/api/status")
    except ConnectionRefusedError:
        return None
    if (status != 200 or not isinstance(info, dict) or info.get("application_id") != APPLICATION_ID
            or info.get("api_version") != API_VERSION):
        raise RuntimeError("The local port is running an incompatible service.")
    return info


def start_service():
    subprocess.Popen([str(PROJECT / ".venv/bin/python"), str(PROJECT / "server.py")], cwd=PROJECT,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     start_new_session=True)


def wait_for_service(port, lang, host):
    info = probe(port)
    deadline = time.monotonic() + 90
    if info is None and port == PORT:
        # Repeat the probe under a lock. Simultaneous selections start one helper.
        lock_path = PROJECT / "data" / "office-startup.lock"
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        with lock_path.open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            info = probe(port)
            if info is None:
                start_service()
                while info is None and time.monotonic() < deadline:
                    time.sleep(.3)
                    info = probe(port)
    while info is not None:
        language = (info.get("languages") or {}).get(lang)
        if not isinstance(language, dict):
            raise RuntimeError("Restart the updated notebook before looking up words in Office.")
        if host == "powerpoint" and host not in info.get("lookup_sources", ()):
            raise RuntimeError("Restart the current notebook version before looking up words in PowerPoint.")
        if language.get("error"):
            raise RuntimeError(str(language["error"]))
        if language.get("ready") is True:
            token = info.get("csrf_token")
            if not isinstance(token, str) or not re.fullmatch(r"[A-Za-z0-9_-]{16,256}", token):
                raise RuntimeError("Could not verify the notebook security token.")
            return token
        if time.monotonic() >= deadline:
            break
        time.sleep(.8)
        info = probe(port)
    raise RuntimeError("The dictionary is not ready. Run Start Notebook.command from the project folder and try again.")


def lookup_entry(word, port=PORT, host="word"):
    if host not in OFFICE_HOSTS:
        raise ValueError("Unsupported Office lookup source.")
    lang = lookup_language(word)
    token = wait_for_service(port, lang, host)
    try:
        status, result = request(port, "POST", "/api/lookup",
                                 {"word": word, "lookup_source": host, "lang": "auto"}, token)
        if 400 <= status < 500 and isinstance(result, dict):
            raise LookupRejected(result.get("error") or "The notebook rejected this lookup.")
        entry = result["entry"]
        if (status != 200 or type(entry.get("id")) is not int or entry["id"] <= 0 or
                entry.get("lang") != lang):
            raise ValueError("Invalid notebook entry")
        safe_date(entry["date"])
    except (OSError, ValueError, TypeError, KeyError, AttributeError, http.client.HTTPException) as error:
        raise RuntimeError("Could not confirm the save. Check your notebook before trying again.") from error
    return entry


def look_up_in_office(word, host, port=PORT):
    panel = start_panel(host, port)
    try:
        entry = lookup_entry(word, port, host)
    except (OSError, ValueError, RuntimeError, http.client.HTTPException) as error:
        message = {"title": word, "body": str(error)}
        if isinstance(error, LookupRejected):
            message["url"] = f"http://127.0.0.1:{port}/"
        show_card(panel, message)
        return
    try:
        route = urlencode({"entry": entry["id"], "date": entry["date"], "lang": entry["lang"]})
        message = {"url": f"http://127.0.0.1:{port}/#{route}"}
        if entry.get("archive_warning"):
            message["archive_warning"] = entry["archive_warning"]
        show_card(panel, message)
    except (OSError, RuntimeError) as error:
        raise RuntimeError("The entry was saved. Open your notebook to view it.") from error


def lookup_from_service(host, supplied, port=PORT):
    try:
        word = selected_word(host, supplied)
    except (ValueError, OSError) as error:
        if host != "powerpoint":
            raise
        show_card(start_panel(host, port), {"title": "PowerPoint selection", "body": str(error)})
        return
    look_up_in_office(word, host, port)


def deliver_service(host, supplied, read_highlight=False):
    if host == "powerpoint" and not read_highlight:
        # Let the macOS Service finish before asking PowerPoint about its
        # selection. Some Office versions wait synchronously for the service.
        # The worker inherits only the incoming text pipe, not Automator's output.
        subprocess.Popen([sys.executable, str(Path(__file__).resolve()), "--host", host, "--read-highlight"],
                         stdin=supplied, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         start_new_session=True)
        return
    lookup_from_service(host, supplied)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", choices=OFFICE_HOSTS, default="word")
    parser.add_argument("--read-highlight", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    try:
        deliver_service(args.host, sys.stdin.buffer, args.read_highlight)
    except (OSError, ValueError, RuntimeError, http.client.HTTPException) as error:
        sys.exit(str(error))
