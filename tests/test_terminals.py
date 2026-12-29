"""Pure terminal naming and process-duration parser tests."""

import unittest
import os
import subprocess
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, call, patch

from gi.repository import Gdk, GLib, Gtk, Vte

from slate.processes import CommandResult
from slate.terminals import (
    PaneInfo,
    TerminalManager,
    codex_inline_command,
    is_codex_launcher_command,
    is_claude_launcher_command,
    project_history,
    session_name,
    slug,
)


class TerminalHelpersTest(unittest.TestCase):
    """Verify deterministic tmux identifiers and foreground age parsing."""

    def test_slug_is_normalized_and_bounded(self) -> None:
        """Names normalize exactly as required and respect component limits."""

        self.assertEqual(slug("Mio Sito!!!", 30), "mio-sito")
        self.assertEqual(len(slug("A" * 40, 30)), 30)
        self.assertEqual(session_name("Mio Sito", "Test Uno"), "mio-sito--test-uno")

    def test_foreground_duration_uses_process_group_leader(self) -> None:
        """The tty parser selects the leader of the foreground process group."""

        output = "100 10 10 20\n12 20 20 20\n11 21 20 20\n"
        self.assertEqual(TerminalManager._parse_foreground_duration(output), 12)

    def test_metadata_round_trip_is_delimiter_safe(self) -> None:
        """Orphan metadata safely preserves paths containing format delimiters."""

        value = "/tmp/a|b/à capo"
        encoded = TerminalManager._encode_metadata(value)
        self.assertNotIn("|", encoded)
        self.assertEqual(TerminalManager._decode_metadata(encoded), value)

    def test_project_history_is_external_and_stable(self) -> None:
        """History files remain outside working copies and use stable identities."""

        with patch.dict("os.environ", {"XDG_STATE_HOME": "/tmp/slate-state"}):
            history_path, fish_history_name = project_history("/tmp/repo/../repo", terminal_id="a" * 32)

        self.assertEqual(history_path.parent, Path("/tmp/slate-state/slate/history"))
        self.assertEqual(history_path.name, fish_history_name.removeprefix("slate_"))

    def test_status_labels_cannot_break_layout_or_inject_tmux_style(self) -> None:
        """Status metadata flattens whitespace, separators and style openers."""

        self.assertEqual(
            TerminalManager._status_label(" Progetto\n| #[rosso] "),
            "Progetto ¦ #［rosso]",
        )

    def test_history_identity_separates_projects_and_terminals(self) -> None:
        """Canonical aliases share history only for the same terminal identity."""

        with tempfile.TemporaryDirectory(prefix="slate-history-", dir="/tmp") as directory:
            root = Path(directory)
            project = root / "project"
            project.mkdir()
            alias = root / "alias"
            alias.symlink_to(project, target_is_directory=True)
            for terminal_id in ("a" * 32, "b" * 32):
                with self.subTest(terminal_id=terminal_id):
                    identity = project_history(str(project), terminal_id=terminal_id)
                    self.assertEqual(identity, project_history(str(alias), terminal_id=terminal_id))
                    self.assertNotEqual(identity, project_history(str(root / "other"), terminal_id=terminal_id))
            normal_path, normal_fish = project_history(str(project), terminal_id="a" * 32)
            other_path, other_fish = project_history(str(project), terminal_id="b" * 32)
            self.assertNotEqual(other_path, normal_path)
            self.assertNotEqual(other_fish, normal_fish)

    def test_spawn_passes_separate_history_to_tmux(self) -> None:
        """Only plain terminals receive shell and Fish history overrides."""

        with tempfile.TemporaryDirectory(prefix="slate-history-", dir="/tmp") as directory:
            with patch.dict(os.environ, {"XDG_STATE_HOME": directory}):
                for terminal_id in ("a" * 32, None):
                    with self.subTest(terminal_id=terminal_id):
                        terminal = MagicMock()
                        owner = SimpleNamespace(
                            tmux=("tmux", "-L", "slate-test-unused"),
                            initial_commands={}, spawn_cancellables={},
                            _on_spawned=MagicMock(),
                        )
                        TerminalManager._spawn_terminal(
                            owner, terminal, "repo/renamed", "repo", directory,
                            "renamed", directory, None, history_id=terminal_id,
                        )
                        argv = terminal.spawn_async.call_args.args[2]
                        if terminal_id is not None:
                            history, fish = project_history(directory, terminal_id=terminal_id)
                            self.assertIn(f"HISTFILE={history}", argv)
                            self.assertIn(f"fish_history={fish}", argv)
                        else:
                            self.assertNotIn("-e", argv)
                        self.assertEqual(argv[:3], list(owner.tmux))
                        self.assertEqual(owner.initial_commands, {})

    def test_bash_reopens_only_its_terminal_history(self) -> None:
        """Separate Bash processes persist and reload only their assigned per-terminal history."""

        # 2026-10-15: exercise real Bash history without startup files, GTK or
        # production tmux; explicit /tmp placement keeps artifacts out of repos.
        with tempfile.TemporaryDirectory(prefix="slate-history-", dir="/tmp") as directory:
            with patch.dict(os.environ, {"XDG_STATE_HOME": directory}):
                for terminal_id, entry in (("a" * 32, "echo first-marker"), ("b" * 32, "echo second-marker")):
                    history, _fish = project_history(directory, terminal_id=terminal_id)
                    history.parent.mkdir(parents=True, exist_ok=True)
                    env = {"PATH": os.defpath, "HOME": directory, "HISTFILE": str(history)}
                    subprocess.run(
                        ["bash", "--noprofile", "--norc", "-c",
                         'history -c; history -s "$1"; history -w', "slate-test", entry],
                        env=env, check=True, capture_output=True, timeout=10,
                    )
                for terminal_id, expected in (("a" * 32, "echo first-marker"), ("b" * 32, "echo second-marker")):
                    history, _fish = project_history(directory, terminal_id=terminal_id)
                    env = {"PATH": os.defpath, "HOME": directory, "HISTFILE": str(history)}
                    result = subprocess.run(
                        ["bash", "--noprofile", "--norc", "-c",
                         "history -c; history -r; history -w /dev/stdout"],
                        env=env, check=True, capture_output=True, text=True, timeout=10,
                    )
                    self.assertEqual(result.stdout.strip(), expected)

    def test_standard_paste_shortcuts_reach_vte_clipboard(self) -> None:
        """Ctrl+Shift+V and Shift+Insert paste without entering terminal text."""

        terminal = MagicMock()
        ctrl_shift_v = SimpleNamespace(
            keyval=Gdk.KEY_v,
            state=(
                Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.SHIFT_MASK
            ),
        )
        self.assertTrue(
            TerminalManager._on_terminal_key_press(terminal, ctrl_shift_v)
        )
        shift_insert = SimpleNamespace(
            keyval=Gdk.KEY_Insert,
            state=Gdk.ModifierType.SHIFT_MASK,
        )
        self.assertTrue(
            TerminalManager._on_terminal_key_press(terminal, shift_insert)
        )
        self.assertEqual(terminal.paste_clipboard.call_count, 2)

    def test_copy_shortcut_does_not_steal_plain_ctrl_c(self) -> None:
        """Only Ctrl+Shift+C copies, leaving plain Ctrl+C to the foreground process."""

        terminal = MagicMock()
        ctrl_shift_c = SimpleNamespace(
            keyval=Gdk.KEY_c,
            state=(
                Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.SHIFT_MASK
            ),
        )
        self.assertTrue(
            TerminalManager._on_terminal_key_press(terminal, ctrl_shift_c)
        )
        terminal.copy_clipboard_format.assert_called_once_with(Vte.Format.TEXT)
        plain_ctrl_c = SimpleNamespace(
            keyval=Gdk.KEY_c,
            state=Gdk.ModifierType.CONTROL_MASK,
        )
        self.assertFalse(
            TerminalManager._on_terminal_key_press(terminal, plain_ctrl_c)
        )

    def test_terminal_menu_exposes_shared_project_search(self) -> None:
        """The VTE context menu advertises and dispatches Ctrl+Shift+F."""

        manager = object.__new__(TerminalManager)
        manager.project_search_available = True
        manager.on_project_search = MagicMock()
        terminal = MagicMock()
        terminal.get_has_selection.return_value = True
        open_file_item = MagicMock()
        copy_item = MagicMock()
        copy_link_item = MagicMock()
        paste_item = MagicMock()
        search_item = MagicMock()
        menu = MagicMock()
        separator = object()
        with patch.object(
            TerminalManager,
            "_terminal_menu_item",
            side_effect=(open_file_item, copy_item, copy_link_item, paste_item, search_item),
        ) as item_factory:
            with patch("slate.terminals.Gtk.Menu", return_value=menu):
                with patch(
                    "slate.terminals.Gtk.SeparatorMenuItem",
                    return_value=separator,
                ):
                    manager._show_terminal_menu(terminal, None)

        self.assertEqual(
            item_factory.call_args_list[4].args,
            (
                "Project Search",
                "edit-find",
                Gdk.KEY_f,
                Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.SHIFT_MASK,
                "Project Search (Ctrl+Shift+F)",
            ),
        )
        search_item.set_sensitive.assert_called_once_with(True)
        copy_link_item.set_sensitive.assert_called_once_with(False)
        self.assertEqual(
            [call.args[0] for call in menu.append.call_args_list],
            [open_file_item, copy_item, copy_link_item, paste_item, separator, search_item],
        )
        manager._on_project_search_from_terminal_menu(search_item)
        manager.on_project_search.assert_called_once_with()

    def test_terminal_link_can_be_copied_without_selecting_its_text(self) -> None:
        """The contextual link action writes the hovered URL to the clipboard."""

        clipboard = MagicMock()
        with patch(
            "slate.terminals.Gtk.Clipboard.get", return_value=clipboard
        ):
            TerminalManager._copy_terminal_uri(
                MagicMock(), "https://example.com/docs"
            )

        clipboard.set_text.assert_called_once_with(
            "https://example.com/docs", -1
        )
        clipboard.store.assert_called_once_with()

    def test_click_opens_terminal_hyperlink_externally(self) -> None:
        """A direct click launches an OSC 8 hyperlink with the default application."""

        terminal = MagicMock()
        terminal.hyperlink_check_event.return_value = "https://example.com/docs"
        event = SimpleNamespace(
            button=1,
            state=0,
        )
        owner = SimpleNamespace(_on_terminal_uri_opened=MagicMock())
        with patch(
            "slate.terminals.Gio.AppInfo.launch_default_for_uri_async"
        ) as launch:
            consumed = TerminalManager._on_terminal_button_press(
                owner,
                terminal,
                event,
            )
        self.assertTrue(consumed)
        launch.assert_called_once_with(
            "https://example.com/docs",
            None,
            None,
            owner._on_terminal_uri_opened,
            "https://example.com/docs",
        )
        terminal.match_check_event.assert_not_called()

    def test_click_outside_terminal_url_remains_unhandled(self) -> None:
        """A click outside recognized links remains available to terminal programs."""

        terminal = MagicMock()
        terminal.hyperlink_check_event.return_value = None
        terminal.match_check_event.return_value = (None, -1)
        event = SimpleNamespace(button=1, state=0)
        owner = SimpleNamespace(_on_terminal_uri_opened=MagicMock())
        with patch(
            "slate.terminals.Gio.AppInfo.launch_default_for_uri_async"
        ) as launch:
            consumed = TerminalManager._on_terminal_button_press(
                owner,
                terminal,
                event,
            )
        self.assertFalse(consumed)
        launch.assert_not_called()

    def test_click_opens_matched_text_url_without_sentence_punctuation(self) -> None:
        """Textual URLs use VTE matches and discard adjacent sentence punctuation."""

        terminal = MagicMock()
        terminal.hyperlink_check_event.return_value = None
        terminal.match_check_event.return_value = ("https://example.com/help).", 1)
        event = SimpleNamespace(
            button=1,
            state=0,
        )
        owner = SimpleNamespace(_on_terminal_uri_opened=MagicMock())
        with patch(
            "slate.terminals.Gio.AppInfo.launch_default_for_uri_async"
        ) as launch:
            consumed = TerminalManager._on_terminal_button_press(
                owner,
                terminal,
                event,
            )
        self.assertTrue(consumed)
        self.assertEqual(launch.call_args.args[0], "https://example.com/help")

    def test_initial_command_is_fed_to_persistent_shell(self) -> None:
        """The Codex resume action writes one command followed by Enter."""

        terminal = MagicMock()
        TerminalManager._feed_initial_command(terminal, "codex resume")
        terminal.feed_child.assert_called_once_with(
            b"codex --no-alt-screen resume\n"
        )

    def test_codex_launchers_use_inline_screen_without_losing_overrides(self) -> None:
        """Old persisted resume commands upgrade while new ones stay unchanged."""

        old = "codex resume -c 'notify=[]'"
        new = "codex --no-alt-screen resume -c 'notify=[]'"
        self.assertEqual(codex_inline_command(old), new)
        self.assertEqual(codex_inline_command(new), new)
        self.assertTrue(is_codex_launcher_command(old))
        self.assertTrue(is_codex_launcher_command(new))
        self.assertFalse(is_codex_launcher_command("printf codex resume"))

    def test_codex_resume_overrides_keep_agent_metadata(self) -> None:
        """The configured Codex launcher remains labelled after VTE attachment."""

        command = "codex resume -c 'tui.notification_method=\"bel\"'"
        terminal = MagicMock()
        owner = SimpleNamespace(
            spawn_cancellables={"repo/codex-1": object()},
            initial_commands={"repo/codex-1": command},
            sessions={"repo/codex-1": "repo--codex-1"},
            _configure_server=MagicMock(),
            _set_metadata=MagicMock(),
            _feed_initial_command=MagicMock(),
            request_activity_refresh=MagicMock(),
            on_error=MagicMock(),
        )
        owner.terminals = {"repo/codex-1": terminal}
        owner.closing_keys = set()
        owner.shutting_down = False
        owner._key_for_terminal = TerminalManager._key_for_terminal.__get__(owner)
        TerminalManager._on_spawned(
            owner,
            terminal,
            123,
            None,
            ("repo/codex-1", "repo", "/tmp/repo", "codex-1"),
        )
        owner._set_metadata.assert_called_once_with(
            "repo--codex-1",
            "repo",
            "/tmp/repo",
            "codex-1",
            "Codex",
        )
        owner._feed_initial_command.assert_called_once_with(terminal, command)

    def test_claude_resume_overrides_keep_agent_metadata(self) -> None:
        """The configured Claude Code launcher remains labelled after VTE attachment."""

        command = "claude --resume"
        terminal = MagicMock()
        owner = SimpleNamespace(
            spawn_cancellables={"repo/claude-1": object()},
            initial_commands={"repo/claude-1": command},
            sessions={"repo/claude-1": "repo--claude-1"},
            _configure_server=MagicMock(),
            _set_metadata=MagicMock(),
            _feed_initial_command=MagicMock(),
            request_activity_refresh=MagicMock(),
            on_error=MagicMock(),
        )
        owner.terminals = {"repo/claude-1": terminal}
        owner.closing_keys = set()
        owner.shutting_down = False
        owner._key_for_terminal = TerminalManager._key_for_terminal.__get__(owner)
        TerminalManager._on_spawned(
            owner,
            terminal,
            123,
            None,
            ("repo/claude-1", "repo", "/tmp/repo", "claude-1"),
        )
        owner._set_metadata.assert_called_once_with(
            "repo--claude-1",
            "repo",
            "/tmp/repo",
            "claude-1",
            "Claude Code",
        )
        owner._feed_initial_command.assert_called_once_with(terminal, command)

    def test_existing_tmux_session_does_not_receive_persisted_command(self) -> None:
        """A live tmux session is attached without typing its launcher again."""

        terminal = object()
        owner = SimpleNamespace(
            session_checks={"repo/codex-1": object()},
            terminals={"repo/codex-1": terminal},
            shutting_down=False,
            closing_keys=set(),
            _server_absent=TerminalManager._server_absent,
            _error=TerminalManager._error,
            on_error=MagicMock(),
            _spawn_terminal=MagicMock(),
        )
        result = CommandResult(("tmux", "has-session"), 0, "", "")

        owner._key_for_terminal = TerminalManager._key_for_terminal.__get__(owner)
        TerminalManager._on_session_checked(
            owner,
            result,
            terminal,
            "repo/codex-1",
            "repo",
            "/tmp/repo",
            "codex-1",
            "/tmp/repo",
            "codex resume",
        )

        owner._spawn_terminal.assert_called_once_with(
            terminal,
            "repo/codex-1",
            "repo",
            "/tmp/repo",
            "codex-1",
            "/tmp/repo",
            None,
        )
        owner.on_error.assert_not_called()

    def test_missing_tmux_session_receives_persisted_command_once(self) -> None:
        """An absent tmux session queues its persisted launcher for VTE spawn."""

        terminal = object()
        owner = SimpleNamespace(
            session_checks={"repo/codex-1": object()},
            terminals={"repo/codex-1": terminal},
            shutting_down=False,
            closing_keys=set(),
            _server_absent=TerminalManager._server_absent,
            _error=TerminalManager._error,
            on_error=MagicMock(),
            _spawn_terminal=MagicMock(),
        )
        result = CommandResult(
            ("tmux", "has-session"), 1, "", "can't find session: repo--codex-1"
        )

        owner._key_for_terminal = TerminalManager._key_for_terminal.__get__(owner)
        TerminalManager._on_session_checked(
            owner,
            result,
            terminal,
            "repo/codex-1",
            "repo",
            "/tmp/repo",
            "codex-1",
            "/tmp/repo",
            "codex resume",
        )

        owner._spawn_terminal.assert_called_once_with(
            terminal,
            "repo/codex-1",
            "repo",
            "/tmp/repo",
            "codex-1",
            "/tmp/repo",
            "codex resume",
        )

    def test_global_tmux_options_are_batched_once(self) -> None:
        """Mouse and status configuration share one retained tmux invocation."""

        owner = SimpleNamespace(
            tmux=("tmux", "-L", "slate"),
            sessions={"repo/main": "repo--main"},
            status_bar_enabled=False,
            server_configured=False,
            server_configuring=False,
            server_configuration_dirty=False,
            _on_server_configured=MagicMock(),
        )
        owner._batched_tmux_argv = TerminalManager._batched_tmux_argv.__get__(owner)
        with patch("slate.terminals.run_async") as run:
            TerminalManager._configure_server(owner)
            TerminalManager._configure_server(owner)
        run.assert_called_once()
        argv = run.call_args.args[0]
        self.assertIn("mouse", argv)
        self.assertIn("=repo--main:", argv)
        status_target = argv.index("=repo--main:")
        self.assertEqual(
            argv[status_target - 2 : status_target + 3],
            ["set-option", "-t", "=repo--main:", "status", "off"],
        )
        self.assertIn("WheelUpPane", argv)
        self.assertIn("WheelDownPane", argv)
        self.assertEqual(argv.count("#{mouse_any_flag}"), 2)
        self.assertEqual(argv.count("send-keys -M"), 2)
        self.assertIn("status-left", argv)
        self.assertIn("#{@slate_agent_display}", " ".join(argv))
        self.assertTrue(owner.server_configuring)

    def test_codex_session_metadata_marks_node_launcher(self) -> None:
        """Codex terminals persist a label without renaming unrelated Node jobs."""

        owner = SimpleNamespace(
            tmux=("tmux", "-L", "slate"),
            status_bar_enabled=True,
            _encode_metadata=TerminalManager._encode_metadata,
            _status_label=TerminalManager._status_label,
            _ignore_metadata_result=MagicMock(),
        )
        owner._batched_tmux_argv = TerminalManager._batched_tmux_argv.__get__(owner)
        with patch("slate.terminals.run_async") as run:
            TerminalManager._set_metadata(
                owner, "repo--main", "Repo", "/tmp/repo", "main", "Codex"
            )
        run.assert_called_once()
        argv = run.call_args.args[0]
        self.assertIn("@slate_agent_display", argv)
        self.assertIn("Codex", argv)
        status_target = argv.index("status")
        self.assertEqual(
            argv[status_target - 2 : status_target + 2],
            ["-t", "=repo--main:", "status", "on"],
        )
        self.assertGreaterEqual(argv.count(";"), 4)

    def test_codex_pane_does_not_show_generic_running_process_dot(self) -> None:
        """The Codex marker hides only Codex, preserving other process activity."""

        self.assertFalse(PaneInfo("session", "node", 123, agent_display="Codex").active)
        self.assertFalse(PaneInfo("session", "codex", 123, agent_display="Codex").active)
        self.assertTrue(PaneInfo("session", "vim", 123, agent_display="Codex").active)
        self.assertTrue(PaneInfo("session", "node", 123).active)
        for command in ("node", "codex", "codex-linux", "vim"):
            self.assertTrue(PaneInfo("session", command, 123, agent_display="Codex").running_process)
        self.assertFalse(PaneInfo("session", "bash", 123, agent_display="Codex").running_process)

    def test_activity_query_reads_codex_marker_with_pane_command(self) -> None:
        """One tmux query provides both process and persisted agent identity."""

        owner = SimpleNamespace(tmux=("tmux", "-L", "slate"))
        captured: list[list[PaneInfo]] = []
        with patch("slate.terminals.run_async") as run:
            TerminalManager.query_panes(
                owner, captured.append, include_duration=False
            )
        argv, completed = run.call_args.args
        self.assertEqual(argv[:4], ["tmux", "-L", "slate", "list-panes"])
        self.assertIn("@slate_agent_display", argv[-1])

        completed(CommandResult(tuple(argv), 0, "repo--work|node|123|/dev/pts/9|Codex\n", ""))

        self.assertEqual(len(captured[0]), 1)
        self.assertEqual(captured[0][0].agent_display, "Codex")
        self.assertFalse(captured[0][0].active)

    def test_background_updates_all_terminals_and_restores_original_colors(self) -> None:
        """Change only the background and restore each original without touching ANSI colors."""

        manager = TerminalManager.__new__(TerminalManager)
        manager.terminals = {"first": MagicMock(), "second": MagicMock()}
        manager.set_background_color("#123abc")
        manager.set_background_color(None)
        for terminal in manager.terminals.values():
            selected, restored = terminal.set_color_background.call_args_list
            self.assertEqual(selected.args[0].to_string(), "rgb(18,58,188)")
            self.assertIs(restored.args[0], terminal.slate_default_background)
            terminal.set_default_colors.assert_not_called()

    def test_status_bar_setting_applies_to_existing_sessions(self) -> None:
        """Changing the preference updates tmux without rebuilding terminals."""

        owner = SimpleNamespace(
            sessions={"project/terminal": "project--terminal"},
            status_bar_enabled=False,
            server_configured=True,
            server_configuring=False,
            server_configuration_dirty=False,
            _configure_server=MagicMock(),
        )
        TerminalManager.set_status_bar_enabled(owner, True)
        self.assertTrue(owner.status_bar_enabled)
        self.assertFalse(owner.server_configured)
        owner._configure_server.assert_called_once_with()

    def test_show_focuses_terminal_after_tree_click_finishes(self) -> None:
        """Terminal focus is deferred until GTK completes the tree mouse event."""

        terminal = MagicMock()
        owner = SimpleNamespace(
            terminals={"repo/main": terminal},
            stack=MagicMock(),
            shutting_down=False,
            on_attention=MagicMock(),
        )
        with patch("slate.terminals.GLib.idle_add") as idle_add:
            self.assertTrue(TerminalManager.show(owner, "repo", "main"))
        owner.stack.set_visible_child_name.assert_called_once_with("repo/main")
        owner.on_attention.assert_called_once_with(terminal, False)
        idle_add.assert_called_once()
        terminal.grab_focus.assert_not_called()
        owner.stack.get_visible_child.return_value = terminal
        terminal.get_mapped.return_value = True
        terminal.is_sensitive.return_value = True
        self.assertFalse(idle_add.call_args.args[0]())
        terminal.grab_focus.assert_called_once_with()

    def test_deferred_focus_expires_after_content_or_terminal_changes(self) -> None:
        """A queued terminal focus never overrides an editor, preview, replacement or shutdown."""

        for change in ("hidden", "insensitive", "different-child", "replacement", "shutdown", "new-focus"):
            with self.subTest(change=change):
                terminal = MagicMock()
                window = MagicMock(spec=Gtk.Window)
                previous = MagicMock()
                window.get_focus.return_value = previous
                terminal.get_toplevel.return_value = window
                terminal.get_mapped.return_value = True
                terminal.is_sensitive.return_value = True
                owner = SimpleNamespace(terminals={"repo/main": terminal},
                                        stack=MagicMock(), on_attention=MagicMock(), shutting_down=False)
                owner.stack.get_visible_child.return_value = terminal
                with patch("slate.terminals.GLib.idle_add") as idle:
                    TerminalManager.show(owner, "repo", "main")
                if change == "hidden":
                    terminal.get_mapped.return_value = False
                elif change == "insensitive":
                    terminal.is_sensitive.return_value = False
                elif change == "different-child":
                    owner.stack.get_visible_child.return_value = MagicMock()
                elif change == "replacement":
                    owner.terminals["repo/main"] = MagicMock()
                elif change == "shutdown":
                    owner.shutting_down = True
                else:
                    window.get_focus.return_value = MagicMock(spec=Gtk.Entry)
                self.assertFalse(idle.call_args.args[0]())
                terminal.grab_focus.assert_not_called()

    def test_stale_spawn_and_session_check_preserve_replacement_state(self) -> None:
        """Callbacks for a removed widget cannot consume a replacement's launcher or token."""

        old, replacement = MagicMock(), MagicMock()
        token, check = object(), object()
        owner = SimpleNamespace(
            terminals={"repo/main": replacement}, shutting_down=False, closing_keys=set(),
            spawn_cancellables={"repo/main": token}, session_checks={"repo/main": check},
            initial_commands={"repo/main": "replacement launcher"},
            _configure_server=MagicMock(), _spawn_terminal=MagicMock(),
            _feed_initial_command=MagicMock(), on_error=MagicMock(),
        )
        owner._key_for_terminal = TerminalManager._key_for_terminal.__get__(owner)
        TerminalManager._on_spawned(owner, old, 123, None, ("repo/main", "repo", "/tmp/repo", "main"))
        TerminalManager._on_session_checked(owner, CommandResult((), 0, "", ""), old,
                                           "repo/main", "repo", "/tmp/repo", "main", "/tmp/repo", "old launcher")
        self.assertIs(owner.spawn_cancellables["repo/main"], token)
        self.assertIs(owner.session_checks["repo/main"], check)
        self.assertEqual(owner.initial_commands["repo/main"], "replacement launcher")
        owner._configure_server.assert_not_called()
        owner._spawn_terminal.assert_not_called()
        owner._feed_initial_command.assert_not_called()
        owner.on_error.assert_not_called()

    def test_failed_spawn_releases_cached_terminal_for_retry(self) -> None:
        """A failed VTE spawn keeps config reusable rather than retaining a dead cached widget."""

        terminal = MagicMock()
        owner = SimpleNamespace(
            terminals={"repo/main": terminal}, sessions={"repo/main": "repo--main"},
            spawn_cancellables={"repo/main": object()}, initial_commands={"repo/main": "codex resume"},
            shutting_down=False, closing_keys=set(), stack=MagicMock(), on_error=MagicMock(),
            on_attention=MagicMock(), request_activity_refresh=MagicMock(),
        )
        owner._key_for_terminal = TerminalManager._key_for_terminal.__get__(owner)
        TerminalManager._on_spawned(owner, terminal, -1, GLib.Error("spawn failed"),
                                    ("repo/main", "repo", "/tmp", "main"))
        self.assertEqual(owner.terminals, {})
        self.assertEqual(owner.sessions, {})
        self.assertEqual(owner.spawn_cancellables, {})
        owner.stack.remove.assert_called_once_with(terminal)
        owner.on_attention.assert_called_once_with(terminal, False)
        owner.on_error.assert_called_once()
        # A new selection takes the normal add path and receives the launcher
        # from project config again; it cannot return the failed widget early.
        owner.url_regex = MagicMock()
        owner.background_color = "#123abc"
        owner._apply_background = TerminalManager._apply_background.__get__(owner)
        owner._on_terminal_key_press = owner._on_terminal_button_press = MagicMock()
        owner._on_terminal_popup_menu = owner._on_terminal_child_exited = MagicMock()
        owner._on_terminal_bell = owner._on_terminal_focus_in = MagicMock()
        owner.session_checks = {}
        owner.tmux = ("tmux", "-L", "test")
        with patch("slate.terminals.Vte.Terminal", return_value=MagicMock()) as factory, patch(
                "slate.terminals.run_async", return_value=MagicMock()) as run:
            replacement = TerminalManager.add(owner, {"name": "repo", "path": "/tmp"}, "main", initial_command="codex resume")
        self.assertIsNot(replacement, terminal)
        self.assertEqual(replacement.set_color_background.call_args.args[0].to_string(), "rgb(18,58,188)")
        factory.assert_called_once_with()
        self.assertIs(owner.terminals["repo/main"], replacement)
        self.assertEqual(run.call_args.args[0], ["tmux", "-L", "test", "has-session", "-t", "=repo--main"])

    def test_spawn_completion_follows_pending_terminal_rename(self) -> None:
        """Renaming a starting terminal moves pending state and preserves its launcher."""

        terminal, token, check = MagicMock(), object(), object()
        owner = SimpleNamespace(
            terminals={"repo/main": terminal}, sessions={"repo/main": "repo--main"},
            initial_commands={"repo/main": "codex resume"},
            spawn_cancellables={"repo/main": token}, session_checks={"repo/main": check},
            shutting_down=False, closing_keys=set(), tmux=("tmux", "-L", "isolated-test"),
            stack=MagicMock(), _set_metadata=MagicMock(), request_activity_refresh=MagicMock(),
            _configure_server=MagicMock(), _feed_initial_command=MagicMock(), on_error=MagicMock(),
            _server_absent=TerminalManager._server_absent,
        )
        owner._key_for_terminal = TerminalManager._key_for_terminal.__get__(owner)
        callback = MagicMock()
        with patch("slate.terminals.run_async") as run:
            TerminalManager.rename(owner, "repo", "main", "renamed", callback)
            run.call_args.args[1](CommandResult((), 0, "", ""))
        self.assertIs(owner.spawn_cancellables["repo/renamed"], token)
        self.assertIs(owner.session_checks["repo/renamed"], check)
        TerminalManager._on_spawned(owner, terminal, 123, None, ("repo/main", "repo", "/tmp/repo", "main"))
        owner._feed_initial_command.assert_called_once_with(terminal, "codex resume")
        owner._set_metadata.assert_called_with("repo--renamed", "repo", "/tmp/repo", "renamed", "Codex")
        self.assertNotIn("repo/renamed", owner.spawn_cancellables)
        self.assertNotIn("repo/renamed", owner.initial_commands)

    def test_activity_events_share_one_hundred_millisecond_debounce(self) -> None:
        """Repeated foreground events reset one lightweight trailing timer."""

        owner = SimpleNamespace(
            activity_monitoring=True,
            terminals={"repo/main": object()},
            activity_dirty=False,
            activity_interval_id=None,
            activity_command=None,
            activity_debounce_id=None,
            ACTIVITY_DEBOUNCE_MS=100,
            _on_activity_debounce=MagicMock(),
            _cancel_activity_timers=MagicMock(),
        )
        with (
            patch("slate.terminals.GLib.timeout_add", side_effect=(41, 42)) as timeout,
            patch("slate.terminals.GLib.source_remove") as remove,
        ):
            TerminalManager.request_activity_refresh(owner)
            TerminalManager.request_activity_refresh(owner)
        self.assertTrue(owner.activity_dirty)
        self.assertEqual(timeout.call_count, 2)
        remove.assert_called_once_with(41)
        self.assertEqual(owner.activity_debounce_id, 42)

    def test_background_window_cancels_every_activity_timer(self) -> None:
        """Losing foreground activity stops debounce and interval scheduling."""

        owner = SimpleNamespace(
            shutting_down=False,
            activity_monitoring=True,
            activity_dirty=True,
            _cancel_activity_timers=MagicMock(),
            request_activity_refresh=MagicMock(),
        )
        TerminalManager.set_activity_monitoring(owner, False)
        self.assertFalse(owner.activity_monitoring)
        self.assertFalse(owner.activity_dirty)
        owner._cancel_activity_timers.assert_called_once_with()
        owner.request_activity_refresh.assert_not_called()

    def test_activity_completion_waits_five_seconds_without_overlap(self) -> None:
        """A completed pane query schedules its successor from completion time."""

        owner = SimpleNamespace(
            activity_command=object(),
            activity_monitoring=True,
            terminals={"repo/main": object()},
            activity_dirty=False,
            activity_interval_id=None,
            ACTIVITY_INTERVAL_MS=5000,
            _publish_activity=MagicMock(),
            _on_activity_interval=MagicMock(),
            request_activity_refresh=MagicMock(),
        )
        panes = []
        with patch("slate.terminals.GLib.timeout_add", return_value=77) as timeout:
            TerminalManager._activity_completed(owner, panes)
        owner._publish_activity.assert_called_once_with(panes)
        timeout.assert_called_once_with(5000, owner._on_activity_interval)
        self.assertEqual(owner.activity_interval_id, 77)

    def test_periodic_activity_tick_starts_one_query(self) -> None:
        """Each elapsed five-second interval starts one single-flight query."""

        owner = SimpleNamespace(
            activity_interval_id=55,
            activity_dirty=False,
            _start_activity_query=MagicMock(),
        )
        self.assertFalse(TerminalManager._on_activity_interval(owner))
        self.assertTrue(owner.activity_dirty)
        owner._start_activity_query.assert_called_once_with()

    def test_periodic_activity_query_never_requests_process_durations(self) -> None:
        """The five-second activity path cannot launch per-pane ps processes."""

        command = object()
        owner = SimpleNamespace(
            activity_monitoring=True,
            terminals={"repo/main": object()},
            activity_command=None,
            activity_dirty=True,
            query_panes=MagicMock(return_value=command),
            _activity_completed=MagicMock(),
        )
        TerminalManager._start_activity_query(owner)
        owner.query_panes.assert_called_once_with(
            owner._activity_completed,
            include_duration=False,
        )
        self.assertIs(owner.activity_command, command)

    def test_lazy_terminal_rename_accepts_an_unmaterialized_session(self) -> None:
        """Renaming config succeeds when no tmux server or VTE exists yet."""

        callback = MagicMock()
        owner = SimpleNamespace(
            tmux=("tmux", "-L", "slate"),
            terminals={},
            sessions={},
            on_error=MagicMock(),
            _server_absent=TerminalManager._server_absent,
            _error=TerminalManager._error,
            _set_metadata=MagicMock(),
            request_activity_refresh=MagicMock(),
        )
        with patch("slate.terminals.run_async") as run:
            TerminalManager.rename(owner, "Repo", "main", "work", callback)
        completed = run.call_args.args[1]
        completed(
            CommandResult(tuple(run.call_args.args[0]), 1, "", "no server running")
        )
        callback.assert_called_once_with(True)
        owner.on_error.assert_not_called()
        owner._set_metadata.assert_not_called()

    def test_claude_launchers_distinguish_sessions_from_maintenance_and_print_mode(self) -> None:
        """Only interactive Claude launchers receive agent metadata and icons."""

        for command in ("claude", 'claude "Analizza questo progetto"',
                        'claude --permission-mode default "Analizza questo progetto"',
                        'claude -- "--print"', "claude --resume", "claude -r session", "claude --continue",
                        "claude --resume --settings '{\"preferredNotifChannel\":\"terminal_bell\"}'"):
            with self.subTest(command=command):
                self.assertTrue(is_claude_launcher_command(command))
        for command in ("claude update", "claude auth login", "claude mcp list", "claude plugin list",
                        "claude doctor", "claude -p hello", "claude --resume --print",
                        "printf claude", "claude --resume '"):
            with self.subTest(command=command):
                self.assertFalse(is_claude_launcher_command(command))

    def test_claude_activity_dot_does_not_authorize_closing_its_process(self) -> None:
        """Claude hides the generic dot while retaining its live process lifecycle."""

        for command in ("claude", "node"):
            pane = PaneInfo("repo--claude-1", command, 123, agent_display="Claude Code")
            self.assertFalse(pane.active)
            self.assertTrue(pane.running_process)
        self.assertTrue(PaneInfo("repo--claude-1", "mc", 123, agent_display="Claude Code").active)
        self.assertTrue(PaneInfo("repo--plain", "node", 123).active)

    def test_claude_foreground_detection_rejects_other_node_apps_and_background_agents(self) -> None:
        """Native and npm Claude must lead the foreground group before receiving input."""

        for output in ("123 123 123 claude claude --resume\n",
                       "123 123 123 node node /opt/@anthropic-ai/claude-code/cli.js\n"):
            self.assertTrue(TerminalManager._foreground_is_claude(output))
        for output in ("123 123 123 node node /srv/app.js claude\n",
                       "123 123 456 claude claude\n456 456 456 vim vim file\n",
                       "123 123 123 codex codex resume\n"):
            self.assertFalse(TerminalManager._foreground_is_claude(output))

    def test_claude_rename_verifies_foreground_and_submits_after_paste_delay(self) -> None:
        """F2 submits /rename to Claude with an explicit Enter after checking its TTY twice."""

        owner = TerminalManager.__new__(TerminalManager)
        terminal = MagicMock()
        owner.terminals = {"Repo/Work two": terminal}
        owner.sessions = {"Repo/Work two": "repo--work-two"}
        owner.tmux = ("tmux", "-L", "slate")
        owner.query_panes = MagicMock()
        owner._claude_rename_sent = MagicMock()
        with patch("slate.terminals.run_async") as run, patch("slate.terminals.GLib.timeout_add") as timeout:
            owner.request_agent_rename("Repo", "Work two")
            owner.query_panes.call_args.args[0]([PaneInfo("repo--work-two", "claude", 123, "/dev/pts/9")])
            run.call_args.args[1](CommandResult((), 0, "123 123 123 claude claude --resume\n", ""))
            self.assertEqual(run.call_args.args[0][-2:], ["-l", "/rename Work two"])
            self.assertEqual(run.call_args.args[0][5], "=repo--work-two:")
            run.call_args.args[1](CommandResult((), 0, "", ""))
            self.assertEqual(run.call_count, 2)
            timeout.call_args.args[1]()
            run.call_args.args[1](CommandResult((), 0, "123 123 123 claude claude --resume\n", ""))
            self.assertEqual(run.call_args.args[0][-1], "Enter")
            self.assertEqual(run.call_count, 4)
        terminal.feed_child.assert_not_called()

    def test_claude_rename_never_submits_after_another_program_takes_foreground(self) -> None:
        """A delayed Enter cannot be sent to a replacement application or a different agent."""

        for replacement in ("123 123 123 node node /srv/app.js\n", "123 123 123 codex codex resume\n"):
            with self.subTest(replacement=replacement):
                owner = TerminalManager.__new__(TerminalManager)
                owner.terminals = {"Repo/work": MagicMock()}
                owner.sessions = {"Repo/work": "repo--work"}
                owner.tmux = ("tmux", "-L", "slate")
                owner.query_panes = MagicMock()
                with patch("slate.terminals.run_async") as run, patch("slate.terminals.GLib.timeout_add") as timeout:
                    owner.request_agent_rename("Repo", "work")
                    owner.query_panes.call_args.args[0]([PaneInfo("repo--work", "claude", 123, "/dev/pts/9")])
                    run.call_args.args[1](CommandResult((), 0, "123 123 123 claude claude\n", ""))
                    run.call_args.args[1](CommandResult((), 0, "", ""))
                    timeout.call_args.args[1]()
                    run.call_args.args[1](CommandResult((), 0, replacement, ""))
                    self.assertEqual(run.call_count, 3)

    def test_codex_rename_checks_foreground_before_sending_input(self) -> None:
        """F2 sends the slash command only to the still-attached Codex pane."""

        terminal = MagicMock()
        owner = TerminalManager.__new__(TerminalManager)
        owner.terminals = {"Repo/Work two": terminal}
        owner.sessions = {"Repo/Work two": "repo--work-two"}
        owner.tmux = ("tmux", "-L", "slate")
        owner.query_panes = MagicMock()
        owner._codex_rename_sent = MagicMock()
        with patch("slate.terminals.run_async") as run, patch(
            "slate.terminals.GLib.timeout_add"
        ) as timeout:
            TerminalManager.request_codex_rename(owner, "Repo", "Work two")
            panes_ready = owner.query_panes.call_args.args[0]
            pane = PaneInfo(
                "repo--work-two", "node", 123, "/dev/pts/9",
                agent_display="Codex",
            )
            self.assertFalse(pane.active)
            panes_ready([pane])
            self.assertEqual(
                run.call_args.args[0],
                ["ps", "-t", "pts/9", "-o", "pid=,pgid=,tpgid=,comm=,args="],
            )
            process_ready = run.call_args.args[1]
            process_ready(CommandResult((), 0, "123 123 123 node node /opt/@openai/codex/bin/codex.js\n", ""))
            self.assertEqual(
                run.call_args.args[0],
                ["tmux", "-L", "slate", "send-keys", "-t",
                 "=repo--work-two:", "-l", "/rename Work two"],
            )
            text_sent = run.call_args.args[1]
            text_sent(CommandResult((), 0, "", ""))
            timeout.assert_called_once()
            self.assertEqual(timeout.call_args.args[0], 250)
            self.assertEqual(run.call_count, 2)
            submit_after_delay = timeout.call_args.args[1]
            self.assertFalse(submit_after_delay())
            self.assertEqual(run.call_count, 3)
            submit_process_ready = run.call_args.args[1]
            submit_process_ready(CommandResult(
                (), 0, "123 123 123 node node /opt/@openai/codex/bin/codex.js\n", ""
            ))
            self.assertEqual(
                run.call_args.args[0],
                ["tmux", "-L", "slate", "send-keys", "-t",
                 "=repo--work-two:", "Enter"],
            )
        terminal.feed_child.assert_not_called()

    def test_codex_rename_does_not_submit_if_codex_exits_during_delay(self) -> None:
        """Delayed Enter never reaches a shell that replaced the Codex process."""

        terminal = MagicMock()
        owner = TerminalManager.__new__(TerminalManager)
        owner.terminals = {"Repo/work": terminal}
        owner.sessions = {"Repo/work": "repo--work"}
        owner.tmux = ("tmux", "-L", "slate")
        owner.query_panes = MagicMock()
        with patch("slate.terminals.run_async") as run, patch(
            "slate.terminals.GLib.timeout_add"
        ) as timeout:
            TerminalManager.request_codex_rename(owner, "Repo", "work")
            panes_ready = owner.query_panes.call_args.args[0]
            panes_ready([PaneInfo("repo--work", "node", 123, "/dev/pts/9")])
            process_ready = run.call_args.args[1]
            process_ready(CommandResult((), 0, "123 123 123 codex codex\n", ""))
            text_sent = run.call_args.args[1]
            text_sent(CommandResult((), 0, "", ""))
            submit_after_delay = timeout.call_args.args[1]
            self.assertFalse(submit_after_delay())
            submit_process_ready = run.call_args.args[1]
            submit_process_ready(CommandResult((), 0, "123 123 123 bash bash\n", ""))
            self.assertEqual(run.call_count, 3)

    def test_codex_rename_does_not_trust_stale_agent_marker(self) -> None:
        """A Codex marker alone cannot authorize input to an unrelated Node app."""

        terminal = MagicMock()
        owner = TerminalManager.__new__(TerminalManager)
        owner.terminals = {"Repo/work": terminal}
        owner.sessions = {"Repo/work": "repo--work"}
        owner.tmux = ("tmux", "-L", "slate")
        owner.query_panes = MagicMock()
        with patch("slate.terminals.run_async") as run:
            TerminalManager.request_codex_rename(owner, "Repo", "work")
            panes_ready = owner.query_panes.call_args.args[0]
            panes_ready([
                PaneInfo("repo--work", "node", 123, "/dev/pts/9",
                         agent_display="Codex")
            ])
            process_ready = run.call_args.args[1]
            process_ready(CommandResult((), 0, "123 123 123 node node /srv/app.js\n", ""))
            self.assertEqual(run.call_count, 1)
        terminal.feed_child.assert_not_called()

    def test_codex_rename_rejects_shell_metacharacters_in_title(self) -> None:
        """Unsafe chat names remain blocked after confirming an actual foreground agent."""

        owner = TerminalManager.__new__(TerminalManager)
        owner.on_error = MagicMock()
        owner.query_panes = MagicMock()
        owner.terminals = {"Repo/work; echo bad": MagicMock()}
        owner.sessions = {"Repo/work; echo bad": "repo--work-echo-bad"}
        with patch("slate.terminals.run_async") as run:
            owner.request_codex_rename("Repo", "work; echo bad")
            owner.query_panes.call_args.args[0]([PaneInfo("repo--work-echo-bad", "codex", 123, "/dev/pts/9")])
            run.call_args.args[1](CommandResult((), 0, "123 123 123 codex codex resume\n", ""))
            self.assertEqual(run.call_count, 1)
        owner.on_error.assert_called_once()

    def test_codex_rename_skips_a_different_pane_command(self) -> None:
        """The selected session cannot receive slash input while Vim owns it."""

        terminal = MagicMock()
        owner = SimpleNamespace(
            terminals={"Repo/work": terminal},
            sessions={"Repo/work": "repo--work"},
            query_panes=MagicMock(),
        )
        with patch("slate.terminals.run_async") as run:
            TerminalManager.request_codex_rename(owner, "Repo", "work")
            panes_ready = owner.query_panes.call_args.args[0]
            panes_ready([PaneInfo("repo--work", "vim", 123, "/dev/pts/9")])
            run.assert_not_called()
        terminal.feed_child.assert_not_called()

    def test_codex_rename_ignores_other_foreground_programs(self) -> None:
        """A remembered Codex launcher does not justify typing into another app."""

        self.assertFalse(TerminalManager._foreground_is_codex(
            "123 123 123 node node /srv/app.js codex\n"
        ))
        self.assertFalse(TerminalManager._foreground_is_codex(
            "123 123 456 codex codex\n456 456 456 vim vim file.txt\n"
        ))
        self.assertTrue(TerminalManager._foreground_is_codex(
            "123 123 123 codex codex resume\n"
        ))

    def test_lazy_terminal_close_still_targets_a_background_session(self) -> None:
        """Closing an unloaded row issues kill-session instead of returning early."""

        callback = MagicMock()
        owner = SimpleNamespace(
            tmux=("tmux", "-L", "slate"),
            terminals={},
            sessions={},
            initial_commands={},
            session_checks={},
            closing_keys=set(),
            stack=MagicMock(),
            on_attention=MagicMock(),
            on_error=MagicMock(),
            request_activity_refresh=MagicMock(),
        )
        with patch("slate.terminals.run_async") as run:
            TerminalManager.close(owner, "Repo", "main", callback)
        self.assertEqual(
            run.call_args.args[0][-3:], ["kill-session", "-t", "=repo--main"]
        )
        completed = run.call_args.args[1]
        completed(CommandResult(tuple(run.call_args.args[0]), 0, "", ""))
        callback.assert_called_once_with(True)

    def test_bell_attention_clears_only_when_terminal_regains_focus(self) -> None:
        """VTE bell and focus signals publish the matching attention states."""

        terminal = MagicMock()
        terminal.has_focus.return_value = False
        owner = SimpleNamespace(
            on_attention=MagicMock(), on_bell=MagicMock()
        )
        TerminalManager._on_terminal_bell(owner, terminal, "repo", "main")
        owner.on_bell.assert_called_once_with("repo", "main")
        owner.on_attention.assert_called_once_with(terminal, True)
        self.assertFalse(
            TerminalManager._on_terminal_focus_in(owner, terminal, MagicMock())
        )
        self.assertEqual(
            owner.on_attention.call_args_list,
            [
                unittest.mock.call(terminal, True),
                unittest.mock.call(terminal, False),
            ],
        )

    def test_bell_on_focused_terminal_does_not_request_attention(self) -> None:
        """A visible terminal cannot leave a redundant bell on its own row."""

        terminal = MagicMock()
        terminal.has_focus.return_value = True
        owner = SimpleNamespace(
            on_attention=MagicMock(), on_bell=MagicMock()
        )
        TerminalManager._on_terminal_bell(owner, terminal, "repo", "main")
        owner.on_bell.assert_called_once_with("repo", "main")
        owner.on_attention.assert_called_once_with(terminal, False)

    def test_ended_child_is_removed_and_reported(self) -> None:
        """A naturally ended tmux client cannot leave a dead Vte widget behind."""

        terminal = object()
        owner = SimpleNamespace(
            shutting_down=False,
            closing_keys=set(),
            terminals={"repo/main": terminal},
            sessions={"repo/main": "repo--main"},
            initial_commands={},
            session_checks={},
            spawn_cancellables={},
            stack=MagicMock(),
            on_exit=MagicMock(),
            on_attention=MagicMock(),
            server_configured=True,
            server_configuring=False,
            server_configuration_dirty=False,
            request_activity_refresh=MagicMock(),
        )
        TerminalManager._on_terminal_child_exited(owner, terminal, 0)
        self.assertEqual(owner.terminals, {})
        self.assertEqual(owner.sessions, {})
        owner.stack.remove.assert_called_once_with(terminal)
        owner.on_exit.assert_called_once_with("repo", "main", 0)

    def test_application_shutdown_ignores_child_exit_signal(self) -> None:
        """Deliberate app shutdown retains configured terminals for next launch."""

        terminal = object()
        owner = SimpleNamespace(
            shutting_down=True,
            closing_keys=set(),
            terminals={"repo/main": terminal},
            sessions={"repo/main": "repo--main"},
            initial_commands={},
            session_checks={},
            spawn_cancellables={},
            stack=MagicMock(),
            on_exit=MagicMock(),
            on_attention=MagicMock(),
            server_configured=True,
            server_configuring=False,
            server_configuration_dirty=False,
            request_activity_refresh=MagicMock(),
        )
        TerminalManager._on_terminal_child_exited(owner, terminal, 0)
        self.assertIn("repo/main", owner.terminals)
        owner.stack.remove.assert_not_called()
        owner.on_exit.assert_not_called()


if __name__ == "__main__":
    unittest.main()
