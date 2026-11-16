"""Verify persistent profile isolation without starting a SLATE window."""

import io
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from slate import launcher
from slate.config import ConfigStore
from slate.instance import AlreadyRunningError, InstanceLock
from slate.profiles import parse_profile, prepare_profile


class ProfileTest(unittest.TestCase):
    """Exercise arguments, real isolated config files and runtime lock ownership."""

    def setUp(self) -> None:
        """Confine all profile paths and environment mutations to a temporary home."""

        self.temporary = tempfile.TemporaryDirectory(prefix="slate-profiles-", dir="/tmp")
        self.root = Path(self.temporary.name)
        self.environment = patch.dict(os.environ, {
            "HOME": str(self.root), "XDG_RUNTIME_DIR": str(self.root / "runtime"),
        }, clear=True)
        self.environment.start()

    def tearDown(self) -> None:
        """Restore the original process environment and remove private test files."""

        self.environment.stop()
        self.temporary.cleanup()

    def test_parser_retains_debug_and_accepts_both_profile_spellings(self) -> None:
        """Profile arguments are removed before GTK parses remaining options."""

        self.assertEqual(parse_profile(["slate", "--profile", "screenshots", "--debug"]),
                         (["slate", "--debug"], "screenshots"))
        self.assertEqual(parse_profile(["slate", "--profile=demo-1"]), (["slate"], "demo-1"))
        self.assertEqual(parse_profile(["slate"]), (["slate"], None))

    def test_invalid_names_and_agent_debug_fail_before_fork(self) -> None:
        """Missing, duplicate and traversal profile names cannot reach the application."""

        for options in (["--profile"], ["--profile", "../personal"], ["--profile="],
                        ["--profile", "/tmp/demo"], ["--profile", "a b"], ["--profile", "x" * 65],
                        ["--profile=a", "--profile=b"], ["--profile=a", "--agent-debug"]):
            with self.subTest(options=options), patch.object(launcher, "_detach") as detach, patch.object(
                    launcher, "_run_application") as run, patch("sys.stderr", new_callable=io.StringIO):
                self.assertEqual(launcher.main(["slate", *options]), 2)
                detach.assert_not_called()
                run.assert_not_called()

    def test_named_profile_is_forwarded_through_normal_and_debug_launchers(self) -> None:
        """Persistent profiles use normal detach or explicit foreground diagnostics."""

        with patch.object(launcher, "_preflight_application", return_value=True), patch.object(
                launcher, "_detach", return_value=0) as detach:
            self.assertEqual(launcher.main(["slate", "--profile", "demo"]), 0)
            detach.assert_called_once_with(["slate", "--profile", "demo"])
        with patch.object(launcher, "_run_application", return_value=0) as run:
            self.assertEqual(launcher.main(["slate", "--debug", "--profile", "demo"]), 0)
            run.assert_called_once_with(["slate", "--profile", "demo"])

    def test_profile_starts_empty_and_persists_without_copying_personal_config(self) -> None:
        """A fresh screenshot profile never inherits projects from the personal JSON."""

        personal = self.root / ".config" / "slate" / "config.json"
        personal.parent.mkdir(parents=True)
        original = '{"projects": [{"name": "personal", "path": "/private/project"}]}'
        personal.write_text(original)
        os.environ["SLATE_CONFIG"] = str(personal)
        prepare_profile("screenshots")
        store = ConfigStore()
        self.assertEqual(store.path, personal.parent / "profiles" / "screenshots" / "config.json")
        self.assertEqual(store.data["projects"], [])
        store.data["settings"]["editor"]["font_size"] = 14
        store.save()
        prepare_profile("screenshots")
        self.assertEqual(ConfigStore().data["settings"]["editor"]["font_size"], 14)
        self.assertEqual(personal.read_text(), original)

    def test_profile_locks_coexist_with_personal_and_other_profiles(self) -> None:
        """The same profile has one owner while distinct namespaces can coexist."""

        personal = InstanceLock.acquire()
        first = None
        second = None
        try:
            prepare_profile("demo")
            first = InstanceLock.acquire()
            with self.assertRaises(AlreadyRunningError):
                InstanceLock.acquire()
            prepare_profile("other")
            second = InstanceLock.acquire()
            self.assertEqual(len({personal.path, first.path, second.path}), 3)
        finally:
            if second is not None:
                second.close()
            if first is not None:
                first.close()
            personal.close()

    def test_empty_or_relative_xdg_roots_use_absolute_defaults(self) -> None:
        """Missing, empty or relative XDG roots cannot place profile files in the working directory."""

        for value in (None, "", "relative", "../relative", "~/.config"):
            with self.subTest(value=value):
                for key in ("XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME", "XDG_RUNTIME_DIR"):
                    if value is None:
                        os.environ.pop(key, None)
                    else:
                        os.environ[key] = value
                prepare_profile("screenshots")
                expected = {
                    "SLATE_CONFIG": self.root / ".config/slate/profiles/screenshots/config.json",
                    "SLATE_BROWSER_DATA": self.root / ".local/share/slate/profiles/screenshots/webkit",
                    "SLATE_BROWSER_CACHE": self.root / ".cache/slate/profiles/screenshots/webkit",
                }
                self.assertEqual({key: Path(os.environ[key]) for key in expected}, expected)
                self.assertEqual(InstanceLock.default_path().parent, Path(tempfile.gettempdir()))
                ConfigStore().save()
                self.assertTrue(expected["SLATE_CONFIG"].is_file())

    def test_profile_resources_are_stable_separate_and_respect_xdg_roots(self) -> None:
        """Profiles isolate tmux and browser data without changing terminal XDG settings."""

        os.environ.update({"XDG_CONFIG_HOME": str(self.root / "config"),
                           "XDG_DATA_HOME": str(self.root / "data"),
                           "XDG_CACHE_HOME": str(self.root / "cache")})
        prepare_profile("demo")
        keys = ("SLATE_CONFIG", "SLATE_APPLICATION_ID", "SLATE_TMUX_SOCKET",
                "SLATE_INSTANCE_LOCK", "SLATE_BROWSER_DATA", "SLATE_BROWSER_CACHE")
        first = {key: os.environ[key] for key in keys}
        prepare_profile("demo")
        self.assertEqual(first, {key: os.environ[key] for key in keys})
        prepare_profile("other")
        for key in keys:
            self.assertNotEqual(first[key], os.environ[key])
        self.assertEqual(os.environ["XDG_DATA_HOME"], str(self.root / "data"))
        self.assertEqual(Path(first["SLATE_CONFIG"]), self.root / "config/slate/profiles/demo/config.json")
        self.assertEqual(Path(first["SLATE_BROWSER_DATA"]), self.root / "data/slate/profiles/demo/webkit")
        self.assertEqual(Path(first["SLATE_BROWSER_CACHE"]), self.root / "cache/slate/profiles/demo/webkit")
        self.assertEqual(Path(first["SLATE_INSTANCE_LOCK"]).parent, self.root / "runtime")
        from slate.browser import BrowserManager
        manager = BrowserManager(MagicMock(), MagicMock(), MagicMock(), MagicMock())
        self.assertEqual(str(manager.data_directory), os.environ["SLATE_BROWSER_DATA"])
        self.assertEqual(str(manager.cache_directory), os.environ["SLATE_BROWSER_CACHE"])
        self.assertIsNone(manager.context)

    def test_main_strips_profile_options_and_keeps_namespace_on_restart(self) -> None:
        """Bootstrap and restart retain the profile after removing its GTK-unknown flags."""

        from slate import main as application
        lock = MagicMock()
        observed = []

        def restarted(argv, temporary_root) -> None:
            """Record the restart boundary without replacing this test process."""

            observed.append((argv, temporary_root, os.environ["SLATE_PROFILE"], os.environ["SLATE_CONFIG"]))

        with patch.object(application, "validate_dependencies", return_value=True), patch.object(
                application.InstanceLock, "acquire", return_value=lock), patch.object(
                application, "_run_application", return_value=application._RESTART_EXIT_CODE) as run, patch.object(
                application, "_restart_application", side_effect=restarted):
            application.main(["slate", "--profile", "screenshots"])
        run.assert_called_once_with(["slate"])
        self.assertEqual(observed[0][:3], (["slate"], None, "screenshots"))
        self.assertIn("/profiles/screenshots/config.json", observed[0][3])
        lock.close.assert_called_once_with()

    def test_agent_debug_browser_paths_override_an_inherited_profile(self) -> None:
        """Temporary diagnostics never reuse a named profile's persistent browser data."""

        from slate.main import _prepare_agent_debug
        prepare_profile("demo")
        data = os.environ["SLATE_BROWSER_DATA"]
        original_socket = os.environ["SLATE_TMUX_SOCKET"]
        original_config = os.environ["SLATE_CONFIG"]
        _argv, directory = _prepare_agent_debug(["slate", "--agent-debug"])
        try:
            self.assertNotEqual(os.environ["SLATE_BROWSER_DATA"], data)
            self.assertNotEqual(os.environ["SLATE_CONFIG"], original_config)
            self.assertNotEqual(os.environ["SLATE_TMUX_SOCKET"], original_socket)
            self.assertTrue(os.environ["SLATE_BROWSER_DATA"].startswith(directory.name))
        finally:
            directory.cleanup()
