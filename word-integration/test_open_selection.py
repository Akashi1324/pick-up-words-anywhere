import io
import subprocess
import unittest
from unittest.mock import patch

import open_selection as word


class WordSelectionTest(unittest.TestCase):
    def test_powerpoint_uses_only_highlight_even_when_service_supplies_a_long_multiline_shape(self):
        for selected in ("lantern", "paper boat", "バナナ"):
            shape = ("PowerPoint sends every line in this box.\n" * 500 + selected + " more text").encode()
            captured = subprocess.CompletedProcess([], 0, (selected+"\n").encode(), b"")
            with patch.object(word, "existing_accessibility_selection", return_value=None), \
                    patch.object(word.subprocess, "run", return_value=captured), patch.object(word, "look_up_in_office") as lookup:
                word.lookup_from_service("powerpoint", io.BytesIO(shape))
                lookup.assert_called_once_with(selected, "powerpoint", word.PORT)

    def test_failed_powerpoint_selection_never_submits_the_supplied_shape(self):
        cases = [(1, b"", b"error (-1743)", "Automation"), (1, b"", b"error (-2700)", "Highlight"),
                 (1, b"", b"error (-1728)", "selection"), (0, b"\n", b"", "")]
        for code, value, reason, hint in cases:
            with patch.object(word, "existing_accessibility_selection", return_value=None), \
                    patch.object(word.subprocess, "run", return_value=subprocess.CompletedProcess([],code,value,reason)), \
                    patch.object(word, "look_up_in_office") as lookup, patch.object(word, "start_panel", return_value="panel"), \
                    patch.object(word, "show_card") as notice:
                word.lookup_from_service("powerpoint", io.BytesIO(b"could be a dictionary headword\n"))
                lookup.assert_not_called()
                self.assertIn(hint, notice.call_args.args[1]["body"])

    def test_accessible_highlight_needs_no_automation_prompt(self):
        with patch.object(word, "existing_accessibility_selection", return_value="バナナ\n".encode()), \
                patch.object(word.subprocess, "run") as script:
            self.assertEqual(word.selected_word("powerpoint", io.BytesIO("テストの単語はバナナです。".encode())), "バナナ")
            script.assert_not_called()

    def test_powerpoint_does_not_submit_a_selection_that_changed_after_invocation(self):
        with patch.object(word, "existing_accessibility_selection", return_value=b"other\n"), \
                patch.object(word, "look_up_in_office") as lookup, patch.object(word, "start_panel"), patch.object(word, "show_card"):
            word.lookup_from_service("powerpoint", io.BytesIO(b"We test a lantern in a sentence."))
            lookup.assert_not_called()

    def test_word_service_keeps_its_original_input_path(self):
        with patch.object(word.subprocess, "run") as script, patch.object(word, "look_up_in_office") as lookup:
            word.lookup_from_service("word", io.BytesIO(b"paper boat\n"))
            script.assert_not_called()
            lookup.assert_called_once_with("paper boat", "word", word.PORT)

    def test_powerpoint_releases_the_services_menu_before_reading_the_live_selection(self):
        supplied = io.BytesIO(b"Many words go here")
        with patch.object(word.subprocess, "Popen") as dispatch, patch.object(word, "lookup_from_service") as lookup:
            word.deliver_service("powerpoint", supplied)
            lookup.assert_not_called()
            argv = dispatch.call_args.args[0]
            self.assertEqual(argv[-3:], ["--host", "powerpoint", "--read-highlight"])
            self.assertEqual(dispatch.call_args.kwargs["stdout"], subprocess.DEVNULL)
            self.assertIs(dispatch.call_args.kwargs["stdin"], supplied)
            word.deliver_service("powerpoint", supplied, read_highlight=True)
            lookup.assert_called_once_with("powerpoint", supplied)
            dispatch.assert_called_once()

    def test_one_selected_word_and_automator_newline(self):
        for raw, expected in [(" バナナ\n", "バナナ"), ("ﾚﾓﾝ\r\n", "レモン"),
                              ("1/2カップ", "1/2カップ"), ("fold over", "fold over")]:
            self.assertEqual(word.read_selection(io.BytesIO(raw.encode())), expected)
        for invalid in ["用語\nです", "用語\n\n", "a\tb", "a\u2028b", "https://test.invalid",
                        "www.test.invalid", "", "語" * 121]:
            with self.assertRaises(ValueError, msg=invalid):
                word.read_selection(io.BytesIO(invalid.encode()))

    def test_wait_for_japanese_alone_then_post_once(self):
        token = "t" * 32
        cold = {"languages": {"ja": {"ready": False}}}
        ready = {"languages": {"en": {"ready": False}, "ja": {"ready": True}}, "csrf_token": token}
        saved = {"entry": {"id": 1, "date": "2000-01-04", "lang": "ja"}}
        with patch.object(word, "probe", side_effect=[cold, ready]), patch.object(word.time, "sleep"), \
                patch.object(word, "request", return_value=(200, saved)) as request:
            entry = word.lookup_entry("バナナ", 9876)
            request.assert_called_once_with(9876, "POST", "/api/lookup",
                                            {"word": "バナナ", "lookup_source": "word", "lang": "auto"}, token)
            self.assertEqual(entry, saved["entry"])

    def test_wrong_language_or_lost_response_never_repeats_the_post(self):
        with patch.object(word, "wait_for_service", return_value="token"):
            for result in [(200, {"entry": {"id": 1, "date": "2000-01-04", "lang": "en"}}), OSError()]:
                with patch.object(word, "request", side_effect=[result]) as request:
                    with self.assertRaisesRegex(RuntimeError, "confirm"):
                        word.lookup_entry("バナナ", 9876)
                    self.assertEqual(request.call_count, 1)

    def test_panel_started_before_single_lookup_and_display_failure_does_not_resave(self):
        operations = []
        entry = {"id": 4, "date": "2000-01-05", "lang": "en"}
        with patch.object(word, "start_panel", side_effect=lambda *_: operations.append("start") or "panel"), \
                patch.object(word, "lookup_entry", side_effect=lambda *_: operations.append("save") or entry), \
                patch.object(word, "show_card", side_effect=RuntimeError("closed")) as show:
            with self.assertRaisesRegex(RuntimeError, "was saved"):
                word.look_up_in_office("test", "word")
            self.assertEqual(operations, ["start", "save"])
            show.assert_called_once_with("panel", {"url": "http://127.0.0.1:8774/#entry=4&date=2000-01-05&lang=en"})

    def test_powerpoint_selects_the_saved_japanese_entry_with_one_post(self):
        saved = {"entry": {"id": 3, "date": "2000-01-05", "lang": "ja", "archive_warning": "Archive copy could not be refreshed"}}
        info = {"csrf_token": "x" * 32, "lookup_sources": ["word", "powerpoint"], "languages": {"ja": {"ready": True}}}
        with patch.object(word, "probe", return_value=info), patch.object(word, "start_panel", return_value="PPT") as panel, \
                patch.object(word, "request", return_value=(200, saved)) as request, patch.object(word, "show_card") as show:
            word.look_up_in_office("バナナ", "powerpoint", 9876)
            panel.assert_called_once_with("powerpoint", 9876)
            request.assert_called_once_with(9876, "POST", "/api/lookup",
                                            {"word": "バナナ", "lookup_source": "powerpoint", "lang": "auto"}, "x" * 32)
            show.assert_called_once_with("PPT", {"url": "http://127.0.0.1:9876/#entry=3&date=2000-01-05&lang=ja",
                                                  "archive_warning": "Archive copy could not be refreshed"})

    def test_powerpoint_recognizes_an_older_running_service_without_saving(self):
        with patch.object(word, "probe", return_value={"languages": {"en": {"ready": True}}}), patch.object(word, "request") as send:
            with self.assertRaisesRegex(RuntimeError, "Restart"):
                word.lookup_entry("test", 9876, "powerpoint")
            send.assert_not_called()

    def test_lookup_error_is_shown_in_the_same_window(self):
        with patch.object(word, "start_panel", return_value="panel"), \
                patch.object(word, "lookup_entry", side_effect=RuntimeError("Missing fixture headword")) as lookup, \
                patch.object(word, "show_card") as show:
            word.look_up_in_office("カップ", "word")
            lookup.assert_called_once_with("カップ", word.PORT, "word")
            show.assert_called_once_with("panel", {"title": "カップ", "body": "Missing fixture headword"})


if __name__ == "__main__":
    unittest.main()
