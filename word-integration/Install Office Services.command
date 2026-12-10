#!/usr/bin/python3
"""Install the selected-text vocabulary service separately for Word and PowerPoint."""

import os
import plistlib
import shlex
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import NamedTuple
from panel_helper import ensure_panel


class OfficeService(NamedTuple):
    host: str
    application: str
    application_id: str
    menu_name: str

    @property
    def identifier(self):
        return "local.pick-up-words-anywhere." + self.host + "-selection"


OFFICE_SERVICES = (
    OfficeService("word", "Word", "com.microsoft.Word", "Look Up in Pick Up Words Anywhere (Word)"),
    OfficeService("powerpoint", "PowerPoint", "com.microsoft.Powerpoint", "Look Up in Pick Up Words Anywhere (PowerPoint)"),
)
ACTION_PATH = "/System/Library/Automator/Run Shell Script.action"
SCRIPT = Path(__file__).resolve().with_name("open_selection.py")
SERVICES = Path.home() / "Library" / "Services"


def service_files(service):
    with (Path(ACTION_PATH) / "Contents" / "Info.plist").open("rb") as source:
        defaults = plistlib.load(source)
    parameters = defaults["AMDefaultParameters"].copy()
    python = SCRIPT.parent.parent / ".venv" / "bin" / "python"
    if not python.is_file():
        raise RuntimeError("Create the notebook’s Python environment in .venv before installing the Office services.")
    parameters["COMMAND_STRING"] = "exec " + shlex.join([str(python), str(SCRIPT), "--host", service.host])
    action = {
        "ActionBundlePath": ACTION_PATH,
        "ActionName": defaults["AMName"],
        "ActionParameters": parameters,
        "AMAccepts": defaults["AMAccepts"],
        "AMProvides": defaults["AMProvides"],
        "AMActionVersion": defaults["CFBundleShortVersionString"],
        "BundleIdentifier": defaults["CFBundleIdentifier"],
        "Class Name": defaults["NSPrincipalClass"],
        "InputUUID": "55717A39-6DAD-54D7-A41F-D4C5779B5B5C",
        "OutputUUID": "C7D033F3-E4FF-5269-853C-9AAAFBE03476",
        "UUID": "B28C97D2-BDF2-5B7C-AF04-3DF2713423BF",
        "CanShowWhenRun": True,
        "ShowWhenRun": False,
        "isViewVisible": True,
    }
    workflow = {
        "AMApplicationVersion": "2.10",
        "AMDocumentVersion": "2",
        "actions": [{"action": action, "isViewVisible": True}],
        "connectors": {},
        "workflowMetaData": {
            "serviceApplicationBundleID": service.application_id,
            "serviceApplicationPath": f"/Applications/Microsoft {service.application}.app",
            "serviceInputTypeIdentifier": "com.apple.Automator.text",
            "serviceOutputTypeIdentifier": "com.apple.Automator.nothing",
            "serviceProcessesInput": 0,
            "workflowTypeIdentifier": "com.apple.Automator.servicesMenu",
        },
    }
    info = {
        "CFBundleIdentifier": service.identifier,
        "CFBundleName": service.menu_name,
        "CFBundleShortVersionString": "2.0",
        "NSServices": [{
            "NSMenuItem": {"default": service.menu_name},
            "NSMessage": "runWorkflowAsService",
            "NSRequiredContext": {"NSApplicationIdentifier": service.application_id},
            "NSSendTypes": ["public.utf8-plain-text"],
        }],
    }
    return {"document.wflow": workflow, "Info.plist": info}


def check_destination(bundle, service):
    contents = bundle / "Contents"
    if bundle.is_symlink() or contents.is_symlink():
        raise RuntimeError(f"Inspect the linked service destination first: {bundle}")
    if bundle.exists():
        try:
            with (contents / "Info.plist").open("rb") as current:
                identifier = plistlib.load(current)["CFBundleIdentifier"]
        except (OSError, KeyError, TypeError, ValueError, plistlib.InvalidFileException):
            identifier = None
        if identifier != service.identifier:
            raise RuntimeError(f"Another service already uses that name: {bundle}")


def install_services(directory):
    destinations = [(directory / (service.menu_name + ".workflow"), service) for service in OFFICE_SERVICES]
    for bundle, service in destinations:
        check_destination(bundle, service)
    directory.mkdir(parents=True, exist_ok=True)
    for bundle, service in destinations:
        with tempfile.TemporaryDirectory(dir=directory) as scratch:
            staged = Path(scratch) / "service"
            contents = staged / "Contents"
            contents.mkdir(parents=True)
            files = service_files(service)
            for name, value in files.items():
                with (contents / name).open("wb") as destination:
                    plistlib.dump(value, destination)
            # Publish a complete new workflow. Existing owned workflows may have other user files.
            if not bundle.exists():
                staged.rename(bundle)
            else:
                check_destination(bundle, service)
                for name in files:
                    os.replace(contents / name, bundle / "Contents" / name)
    return [bundle for bundle, service in destinations]


def install():
    if not SCRIPT.is_file():
        raise RuntimeError("Run the installer in the notebook’s word-integration folder.")
    ensure_panel()
    bundles = install_services(SERVICES)
    subprocess.run(["/System/Library/CoreServices/pbs", "-update"], check=True)
    for bundle, service in zip(bundles, OFFICE_SERVICES):
        print(f"Installed {bundle}. Select text in {service.application}, then choose Services → {service.menu_name}.")


if __name__ == "__main__":
    try:
        install()
    except (ValueError, OSError, RuntimeError, subprocess.SubprocessError) as error:
        sys.exit(str(error))
