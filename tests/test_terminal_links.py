"""Terminal file-link recognition and routing tests without a SLATE window."""

from pathlib import Path
import re
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

from slate.terminal_links import TERMINAL_FILE_PATTERN, resolve_terminal_reference


class TerminalFileLinksTest(unittest.TestCase):
    """Exercise real project boundaries and simulated pointer/menu events."""

    def setUp(self) -> None:
        """Create an isolated project with nested, hidden and external files."""

        self.temporary = tempfile.TemporaryDirectory(prefix="slate-terminal-links-", dir="/tmp")
        self.root = Path(self.temporary.name) / "project"
        self.root.mkdir()
        (self.root / "public").mkdir()
        (self.root / "public/file.php").write_text("<?php\n// source\n")
        (self.root / "public/folder.php").mkdir()
        (self.root / ".hgignore").write_text("syntax: glob\n")
        self.outside = Path(self.temporary.name) / "outside.php"
        self.outside.write_text("private\n")
        (self.root / "external.php").symlink_to(self.outside)
        (self.root / "alias.php").symlink_to("public/file.php")
        (self.root / "loop.php").symlink_to("loop.php")

    def tearDown(self) -> None:
        """Remove only the temporary project and its test resources."""

        self.temporary.cleanup()

    def test_pattern_compiles_with_native_vte_matching_flags(self) -> None:
        """The actual VTE matcher accepts the pattern used by every terminal widget."""

        from slate.terminals import Vte, _PCRE2_MULTILINE
        self.assertIsNotNone(Vte.Regex.new_for_match(TERMINAL_FILE_PATTERN, -1, _PCRE2_MULTILINE))

    def test_sentence_matches_paths_and_lines_without_wrapping_punctuation(self) -> None:
        """The original reference format matches both links without swallowing prose."""

        text = ("Filtro del tema (public/wp-content/themes/cucireamacchina-v11/inc/shop/process-order-common.php:171) · "
                "Chiamata da WooCommerce (public/wp-content/plugins/woocommerce/includes/class-wc-order.php:354)")
        self.assertEqual([match.group() for match in re.finditer(TERMINAL_FILE_PATTERN, text)], [
            "public/wp-content/themes/cucireamacchina-v11/inc/shop/process-order-common.php:171",
            "public/wp-content/plugins/woocommerce/includes/class-wc-order.php:354",
        ])
        self.assertIsNone(re.search(TERMINAL_FILE_PATTERN, "https://example.com/public/file.php:171"))
        self.assertIsNone(re.search(TERMINAL_FILE_PATTERN, "12:34"))

    def test_existing_relative_absolute_hidden_and_alias_files_resolve_inside_root(self) -> None:
        """Source references support an optional column and preserve project confinement."""

        for reference in ("public/file.php:171", "public/file.php:171:5", "alias.php:171",
                          f"{self.root}/public/file.php:171"):
            with self.subTest(reference=reference):
                self.assertEqual(resolve_terminal_reference(str(self.root), reference),
                                 (str(self.root), "public/file.php", 171))
        self.assertEqual(resolve_terminal_reference(str(self.root), ".hgignore:2"),
                         (str(self.root), ".hgignore", 2))

    def test_missing_files_directories_traversal_external_links_and_invalid_lines_are_rejected(self) -> None:
        """A printed reference cannot navigate outside the project or into a non-file."""

        for reference in ("missing.php:1", "public/folder.php:1", "../outside.php:1", "external.php:1",
                          "loop.php:1", f"{self.outside}:1", "public/file.php:0",
                          "public/file.php:-2", "public/file.php:1234567890", "public/file.php:1;bad"):
            with self.subTest(reference=reference):
                self.assertIsNone(resolve_terminal_reference(str(self.root), reference))

    def test_plain_left_click_opens_file_instead_of_a_browser(self) -> None:
        """A valid hovered file uses the project callback without requiring Control."""

        from slate.terminals import TerminalManager
        terminal = MagicMock()
        terminal.hyperlink_check_event.return_value = None
        terminal.match_check_event.return_value = ("public/file.php:171", 2)
        owner = SimpleNamespace(on_open_file=MagicMock(), _on_terminal_uri_opened=MagicMock())
        with patch("slate.terminals.Gio.AppInfo.launch_default_for_uri_async") as browser:
            self.assertTrue(TerminalManager._on_terminal_button_press(
                owner, terminal, SimpleNamespace(button=1, state=0), ("repo", str(self.root))))
        owner.on_open_file.assert_called_once_with("repo", str(self.root), "public/file.php", 171)
        browser.assert_not_called()

    def test_invalid_file_click_is_not_consumed(self) -> None:
        """Invalid references remain available to the terminal's ordinary mouse handling."""

        from slate.terminals import TerminalManager
        terminal = MagicMock()
        terminal.hyperlink_check_event.return_value = None
        terminal.match_check_event.return_value = ("external.php:1", 2)
        owner = SimpleNamespace(on_open_file=MagicMock())
        self.assertFalse(TerminalManager._on_terminal_button_press(
            owner, terminal, SimpleNamespace(button=1, state=0), ("repo", str(self.root))))
        owner.on_open_file.assert_not_called()

    def test_context_menu_captures_file_and_dispatches_explicit_open(self) -> None:
        """Right-click exposes a usable Open file action for the hovered source reference."""

        from slate.terminals import TerminalManager
        manager = TerminalManager.__new__(TerminalManager)
        manager.on_open_file = MagicMock()
        manager.project_search_available = True
        terminal = MagicMock()
        terminal.hyperlink_check_event.return_value = None
        terminal.match_check_event.return_value = ("public/file.php:171", 2)
        items = [MagicMock() for _ in range(5)]
        with patch.object(manager, "_terminal_menu_item", side_effect=items) as factory, patch(
                "slate.terminals.Gtk.Menu"):
            manager._show_terminal_menu(terminal, SimpleNamespace(button=3), ("repo", str(self.root)))
        self.assertEqual(factory.call_args_list[0].args[0], "Open file")
        items[0].set_sensitive.assert_called_once_with(True)
        _signal, callback, reference = items[0].connect.call_args.args
        manager.on_open_file.assert_not_called()
        callback(items[0], reference)
        manager.on_open_file.assert_called_once_with("repo", str(self.root), "public/file.php", 171)

    def test_window_opens_originating_project_and_navigates_to_line(self) -> None:
        """An explicit link still targets its original project after another one is selected."""

        from slate.window import SlateWindow
        project = {"name": "repo", "path": str(self.root), "last_terminal": "codex-1"}
        document = MagicMock()
        owner = SimpleNamespace(config=SimpleNamespace(find_project=MagicMock(return_value=project)),
                                active_project_name="other", _activate=MagicMock(),
                                _open_experimental_file=MagicMock(return_value=document))
        SlateWindow._open_terminal_file(owner, "repo", str(self.root), "public/file.php", 171)
        owner._activate.assert_called_once_with(project, "codex-1", show_terminal=False)
        owner._open_experimental_file.assert_called_once_with("public/file.php", focus=True)
        document.experimental.set_mode.assert_called_once_with("code")
        document.experimental.focus_view.assert_called_once_with()
        document.goto_line_number.assert_called_once_with(171)

    def test_link_selects_editor_and_keeps_target_line_after_async_file_load(self) -> None:
        """A newly opened source must stay in Editor and apply its pending line after Gio loads it."""

        import time
        from gi.repository import Gtk, GLib
        from slate.editor import EditorDocument
        from slate.experimental_editor import ExperimentalEditor
        from slate.window import SlateWindow
        if not Gtk.init_check(None)[0]:
            self.skipTest("GTK display unavailable")
        text = "".join(f"line {number}\n" for number in range(1, 201))
        (self.root / "public/file.php").write_text(text)
        document = EditorDocument("repo", str(self.root), "public/file.php", 11, MagicMock(), MagicMock())
        presentation = ExperimentalEditor(document)
        document.experimental = presentation
        presentation.attach()
        presentation.base = text.replace("line 10\n", "old line 10\n")
        presentation.base_identity = (str(self.root), "public/file.php", "modified", None)
        presentation.set_mode("unified")
        project = {"name": "repo", "path": str(self.root)}
        owner = SimpleNamespace(config=SimpleNamespace(find_project=MagicMock(return_value=project)),
                                active_project_name="repo", _open_experimental_file=MagicMock(return_value=document))
        try:
            SlateWindow._open_terminal_file(owner, "repo", str(self.root), "public/file.php", 171)
            self.assertEqual(presentation.mode, "code")
            deadline = time.monotonic() + 3
            context = GLib.MainContext.default()
            while (document.initial_load_id is not None or document.loading) and time.monotonic() < deadline:
                context.iteration(False)
                time.sleep(0.005)
            self.assertFalse(document.loading)
            self.assertIsNone(document.initial_load_id)
            self.assertEqual(presentation.mode, "code")
            self.assertEqual(presentation.stack.get_visible_child_name(), "source")
            self.assertEqual(document.buffer.get_iter_at_mark(document.buffer.get_insert()).get_line(), 170)
        finally:
            document.close()
            document.destroy()

    def test_window_revalidates_symlink_and_project_root_after_menu_opens(self) -> None:
        """A menu captured earlier cannot bypass later filesystem or project-root changes."""

        from slate.window import SlateWindow
        project = {"name": "repo", "path": str(self.root)}
        owner = SimpleNamespace(config=SimpleNamespace(find_project=MagicMock(return_value=project)),
                                active_project_name="repo", _open_experimental_file=MagicMock())
        reference = resolve_terminal_reference(str(self.root), "public/file.php:171")
        (self.root / "public/file.php").unlink()
        (self.root / "public/file.php").symlink_to(self.outside)
        SlateWindow._open_terminal_file(owner, "repo", *reference)
        owner._open_experimental_file.assert_not_called()
        project["path"] = str(self.root.parent)
        SlateWindow._open_terminal_file(owner, "repo", str(self.root), "outside.php", 1)
        owner._open_experimental_file.assert_not_called()
