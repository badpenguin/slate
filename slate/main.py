"""GTK application bootstrap for SLATE."""

from __future__ import annotations

import os
import signal
import shutil
import sys
import tempfile
from pathlib import Path

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("Vte", "2.91")
from gi.repository import Gdk, Gio, GLib, Gtk  # noqa: E402

from .browser import WEBKIT_DEPENDENCY_ERROR
from .config import ConfigStore
from .instance import AlreadyRunningError, InstanceLock
from .preview import CMARK_DEPENDENCY_ERROR
from .profiles import parse_profile, prepare_profile
from .window import SlateWindow


_RESTART_EXIT_CODE = 75


def _quit_on_unix_signal(application: Gtk.Application) -> bool:
    """Release the GTK application promptly after terminal INT or TERM."""

    application.quit()
    return GLib.SOURCE_REMOVE


def _run_application(argv: list[str]) -> int:
    """Run one application with GLib-integrated terminal signal handling."""

    application = SlateApplication()
    # 2026-09-27: integrare i segnali Unix nel main loop evita che gli handler
    # Python restino in attesa quando GTK sta gestendo una lunga sequenza eventi.
    signal_sources = [
        GLib.unix_signal_add(
            GLib.PRIORITY_DEFAULT,
            signum,
            _quit_on_unix_signal,
            application,
        )
        for signum in (signal.SIGINT, signal.SIGTERM)
    ]
    try:
        result = application.run(argv)
        return _RESTART_EXIT_CODE if application.restart_requested is True else result
    finally:
        for source_id in signal_sources:
            if GLib.MainContext.default().find_source_by_id(source_id) is not None:
                GLib.source_remove(source_id)


class SlateApplication(Gtk.Application):
    """Own the sole workbench window and its single configuration store."""

    def __init__(self) -> None:
        """Register the single production or isolated SLATE application."""

        super().__init__(
            # 2026-08-18: l'override è riservato all'istanza agent-debug isolata;
            # il normale application ID continua a garantire l'attivazione D-Bus.
            application_id=os.environ.get(
                "SLATE_APPLICATION_ID",
                "it.slate.SLATE",
            ),
            flags=Gio.ApplicationFlags.FLAGS_NONE,
        )
        self.window: SlateWindow | None = None
        self.restart_requested = False

    def do_activate(self) -> None:
        """Create the window once or present the existing instance."""

        if self.window is None:
            load_stylesheet()
            self.window = SlateWindow(self, ConfigStore())
            self.window.connect("destroy", self._on_window_destroyed)
        self.window.present()

    def _on_window_destroyed(self, _window: Gtk.Window) -> None:
        """Release the window reference after its clean shutdown."""

        self.window = None


def validate_dependencies() -> bool:
    """Revalidate runtime dependencies inside the application process."""

    # 2026-08-17: SCM and feature-specific executables are optional; their
    # owning UI reports or disables unavailable operations without blocking SLATE.
    missing = [name for name in ("tmux",) if shutil.which(name) is None]
    if WEBKIT_DEPENDENCY_ERROR is not None:
        missing.append("typelib WebKit2 4.1")
    if CMARK_DEPENDENCY_ERROR is not None:
        missing.append("python3-cmarkgfm")
    if not missing:
        return True
    print(
        "Missing dependencies: " + ", ".join(missing),
        file=sys.stderr,
    )
    return False


def load_stylesheet() -> None:
    """Load hierarchy rules while retaining all system-theme colors."""

    screen = Gdk.Screen.get_default()
    if screen is None:
        return
    stylesheet = Path(__file__).with_name("style.css")
    provider = Gtk.CssProvider()
    try:
        provider.load_from_path(str(stylesheet))
    except GLib.Error as error:
        print(f"Failed to load stylesheet: {error}", file=sys.stderr)
        return
    Gtk.StyleContext.add_provider_for_screen(
        screen, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
    )


def _prepare_agent_debug(
    argv: list[str],
) -> tuple[list[str], tempfile.TemporaryDirectory[str] | None]:
    """Remove --agent-debug and isolate every mutable application namespace."""

    if "--agent-debug" not in argv:
        return argv, None
    clean_argv = [argument for argument in argv if argument != "--agent-debug"]
    debug_directory = tempfile.TemporaryDirectory(prefix="slate-agent-debug-")
    debug_pid = os.getpid()
    # 2026-08-16: la seconda istanza è sicura soltanto se config, D-Bus e tmux
    # non possono scrivere o collegarsi alle risorse dell'istanza principale.
    configured_path = os.environ.get("SLATE_CONFIG")
    inherited_profile = os.environ.pop("SLATE_PROFILE", None)
    production_config = Path.home() / ".config" / "slate" / "config.json"
    # 2026-11-16: i terminali ereditano il profilo della GUI; un agent-debug
    # avviato da lì deve copiarlo in temporaneo e non riusarne tmux o config.
    if inherited_profile and configured_path:
        production_config = Path(configured_path).expanduser()
    if (
        configured_path is None
        or Path(configured_path).expanduser().resolve() == production_config.resolve()
    ):
        debug_config = Path(debug_directory.name) / "config.json"
        if production_config.exists():
            shutil.copy2(production_config, debug_config)
        os.environ["SLATE_CONFIG"] = str(debug_config)
    if inherited_profile or os.environ.get("SLATE_TMUX_SOCKET", "slate") == "slate":
        os.environ["SLATE_TMUX_SOCKET"] = f"slate-agent-debug-{debug_pid}"
    if inherited_profile or os.environ.get("SLATE_APPLICATION_ID", "it.slate.SLATE") == "it.slate.SLATE":
        os.environ["SLATE_APPLICATION_ID"] = (
            f"it.slate.SLATE.AgentDebug.p{debug_pid}"
        )
    # 2026-08-17: WebKit usa le directory XDG per cookie, storage e cache;
    # uno smoke isolato non deve contaminare il profilo browser di produzione.
    os.environ["XDG_DATA_HOME"] = str(Path(debug_directory.name) / "data")
    os.environ["XDG_CACHE_HOME"] = str(Path(debug_directory.name) / "cache")
    # 2026-11-16: anche un debug avviato da un terminale di un profilo deve
    # usare browser temporanei, senza ereditare le sue directory persistenti.
    os.environ["SLATE_BROWSER_DATA"] = str(Path(debug_directory.name) / "data" / "slate" / "webkit")
    os.environ["SLATE_BROWSER_CACHE"] = str(Path(debug_directory.name) / "cache" / "slate" / "webkit")
    os.environ["SLATE_AGENT_DEBUG"] = "1"
    return clean_argv, debug_directory


def _restart_application(argv: list[str], debug_directory: str | None) -> None:
    """Replace the stopped GUI interpreter while preserving its runtime namespace."""

    # 2026-10-30: exec avviene soltanto dopo application.run e il rilascio del
    # lock: niente seconda GUI concorrente né nuovo server tmux. Il percorso
    # assoluto permette il riavvio dal checkout anche dopo il chdir del launcher.
    package_parent = str(Path(__file__).resolve().parent.parent)
    code = (
        f"import sys; sys.path.insert(0, {package_parent!r}); "
        "from slate.main import main; "
        f"raise SystemExit(main({argv!r}, restart_debug_directory={debug_directory!r}))"
    )
    options = ["-X", "faulthandler"] if os.environ.get("SLATE_DEBUG") else []
    os.execv(sys.executable, [sys.executable, *options, "-c", code])


def main(argv: list[str] | None = None, *, restart_debug_directory: str | None = None) -> int:
    """Validate dependencies, acquire the local lock and run GTK."""

    arguments = list(sys.argv if argv is None else argv)
    try:
        arguments, profile = parse_profile(arguments)
    except ValueError as error:
        print(str(error), file=sys.stderr)
        return 2
    if profile is not None:
        prepare_profile(profile)
    clean_argv, debug_directory = _prepare_agent_debug(arguments)
    agent_debug = debug_directory is not None or restart_debug_directory is not None
    if not validate_dependencies():
        if debug_directory is not None:
            debug_directory.cleanup()
        return 2
    instance_lock: InstanceLock | None = None
    if not agent_debug:
        try:
            instance_lock = InstanceLock.acquire()
        except AlreadyRunningError:
            # 2026-08-16: g_application_run gestisce anche unregister e cleanup
            # del client remoto; register()+activate() lasciava D-Bus registrato.
            return _run_application(clean_argv)
    try:
        result = _run_application(clean_argv)
        if result == _RESTART_EXIT_CODE:
            if instance_lock is not None:
                instance_lock.close()
                instance_lock = None
            # Il processo sostitutivo prende in carico la directory isolata;
            # exec non esegue i finally del processo sostituito.
            isolated_root = debug_directory.name if debug_directory is not None else restart_debug_directory
            _restart_application(clean_argv, isolated_root)
        return result
    finally:
        if instance_lock is not None:
            instance_lock.close()
        if debug_directory is not None:
            debug_directory.cleanup()
        elif restart_debug_directory is not None:
            shutil.rmtree(restart_debug_directory, ignore_errors=True)
