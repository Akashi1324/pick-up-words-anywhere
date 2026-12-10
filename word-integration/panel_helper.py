"""Build and launch the local notebook window for Office text selections."""
import fcntl
import hashlib
import json
import os
from pathlib import Path
import plistlib
import secrets
import select
import subprocess
import tempfile


HERE = Path(__file__).resolve().parent
PANEL_DIR = HERE.parent / "data" / "office-panel"
NAME = "PickUpWordsPanel"
OFFICE_HOSTS = {"word": "com.microsoft.Word", "powerpoint": "com.microsoft.Powerpoint"}
SOURCES = (HERE / "WordAnchor.swift", HERE / (NAME + ".swift"))
INFO = {
    "CFBundleExecutable": NAME,
    "CFBundleIdentifier": "local.pick-up-words-anywhere.office-panel",
    "CFBundleName": "Pick Up Words Anywhere",
    "CFBundlePackageType": "APPL",
    "CFBundleVersion": "2",
    "LSUIElement": True,
    "NSHighResolutionCapable": True,
}


def ensure_panel(directory=PANEL_DIR):
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    contents = directory / (NAME + ".app") / "Contents"
    binary = contents / "MacOS" / NAME
    stamp = directory / "build-id"
    metadata = plistlib.dumps(INFO)
    checksum = hashlib.sha256(metadata)
    for source in SOURCES:
        checksum.update(source.read_bytes())
    digest = checksum.hexdigest()
    with (directory / "build.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if (os.access(binary, os.X_OK) and (contents / "Info.plist").is_file()
                and stamp.is_file() and stamp.read_text() == digest):
            return binary
        binary.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=directory) as build:
            compiled = Path(build) / NAME
            result = subprocess.run(
                ["/usr/bin/xcrun", "--sdk", "macosx", "swiftc", "-O", "-parse-as-library",
                 "-module-cache-path", str(Path(build) / "module-cache"),
                 *map(str, SOURCES), "-o", str(compiled)],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
            )
            if result.returncode:
                message = result.stderr.decode(errors="replace").strip()
                raise RuntimeError("Could not build the Office lookup window. " + message[:1000])
            info = Path(build) / "Info.plist"
            info.write_bytes(metadata)
            os.replace(info, contents / info.name)
            os.replace(compiled, binary)
            stamp.write_text(digest)
    return binary


def start_panel(host, port, directory=PANEL_DIR):
    bundle_id = OFFICE_HOSTS[host]
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    # Word uses the existing ticket so this update also retires its old popup.
    ticket_path = directory / ("current" if host == "word" else "current-" + host)
    ticket = secrets.token_hex(16)
    # Publish the new selection before a potentially slow first build or lookup.
    with tempfile.NamedTemporaryFile(dir=directory, mode="w", delete=False) as tmp:
        tmp.write(ticket)
    os.replace(tmp.name, ticket_path)
    return subprocess.Popen(
        [str(ensure_panel(directory)), str(ticket_path), ticket, bundle_id, str(port)], stdin=subprocess.PIPE,
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, start_new_session=True,
    )


def show_card(panel, card):
    try:
        try:
            panel.stdin.write((json.dumps(card, ensure_ascii=False) + "\n").encode())
            panel.stdin.close()
        except BrokenPipeError:
            pass  # A newer selection, or switching apps, may already have closed it.
        if select.select([panel.stdout], [], [], 12)[0]:
            status = panel.stdout.readline().strip()
            if status in (b"shown", b"deferred", b"dismissed"):
                return
        raise RuntimeError("The Office lookup window could not be displayed.")
    finally:
        panel.stdout.close()


if __name__ == "__main__":
    print(ensure_panel())
