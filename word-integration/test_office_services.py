import plistlib
import runpy
import shlex
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


HERE = Path(__file__).resolve().parent
installer = runpy.run_path(str(HERE / "Install Office Services.command"))


class OfficeServicesTests(unittest.TestCase):
    def test_both_services_preserve_host_context_and_install_repeatedly(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # Exercise installation under a different project path, including spaces.
            project = root / "Relocated notebook"
            script = project / "word-integration" / "open_selection.py"
            python = project / ".venv" / "bin" / "python"
            python.parent.mkdir(parents=True)
            python.touch()
            script.parent.mkdir()
            script.touch()
            action = root / "Run Shell Script.action"
            (action / "Contents").mkdir(parents=True)
            defaults = {
                "AMDefaultParameters": {}, "AMName": "Run Shell Script", "AMAccepts": {},
                "AMProvides": {}, "CFBundleShortVersionString": "1", "CFBundleIdentifier": "test.shell",
                "NSPrincipalClass": "TestShell",
            }
            (action / "Contents" / "Info.plist").write_bytes(plistlib.dumps(defaults))
            globals_patch = patch.dict(installer["service_files"].__globals__, {"SCRIPT": script, "ACTION_PATH": str(action)})
            globals_patch.start()
            self.addCleanup(globals_patch.stop)
            specialist = root / "Other Application Service.workflow"
            specialist.mkdir()
            marker = specialist / "marker"
            marker.write_text("existing")
            bundles = installer["install_services"](root)
            self.assertEqual(bundles[0].name, "Look Up in Pick Up Words Anywhere (Word).workflow")
            self.assertNotEqual(bundles[0], bundles[1])
            # Existing user additions in an owned bundle survive the update.
            (bundles[0] / "Contents" / "marker").write_text("keep")
            self.assertEqual(installer["install_services"](root), bundles)
            self.assertEqual(marker.read_text(), "existing")
            self.assertEqual((bundles[0] / "Contents" / "marker").read_text(), "keep")
            for bundle, service in zip(bundles, installer["OFFICE_SERVICES"]):
                contents = bundle / "Contents"
                info = plistlib.loads((contents / "Info.plist").read_bytes())
                workflow = plistlib.loads((contents / "document.wflow").read_bytes())
                slot, = info["NSServices"]
                self.assertEqual(info["CFBundleIdentifier"], f"local.pick-up-words-anywhere.{service.host}-selection")
                self.assertEqual(slot["NSMenuItem"]["default"], bundle.stem)
                self.assertEqual(slot["NSRequiredContext"], {"NSApplicationIdentifier": service.application_id})
                self.assertEqual(slot["NSSendTypes"], ["public.utf8-plain-text"])
                meta = workflow["workflowMetaData"]
                self.assertEqual(meta["serviceApplicationBundleID"], service.application_id)
                self.assertEqual(meta["serviceInputTypeIdentifier"], "com.apple.Automator.text")
                self.assertEqual(meta["serviceOutputTypeIdentifier"], "com.apple.Automator.nothing")
                self.assertEqual(meta["serviceApplicationPath"], f"/Applications/Microsoft {service.application}.app")
                argv = shlex.split(workflow["actions"][0]["action"]["ActionParameters"]["COMMAND_STRING"])
                self.assertEqual(argv, ["exec", str(python), str(script), "--host", service.host])

    def test_conflicting_powerpoint_name_prevents_changes_to_either_service(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            word, powerpoint = installer["OFFICE_SERVICES"]
            contents = root / (powerpoint.menu_name + ".workflow") / "Contents"
            contents.mkdir(parents=True)
            foreign = plistlib.dumps({"CFBundleIdentifier": "other.local.workflow"})
            (contents / "Info.plist").write_bytes(foreign)
            with self.assertRaisesRegex(RuntimeError, "already uses that name"):
                installer["install_services"](root)
            self.assertFalse((root / (word.menu_name + ".workflow")).exists())
            self.assertEqual((contents / "Info.plist").read_bytes(), foreign)


if __name__ == "__main__":
    unittest.main()
