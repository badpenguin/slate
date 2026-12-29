"""Main three-column GTK window and application signal wiring."""

from __future__ import annotations

from functools import partial
import os
from pathlib import Path
import re
import shlex
import shutil
import sys
import uuid
from typing import Callable, Sequence

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gdk, GdkPixbuf, Gio, GLib, GObject, Gtk, Pango  # noqa: E402

from . import __version__
from .browser import BrowserManager, BrowserPage
from .config import (
    DEFAULT_EXTRA_COMMAND_ICON,
    ConfigStore,
    is_extra_command_icon,
    new_project_config,
)
from .editor_preferences import normalize_editor_appearance
from .editor import EditorDocument, EditorWorkspace
from .experimental_editor import ExperimentalEditor
from .file_manager import ProjectFileManager
from .panel import SCMPanel
from .preview import FilePreview
from .processes import CommandResult, run_async, spawn_detached
from .project_files import DirectoryInspection, ProjectFileOperations
from .repository_actions import (
    RepositoryCreateBranchDialog,
    RepositoryMergeBranchDialog,
    RepositoryMergeHeadsDialog,
    RepositoryPublishDialog,
    RepositorySwitchBranchDialog,
    RepositoryTagDialog,
)
from .project_limit import ProjectStatusLimit
from .project_availability import ProjectAvailability
from .repository_discovery import RepositoryDiscovery
from .repository_update import RepositoryUpdateDialog
from .repository_verify import RepositoryVerifyDialog, UnattendedRepositoryVerifier
from .scm.base import FileStatus, RepositoryRef, RepositorySyncStatus, SCM
from .scm.detect import is_normal_repository
from .scm.git import GitSCM
from .scm.hg import MercurialSCM
from .search import DefinitionSearch, ProjectSearch, SearchCompletion, SearchResult
from .settings import SettingsDialog
from .terminal_links import resolve_terminal_reference
from .terminals import (
    OrphanSession,
    PaneInfo,
    TerminalManager,
    is_codex_launcher_command,
    is_claude_launcher_command,
    session_name,
    slug,
    terminal_key,
)
from .watcher import RepoWatcher


_SidebarIdentity = tuple[str, str, str]

# 2026-08-21: il launcher Codex applica le notifiche native alla sola sessione,
# così SLATE riceve anche le richieste di input senza modifiche globali.
_CODEX_RESUME_COMMAND = (
    "codex --no-alt-screen resume"
    " -c 'notify=[]'"
    " -c 'tui.notifications=true'"
    " -c 'tui.notification_method=\"bel\"'"
    " -c 'tui.notification_condition=\"always\"'"
)


# 2026-11-15: il bell è limitato al launcher e non scrive configurazioni Claude
# globali o file nelle working copy; --resume apre il selettore del progetto.
_CLAUDE_RESUME_COMMAND = "claude --resume --settings '{\"preferredNotifChannel\":\"terminal_bell\"}'"


def _moved_sequence(
    values: Sequence[object], source: object, target: object, before: bool
) -> list[object] | None:
    """Return an effectively reordered sequence or None for an invalid/no-op move."""

    original = list(values)
    if source == target or source not in original or target not in original:
        return None
    reordered = list(original)
    # La sorgente va rimossa prima di calcolare l'indice finale, altrimenti uno
    # spostamento verso il basso risulta sfalsato di una posizione.
    reordered.remove(source)
    target_index = reordered.index(target)
    reordered.insert(target_index if before else target_index + 1, source)
    return reordered if reordered != original else None


def _project_casefold_name(project: dict) -> str:
    """Return a locale-independent case-insensitive project sorting key."""

    return project["name"].casefold()


class SlateWindow(Gtk.ApplicationWindow):
    """Coordinate projects, persistent terminals and local SCM status panels."""

    COL_TEXT = 0
    COL_KIND = 1
    COL_PROJECT = 2
    COL_ITEM = 3
    COL_ACTIVITY = 4
    COL_TOOLTIP = 5
    COL_ATTENTION = 6
    PROJECT_DRAG_TARGET = "application/x-slate-project-sidebar-row"
    PROJECT_DRAG_PAYLOAD = b"slate-project-sidebar-row"
    PROJECT_DRAG_ACTIONS = Gdk.DragAction.COPY | Gdk.DragAction.MOVE
    BROWSER_BELL_DEBOUNCE_MS = 250
    INACTIVE_WATCHER_EVICTION_MS = 60 * 60 * 1000

    def __init__(
        self,
        application: Gtk.Application,
        config: ConfigStore,
    ) -> None:
        """Build the workbench window for one application and configuration."""

        debug_suffix = " — AGENT DEBUG" if os.environ.get("SLATE_AGENT_DEBUG") else ""
        super().__init__(application=application, title=f"SLATE{debug_suffix}")
        # 2026-08-16: un file incluso nel pacchetto assegna un'identità stabile
        # alla finestra anche quando SLATE parte dal checkout e non da un .desktop.
        try:
            self.set_icon_from_file(str(Path(__file__).with_name("slate.svg")))
        except GLib.Error as error:
            print(f"Failed to load SLATE icon: {error}", file=sys.stderr)
        self.config = config
        # 2026-08-17: typed references keep mixed HG/Git runtime objects
        # isolated without changing the lazy per-project lifetime architecture.
        self.watchers: dict[tuple[str, RepositoryRef], RepoWatcher] = {}
        self.inactive_watcher_eviction_ids: dict[str, int] = {}
        self.evicted_watcher_projects: set[str] = set()
        self.scm_by_repository: dict[tuple[str, RepositoryRef], SCM] = {}
        self.snapshots: dict[
            tuple[str, RepositoryRef], tuple[list[FileStatus], str]
        ] = {}
        # 2026-08-18: conserviamo il valore già ricevuto dal tab Revisioni per
        # ripristinarne il riflesso sulla riga progetto dopo i rebuild UI.
        self.revision_counts: dict[str, int] = {}
        self.project_limit = ProjectStatusLimit(self._block_project_revisions, self._resume_project_revisions)
        self.repositories_by_project: dict[str, set[RepositoryRef]] = {}
        self.discovery_by_project: dict[str, RepositoryDiscovery] = {}
        self.scanned_projects: set[str] = set()
        self.ignored_by_repository: dict[tuple[str, RepositoryRef], set[str]] = {}
        self.active_project_name: str | None = None
        self.active_terminal_name: str | None = None
        self.active_editor_ref: tuple[str, str] | None = None
        self.restoring_tree = False
        self.restoring_selection = False
        self.selecting_context_row = False
        self.startup_inactive = True
        self.project_drag_candidate: tuple[
            _SidebarIdentity, Gtk.TreePath, int, int
        ] | None = None
        self.project_drag_source: _SidebarIdentity | None = None
        self.closing = False
        self.tray_icon: Gtk.StatusIcon | None = None
        self.tray_menu: Gtk.Menu | None = None
        self.repository_dialog: Gtk.Dialog | None = None
        self.unattended_verifier: UnattendedRepositoryVerifier | None = None
        self.unattended_verifier_key: tuple[str, RepositoryRef] | None = None
        self.unattended_verification_queue: list[tuple[str, RepositoryRef]] = []
        self.verified_projects: set[str] = set()
        self._terminate_started_at = 0
        self.attention_terminals: set[Gtk.Widget] = set()
        self.manual_attention: set[_SidebarIdentity] = set()
        self.browser_bell_timeout_id: int | None = None
        self.browser_bell_project_name: str | None = None
        # 2026-08-20: ripgrep abilita soltanto la ricerca progetto; la sua
        # assenza non deve impedire terminali, editor e SCM di avviarsi.
        self.search_available = shutil.which("rg") is not None
        self.project_file_operations = ProjectFileOperations()
        # 2026-08-16: un asset SLATE dedicato mantiene la campanella colorata e
        # leggibile anche quando il tema offre soltanto icone symbolic monocrome.
        self.attention_icon = GdkPixbuf.Pixbuf.new_from_file_at_scale(
            str(Path(__file__).with_name("bell.svg")), 16, 16, True
        )
        # 2026-08-19: the sidebar reuses the HeaderBar's bundled Incognito
        # artwork so the same browser mode never has two unrelated icons.
        self.incognito_icon = GdkPixbuf.Pixbuf.new_from_file_at_scale(
            str(Path(__file__).with_name("incognito.svg")), 16, 16, True
        )

        geometry = self.config.data["window"]
        self.set_default_size(geometry["width"], geometry["height"])
        if geometry["maximized"]:
            self.maximize()
        self.connect("delete-event", self._on_delete_event)
        self.connect("key-press-event", self._on_key_press)
        self.connect_after("button-press-event", self._on_window_button_press)
        self.set_titlebar(self._build_headerbar())

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.add(root)

        self.outer_paned = Gtk.Paned.new(Gtk.Orientation.HORIZONTAL)
        self.inner_paned = Gtk.Paned.new(Gtk.Orientation.HORIZONTAL)
        # 2026-08-16: un overlay unico consente alla preview di coprire sidebar
        # e terminale senza nascondere né ricostruire il pannello Revisioni.
        self.content_overlay = Gtk.Overlay()
        self.content_overlay.add(self.outer_paned)
        root.pack_start(self.content_overlay, True, True, 0)

        project_column = self._build_project_tree()
        self.terminal_stack = Gtk.Stack()
        self.terminal_stack.set_transition_type(Gtk.StackTransitionType.NONE)
        self.inactive_terminal = Gtk.Box()
        self.terminal_stack.add_named(self.inactive_terminal, "__inactive__")
        self.empty_terminal = self._build_empty_terminal()
        self.terminal_stack.add_named(self.empty_terminal, "__empty__")
        self.panel = SCMPanel(
            self._commit,
            self._open_diff,
            self._open_external,
            self._update_repository,
            self._open_repository_action,
            self._scan_active_project,
            self._reset_active_project_repositories,
            self._exclude_repository,
            self._preview_file,
            self._add_statuses,
            self._forget_statuses,
            self._revert_statuses,
            self._view_status,
            self._edit_status_internal,
            self._open_diff_editor_from_status,

            self._delete_status,
            self._delete_missing_statuses,
        )
        self.file_manager = ProjectFileManager(
            self._preview_project_file,
            self._view_project_file,
            self._edit_project_file_internal,

            self._new_project_file,
            self._new_project_directory,
            self._rename_project_file,
            self._open_terminal_in_project_directory,
            self._delete_project_file,
            self._save_file_manager_preferences,
            on_file_change=self._editor_resource_changed,
        )
        settings = self.config.data["settings"]
        self._update_tray_icon(bool(settings["general"]["close_to_tray"]))
        self.panel.set_font_size(settings["revisions"]["font_size"])
        self.file_manager.set_font_size(settings["files"]["font_size"])
        # 2026-08-16: lo stack centrale non espone tab; l'albero dei progetti è
        # l'unico selettore sia per i terminali sia per i pochi file di lavoro.
        self.editor_workspace = EditorWorkspace(
            self.terminal_stack,
            settings["editor"]["font_size"],
            self._persist_editor_state,
            self._show_file_error,
            self._on_editor_collection_changed,
            self._on_editor_state_changed,
            self._start_definition_search,
        )
        self.editor_workspace.set_appearance(settings["editor"])
        # 2026-08-17: il manager browser condivide soltanto lo stack centrale;
        # contesto WebKit e pagine restano lazy fino al click esplicito.
        self.browser_manager = BrowserManager(
            self.editor_workspace,
            self._on_browser_collection_changed,
            self._on_browser_state_changed,
            self._show_error,
        )
        # 2026-08-16: Revisioni e File condividono la terza colonna; la preview
        # conserva così tutta l'area delle prime due colonne senza comprimere UI.
        self.right_notebook = Gtk.Notebook()
        self.right_notebook.set_tab_pos(Gtk.PositionType.TOP)
        self.right_notebook.set_scrollable(False)
        self.changes_tab = Gtk.Label(label="Revisions")
        files_tab = Gtk.Label(label="Files")
        # 2026-08-16: margini sulle label aumentano l'area cliccabile verticale
        # conservando bordi, stati e rendering nativi del GtkNotebook.
        for tab in (self.changes_tab, files_tab):
            tab.set_margin_top(6)
            tab.set_margin_bottom(6)
        self.right_notebook.append_page(self.panel, self.changes_tab)
        self.right_notebook.append_page(self.file_manager, files_tab)
        # 2026-08-16: tab-expand distribuisce la larghezza della terza colonna
        # fra le due linguette native, evitando etichette minuscole a sinistra.
        for page in (self.panel, self.file_manager):
            self.right_notebook.child_set_property(page, "tab-expand", True)
            self.right_notebook.child_set_property(page, "tab-fill", True)
        self.right_notebook.connect("switch-page", self._on_right_page_changed)
        right_column = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        right_column.get_style_context().add_class("right-column")
        right_column.pack_start(self.right_notebook, True, True, 0)

        self.outer_paned.pack1(project_column, resize=False, shrink=False)
        self.outer_paned.pack2(self.inner_paned, resize=True, shrink=False)
        self.inner_paned.pack1(self.editor_workspace, resize=True, shrink=False)
        self.inner_paned.pack2(right_column, resize=False, shrink=False)
        self.outer_paned.set_position(self.config.data["pane_positions"][0])
        self.inner_paned.set_position(self.config.data["pane_positions"][1])
        self.preview = FilePreview(
            self._close_preview,
            self._start_definition_search,
            self._handle_file_preview_action,
        )
        self.preview.set_halign(Gtk.Align.START)
        self.preview.set_valign(Gtk.Align.FILL)
        self.content_overlay.add_overlay(self.preview)
        # 2026-08-20: la ricerca è una superficie opaca sopra tutte e tre le
        # colonne, così terminali ed editor vivi restano montati ma inaccessibili.
        self.project_search = ProjectSearch(
            self._close_project_search,
            self._view_project_file,
            self._edit_search_result_internal,

            self._can_open_search_result_meld,
            self._open_search_result_meld,
            self._start_definition_search,
        )
        self.project_search.set_halign(Gtk.Align.FILL)
        self.project_search.set_valign(Gtk.Align.FILL)
        self.content_overlay.add_overlay(self.project_search)
        self.definition_search: DefinitionSearch | None = None
        self.outer_paned.connect("notify::position", self._update_preview_geometry)
        self.inner_paned.connect("notify::position", self._update_preview_geometry)
        self.content_overlay.connect("size-allocate", self._update_preview_geometry)

        self.project_availability = ProjectAvailability(self._on_project_availability_changed)
        self.terminals = TerminalManager(
            self.terminal_stack,
            self._show_error,
            self._update_activity,
            self._on_terminal_exited,
            self._update_terminal_attention,
            self._queue_browser_bell_reload,
            self._show_project_search,
            self.search_available,
            bool(settings["terminal"]["status_bar"]),
            on_open_file=self._open_terminal_file,
            background_color=settings["terminal"].get("background_color"),
        )
        self.connect("notify::is-active", self._on_window_activity_changed)
        self.editor_workspace.restore(
            self.config.data["editor"], self.config.data["projects"]
        )
        # 2026-08-17: il restore registra soltanto metadati e righe; contesto,
        # WebView e richieste restano lazy fino alla selezione esplicita.
        self.browser_manager.restore(self.config.data["projects"])
        self._populate_projects()
        # 2026-08-17: startup remains neutral and repository watchers are lazy;
        # only an explicit project selection may activate terminals or run hg.
        self._show_inactive_workspace()
        self.show_all()
        # 2026-08-17: GTK may assign a cursor while mapping the populated tree;
        # keep startup selection blocked until those queued events are drained.
        GLib.idle_add(self._finish_inactive_startup)
        self.preview.hide()
        self.project_search.hide()
        self.empty_label.set_visible(not bool(self.config.data["projects"]))
        if self.config.error:
            GLib.idle_add(self._show_error, self.config.error)

    def _build_headerbar(self) -> Gtk.HeaderBar:
        """Create the native title bar with frequent and overflow actions."""

        header = Gtk.HeaderBar()
        header.set_title(
            "SLATE — AGENT DEBUG" if os.environ.get("SLATE_AGENT_DEBUG") else "SLATE"
        )
        header.set_show_close_button(True)
        header.get_style_context().add_class("slate-header")
        self.headerbar = header
        self._experimental_opening = False

        add_project = self._header_action_button(
            "New Project", "folder-new", self._on_add_project
        )
        add_terminal = self._header_action_button(
            "New Terminal", "utilities-terminal", self._on_add_terminal
        )
        add_command = self._header_action_button(
            "Execute", "system-run", self._on_add_command
        )
        command_menu = Gtk.MenuButton()
        command_menu.set_image(
            Gtk.Image.new_from_icon_name(
                "pan-down-symbolic",
                Gtk.IconSize.MENU,
            )
        )
        command_menu.get_image().set_pixel_size(12)
        command_menu.get_style_context().add_class("execute-command-arrow")
        command_menu.set_tooltip_text("Additional commands")
        command_menu.get_accessible().set_name("Additional commands")
        command_menu.set_no_show_all(True)
        execute_group = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        execute_group.get_style_context().add_class("linked")
        execute_group.pack_start(add_command, False, False, 0)
        execute_group.pack_start(command_menu, False, False, 0)
        resume_codex = self._header_action_button(
            "Codex",
            "system-run",
            self._on_resume_codex,
            icon_path=Path(__file__).with_name("codex.svg"),
        )
        resume_claude = self._header_action_button(
            "Claude Code", "system-run", self._on_resume_claude,
            icon_path=Path(__file__).with_name("claude.svg"),
        )
        add_browser = self._header_action_button(
            "Open URL", "web-browser", self._on_add_browser
        )
        add_private_browser = self._header_action_button(
            "Incognito",
            "user-invisible",
            self._on_add_private_browser,
            icon_path=Path(__file__).with_name("incognito.svg"),
        )
        search = self._header_action_button(
            "Project Search", "edit-find", self._on_project_search
        )
        search.set_tooltip_text("Project Search (Ctrl+Shift+F)")
        add_terminal.set_sensitive(False)
        add_command.set_sensitive(False)
        resume_codex.set_sensitive(False)
        resume_claude.set_sensitive(False)
        add_browser.set_sensitive(False)
        add_private_browser.set_sensitive(False)
        search.set_sensitive(False)
        if not self.search_available:
            search.set_tooltip_text(
                "Project Search (Ctrl+Shift+F) — unavailable: missing ripgrep (rg)"
            )
        self.add_terminal_button = add_terminal
        self.add_command_button = add_command
        self.extra_commands_button = command_menu
        self.resume_codex_button = resume_codex
        self.resume_claude_button = resume_claude
        self.add_browser_button = add_browser
        self.add_private_browser_button = add_private_browser
        self.search_button = search
        header.pack_start(add_project)
        # 2026-08-18: the separators expose the three action groups requested by
        # the user without adding another toolbar container or changing behavior.
        header.pack_start(Gtk.Separator(orientation=Gtk.Orientation.VERTICAL))
        header.pack_start(add_terminal)
        header.pack_start(execute_group)
        header.pack_start(resume_codex)
        header.pack_start(resume_claude)
        header.pack_start(Gtk.Separator(orientation=Gtk.Orientation.VERTICAL))
        header.pack_start(add_browser)
        header.pack_start(add_private_browser)

        overflow = Gtk.MenuButton()
        overflow.set_image(
            Gtk.Image.new_from_icon_name("open-menu-symbolic", Gtk.IconSize.BUTTON)
        )
        overflow.set_tooltip_text("More actions")
        overflow.get_accessible().set_name("More actions")
        menu = Gtk.Menu()
        version_item = Gtk.MenuItem(label=f"SLATE {__version__}")
        version_item.set_sensitive(False)
        settings_item = Gtk.MenuItem(label="Settings")
        settings_item.connect("activate", self._on_settings)
        orphans = Gtk.MenuItem(label="Orphan Sessions")
        orphans.connect("activate", self._on_orphans)
        menu.append(version_item)
        menu.append(Gtk.SeparatorMenuItem())
        menu.append(settings_item)
        menu.append(Gtk.SeparatorMenuItem())
        menu.append(orphans)
        menu.append(Gtk.SeparatorMenuItem())
        restart_item = Gtk.MenuItem(label="Restart")
        restart_item.connect("activate", self._on_restart)
        menu.append(restart_item)
        quit_item = Gtk.MenuItem(label="Quit")
        # L'uscita esplicita usa le stesse conferme della tray anche quando
        # la chiusura della finestra è configurata per nascondere l'app.
        quit_item.connect("activate", self._on_tray_quit)
        menu.append(quit_item)
        menu.show_all()
        overflow.set_popup(menu)
        header.pack_end(overflow)
        header.pack_end(search)
        self._set_extra_commands(
            self.config.data["settings"]["commands"]["items"]
        )
        return header

    def _set_extra_commands(self, commands: list[dict[str, str]]) -> None:
        """Rebuild and show the compact HeaderBar command popover when useful."""

        popover = Gtk.Popover.new(self.extra_commands_button)
        choices = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        choices.set_border_width(8)
        # 2026-08-21: veri pulsanti mantengono l'interazione del prototipo
        # approvato, mentre l'ordine deriva direttamente dalla configurazione.
        for item in commands:
            button = Gtk.Button()
            content = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
            content.pack_start(
                Gtk.Image.new_from_icon_name(item["icon"], Gtk.IconSize.BUTTON),
                False,
                False,
                0,
            )
            label = Gtk.Label(label=item["label"])
            label.set_xalign(0)
            content.pack_start(label, True, True, 0)
            button.add(content)
            button.set_hexpand(True)
            button.connect(
                "clicked",
                self._on_extra_command,
                item["command"],
                item["label"],
                item["icon"],
                popover,
            )
            choices.pack_start(button, False, False, 0)
        popover.add(choices)
        self.extra_commands_button.set_popover(popover)
        choices.show_all()
        execute_button = getattr(self, "add_command_button", None)
        if execute_button is not None:
            execute_style = execute_button.get_style_context()
            if commands:
                execute_style.add_class("execute-command-main")
            else:
                execute_style.remove_class("execute-command-main")
        if commands:
            self.extra_commands_button.show()
        else:
            self.extra_commands_button.hide()

    def _on_extra_command(
        self,
        _button: Gtk.Button,
        command: str,
        label: str,
        icon_name: str,
        popover: Gtk.Popover,
    ) -> None:
        """Create a persistent terminal from one configured popover button."""

        popover.popdown()
        self._create_terminal(command, name_prefix=label, icon_name=icon_name)

    def _on_settings(self, _item: Gtk.MenuItem) -> None:
        """Open the non-modal settings dialog over the current SLATE window."""

        dialog = SettingsDialog(
            self,
            self.config.data["settings"],
            self._update_font_setting,
            self._update_close_to_tray_setting,
            self._update_tmux_status_setting,

            self._update_extra_commands_setting,
            on_editor_appearance_change=self._update_editor_appearance,
            on_terminal_background_change=self._update_terminal_background,
        )
        dialog.show_all()


    def _editor_resource_changed(self, project_name: str, relative_path: str) -> None:
        """Invalidate used render resources from either SCM or supplemental file monitors."""

        # 2026-10-30: conservare la cache HTML finché non cambia una sua
        # dipendenza locale, usando il watcher già condiviso dal progetto.
        documents = [entry.document for entry in self.editor_workspace.editors.values()]
        if self.editor_workspace.preview_entry is not None:
            documents.append(self.editor_workspace.preview_entry.document)
        historical = getattr(self.editor_workspace, "historical_document", None)
        if historical is not None:
            documents.append(historical)
        for document in documents:
            if document is None or document.project_name != project_name:
                continue
            presentation = document.experimental
            if presentation is not None and getattr(presentation, "renderer", None) is not None:
                presentation.resource_changed(relative_path)

    def _configure_experimental(self, document: EditorDocument, status: FileStatus | None = None) -> None:
        """Attach one lazy presentation to the already registered physical document."""

        if document.experimental is None:
            document.experimental = ExperimentalEditor(document)
            # 2026-10-30: non esiste più un editor classico da preservare:
            # anche le schede ripristinate scelgono la vista prima di mostrarsi.
        presentation = document.experimental
        presentation.attach()
        scm = None
        relative = document.relative_path
        if status is not None:
            scm = self.scm_by_repository.get((document.project_name, RepositoryRef(status.repository, status.scm_type)))
            relative = status.path
        else:
            project_root = Path(document.root).resolve()
            physical = Path(document.path).resolve() if document.path else project_root / relative
            # Explicit file opening may precede repository discovery. Inspect
            # only ancestors, never start another recursive watcher or scan.
            parent = physical.parent
            while parent == project_root or project_root in parent.parents:
                kind = "hg" if is_normal_repository(parent, "hg") else (
                    "git" if is_normal_repository(parent, "git") else None)
                if kind is not None:
                    scm = MercurialSCM(str(parent)) if kind == "hg" else GitSCM(str(parent))
                    relative = physical.relative_to(parent).as_posix()
                    break
                if parent == project_root:
                    break
                parent = parent.parent
            found = self._search_result_status(document.relative_path) if document.project_name == self.active_project_name else None
            if found is not None:
                _repository, status = found
        presentation.configure_base(scm, relative, status.state if status else None, status.source_path if status else None)

    def _open_terminal_file(self, project_name: str, root: str, relative: str, line: int) -> None:
        """Open a clicked terminal reference in its project and navigate to its source line."""

        project = self.config.find_project(project_name)
        if project is None:
            return
        # 2026-11-23: ricontrollare root e symlink dopo il menu: il file può
        # essere stato sostituito e la selezione corrente può essere un altro progetto.
        reference = resolve_terminal_reference(project["path"], f"{relative}:{line}")
        if reference is None or reference[0] != root:
            return
        if self.active_project_name != project_name:
            self._activate(project, project.get("last_terminal") or "", show_terminal=False)
        document = self._open_experimental_file(reference[1], focus=True)
        if document is not None:
            # 2026-11-23: un riferimento sorgente richiede Editor, non la
            # modalità diff precedente o il default scelto al caricamento.
            document.experimental.set_mode("code")
            document.experimental.focus_view()
            document.goto_line_number(line)

    def _open_experimental_file(self, relative_path: str, status: FileStatus | None = None,
                                focus: bool = False) -> EditorDocument | None:
        """Open from either sidebar, preserving its keyboard ownership on selection."""

        project = self.config.find_project(self.active_project_name or "")
        path = self._project_file_path(relative_path)
        if project is None or path is None or not os.path.isfile(path):
            return None
        mime, _uncertain = Gio.content_type_guess(path, None)
        # 2026-10-30: application/octet-stream indica anche nomi senza MIME
        # noto (.hgignore, .gitignore, .env). La validazione UTF-8, NUL e size
        # del loader asincrono distingue il testo dai binari senza whitelist di nomi.
        # 2026-11-06: il MIME decide la preview automatica; Edit esplicito
        # deve poter aprire anche SVG/M3U testuali. Il loader controlla i byte.
        if not focus and (mime.startswith(("image/", "audio/", "video/"))
                          or mime in {"application/pdf", "application/zip"}):
            return None
        focused = self.get_focus()
        self._experimental_opening = True
        try:
            self._close_preview()
            if focus:
                document = self.editor_workspace.open_file(project["name"], project["path"], relative_path, focus=False)
            else:
                document = self.editor_workspace.open_preview(project["name"], project["path"], relative_path)
        finally:
            self._experimental_opening = False
        self._configure_experimental(document, status)
        self.active_editor_ref = document.reference
        if focus:
            self._select_tree_row(project["name"], document.relative_path, "editor")
            document.experimental.focus_editor()
        elif focused is not None and focused.get_mapped() and focused.is_sensitive():
            focused.grab_focus()
        return document

    def _open_experimental_history(self, status: FileStatus) -> None:
        """Present a removed file as immutable history instead of creating a working copy."""

        project = self.config.find_project(self.active_project_name or "")
        relative = self._workspace_repository_path(status.repository, status.path)
        if project is None or self._project_file_path(relative) is None:
            return
        # A dirty editor for a deleted file owns its existing conflict choices,
        # even when strict path lookup can no longer resolve the deleted target.
        target = str((Path(project["path"]) / relative).resolve())
        for entry in self.editor_workspace.editors.values():
            document = entry.document
            if document is not None and document.project_name == project["name"] and document.path == target:
                self._close_preview()
                self.editor_workspace.set_visible_child(document)
                self.editor_workspace.active_ref = document.reference
                self._configure_experimental(document, status)
                return
        self._close_preview()
        document = self.editor_workspace.open_historical(project["name"], project["path"], relative)
        document.history_status = status
        self._configure_experimental(document, status)

    def _update_close_to_tray_setting(self, enabled: bool) -> None:
        """Persist close behavior and immediately synchronize the tray icon."""

        self.config.data["settings"]["general"]["close_to_tray"] = enabled
        self._update_tray_icon(enabled)
        self.config.save()

    def _update_tray_icon(self, enabled: bool) -> None:
        """Create or hide the native GTK notification-area icon."""

        if enabled and self.tray_icon is None:
            # 2026-09-28: Gtk.StatusIcon uses Cinnamon's native legacy tray
            # support and avoids adding an AppIndicator runtime dependency.
            icon = Gtk.StatusIcon.new_from_file(
                str(Path(__file__).with_name("slate.svg"))
            )
            application_label = f"SLATE {__version__}"
            icon.set_title(application_label)
            icon.set_tooltip_text(application_label)
            icon.connect("activate", self._on_tray_activate)
            icon.connect("popup-menu", self._on_tray_popup_menu)
            self.tray_icon = icon
            menu = Gtk.Menu()
            version_item = Gtk.MenuItem(label=application_label)
            version_item.set_sensitive(False)
            show_item = Gtk.MenuItem(label="Show SLATE")
            quit_item = Gtk.MenuItem(label="Quit")
            show_item.connect("activate", self._on_tray_show)
            quit_item.connect("activate", self._on_tray_quit)
            menu.append(version_item)
            menu.append(Gtk.SeparatorMenuItem())
            menu.append(show_item)
            menu.append(Gtk.SeparatorMenuItem())
            menu.append(quit_item)
            menu.show_all()
            self.tray_menu = menu
            return
        if not enabled and self.tray_icon is not None:
            self.tray_icon.set_visible(False)
            self.tray_icon = None
            if self.tray_menu is not None:
                self.tray_menu.destroy()
                self.tray_menu = None

    def _on_tray_activate(self, _icon: Gtk.StatusIcon) -> None:
        """Restore and focus the hidden SLATE window from its tray icon."""

        self.show()
        self.present()

    def _on_tray_popup_menu(
        self, icon: Gtk.StatusIcon, button: int, activate_time: int
    ) -> None:
        """Expose explicit restore and safe shutdown actions in the tray."""

        if self.tray_menu is not None:
            self.tray_menu.popup(
                None,
                None,
                Gtk.StatusIcon.position_menu,
                icon,
                button,
                activate_time,
            )

    def _on_tray_show(self, _item: Gtk.MenuItem) -> None:
        """Restore SLATE from the tray menu."""

        self.show()
        self.present()

    def _on_restart(self, _item: Gtk.MenuItem) -> None:
        """Resolve unsaved files before restarting only the GUI process."""

        if self.closing:
            return
        self.closing = True
        self.editor_workspace.request_close_all(self._after_restart_editors)

    def _after_restart_editors(self, proceed: bool) -> None:
        """Save UI state and retain every tmux session after editor approval."""

        if not proceed:
            self.closing = False
            return
        # 2026-10-30: Restart conserva anche le shell inattive; non passa dalla
        # scelta di uscita né dal ritiro delle shell che ne terminerebbe alcune.
        self._save_window_state()
        self.terminals.begin_shutdown()
        self.get_application().restart_requested = True
        self._final_destroy()

    def _on_tray_quit(self, _item: Gtk.MenuItem) -> None:
        """Start the existing protected shutdown flow from the tray menu."""

        self._request_close()

    def _update_font_setting(self, section: str, font_size: int) -> None:
        """Apply and persist one supported list-font setting immediately."""

        # 2026-08-16: la mappa esplicita impedisce a una categoria UI inattesa
        # di creare chiavi arbitrarie nella configurazione unica di SLATE.
        targets = {
            "revisions": self.panel,
            "files": self.file_manager,
            "editor": self.editor_workspace,
        }
        target = targets.get(section)
        if target is None or not 8 <= font_size <= 32:
            return
        self.config.data["settings"][section]["font_size"] = font_size
        target.set_font_size(font_size)
        self.config.save()

    def _update_editor_appearance(self, values: dict) -> None:
        """Persist validated editor colors and scheme, applying them without recreating documents."""

        appearance = normalize_editor_appearance(values)
        editor = self.config.data["settings"]["editor"]
        if all(editor.get(key) == value for key, value in appearance.items()):
            return
        editor.update(appearance)
        self.editor_workspace.set_appearance(appearance)
        self.config.save()

    def _update_terminal_background(self, color: str | None) -> None:
        """Persist the global terminal background and update existing VTE widgets."""

        self.config.data["settings"]["terminal"]["background_color"] = color
        self.terminals.set_background_color(color)
        self.config.save()

    def _update_tmux_status_setting(self, enabled: bool) -> None:
        """Persist and immediately apply the dedicated tmux status visibility."""

        self.config.data["settings"]["terminal"]["status_bar"] = enabled
        self.terminals.set_status_bar_enabled(enabled)
        self.config.save()


    def _update_extra_commands_setting(
        self, commands: list[dict[str, str]]
    ) -> None:
        """Persist validated extra commands and rebuild their HeaderBar buttons."""

        if not isinstance(commands, list) or len(commands) > 32:
            return
        labels: set[str] = set()
        for item in commands:
            if not isinstance(item, dict):
                return
            label = item.get("label")
            command = item.get("command")
            icon = item.get("icon")
            if (
                not isinstance(label, str)
                or not 1 <= len(label) <= 80
                or label.casefold() in labels
                or not isinstance(command, str)
                or not 1 <= len(command) <= 4096
                or any(char in label or char in command for char in "\r\n\0")
                or not is_extra_command_icon(icon)
            ):
                return
            try:
                if not shlex.split(command, posix=True):
                    return
            except ValueError:
                return
            labels.add(label.casefold())
        snapshot = [dict(item) for item in commands]
        if self.config.data["settings"]["commands"]["items"] == snapshot:
            return
        # 2026-08-21: salvataggio e ricostruzione immediata fanno sì che il
        # menu rispecchi sempre la pagina impostazioni senza riavviare SLATE.
        self.config.data["settings"]["commands"]["items"] = snapshot
        self.config.save()
        self._set_extra_commands(snapshot)

    def _persist_editor_state(
        self,
        tabs: list[dict[str, str]],
        active_tab: dict[str, str] | None,
    ) -> None:
        """Persist open editor identities and the visible editor in one config."""

        state = {"tabs": tabs, "active_tab": active_tab}
        if self.config.data.get("editor") == state:
            return
        self.config.data["editor"] = state
        self.config.save()

    def _restore_sidebar_without_activation(self, project_name: str, item_value: str, kind: str) -> None:
        """Restore a surviving sidebar row without changing the visible central surface."""

        # 2026-11-06: la ricostruzione del modello non è una scelta dell'utente;
        # il segnale changed non deve riattivare terminali o chiudere overlay.
        previous = self.restoring_tree
        self.restoring_tree = True
        try:
            self._select_tree_row(project_name, item_value, kind)
        finally:
            self.restoring_tree = previous

    def _on_editor_collection_changed(self) -> None:
        """Rebuild sidebar rows after an editor is opened or closed."""

        if not hasattr(self, "project_store") or not hasattr(self, "terminals"):
            return
        visible_editor = self.editor_workspace.current_editor()
        visible_browser = self.browser_manager.current_page()
        active_ref = (
            visible_editor.reference
            if visible_editor is not None
            else self.active_editor_ref
        )
        previous_orders = {
            project["name"]: tuple(
                (item.get("kind", ""), item.get("value", ""))
                for item in project.setdefault("item_order", [])
            )
            for project in self.config.data["projects"]
        }
        self._populate_projects()
        if getattr(self, "_experimental_opening", False):
            return
        current_orders = {
            project["name"]: tuple(
                (item.get("kind", ""), item.get("value", ""))
                for item in project["item_order"]
            )
            for project in self.config.data["projects"]
        }
        if current_orders != previous_orders:
            self.config.save()
        if visible_browser is not None:
            SlateWindow._restore_sidebar_without_activation(
                self, visible_browser.project_name, visible_browser.identifier, "browser"
            )
            return
        if active_ref and active_ref in self.editor_workspace.editors:
            self._select_tree_row(active_ref[0], active_ref[1], "editor")
            return
        self.active_editor_ref = None
        project = self.config.find_project(self.active_project_name or "")
        if project is not None:
            terminal_name_value = project.get("last_terminal") or (
                project["terminals"][0] if project["terminals"] else ""
            )
            self._select_tree_row(project["name"], terminal_name_value, "terminal")

    def _on_editor_state_changed(self, editor: EditorDocument) -> None:
        """Mirror dirty and external-attention state on one editor tree row."""

        project_iter = self.project_store.get_iter_first()
        while project_iter:
            child = self.project_store.iter_children(project_iter)
            while child:
                if (
                    self.project_store.get_value(child, self.COL_KIND) == "editor"
                    and self.project_store.get_value(child, self.COL_PROJECT)
                    == editor.project_name
                    and self.project_store.get_value(child, self.COL_ITEM)
                    == editor.relative_path
                ):
                    self.project_store.set(
                        child,
                        self.COL_ACTIVITY,
                        editor.dirty,
                        self.COL_ATTENTION,
                        editor.attention
                        or ("editor", editor.project_name, editor.relative_path)
                        in self.manual_attention,
                    )
                    return
                child = self.project_store.iter_next(child)
            project_iter = self.project_store.iter_next(project_iter)

    def _on_browser_collection_changed(self) -> None:
        """Persist browser-tab metadata and rebuild all browser rows."""

        visible = self.browser_manager.current_page()
        visible_editor = self.editor_workspace.current_editor()
        active_ref = visible.reference if visible is not None else None
        changed = False
        for project in self.config.data["projects"]:
            browsers = self.browser_manager.serialized_project(project["name"])
            if project.get("browsers", []) != browsers:
                project["browsers"] = browsers
                changed = True
            browser_ids = {browser["id"] for browser in browsers}
            old_order = project.setdefault("item_order", [])
            filtered_order = [
                item
                for item in old_order
                if item.get("kind") != "browser"
                or item.get("value") in browser_ids
            ]
            ordered_ids = {
                item.get("value")
                for item in filtered_order
                if item.get("kind") == "browser"
            }
            for browser in browsers:
                if browser["id"] not in ordered_ids:
                    filtered_order.append(
                        {"kind": "browser", "value": browser["id"]}
                    )
            if old_order != filtered_order:
                project["item_order"] = filtered_order
                changed = True
        if changed:
            self.config.save()
        self._populate_projects()
        if visible_editor is not None:
            if visible_editor.reference in self.editor_workspace.editors:
                SlateWindow._restore_sidebar_without_activation(
                    self, visible_editor.project_name, visible_editor.relative_path, "editor"
                )
            return
        if active_ref is not None and active_ref in self.browser_manager.pages:
            self._select_tree_row(active_ref[0], active_ref[1], "browser")
            return
        project = self.config.find_project(self.active_project_name or "")
        if project is not None:
            terminal_name_value = project.get("last_terminal") or (
                project["terminals"][0] if project["terminals"] else ""
            )
            self._select_tree_row(project["name"], terminal_name_value, "terminal")

    def _on_browser_state_changed(self, page: BrowserPage) -> None:
        """Mirror page identity and persist its latest navigation metadata."""

        tree_iter = self._find_sidebar_iter(
            ("browser", page.project_name, page.identifier)
        )
        if tree_iter is not None:
            self.project_store.set(
                tree_iter,
                self.COL_TEXT,
                page.entry.display_title,
                self.COL_TOOLTIP,
                GLib.markup_escape_text(page.entry.display_title),
            )
        project = self.config.find_project(page.project_name)
        if project is not None:
            browsers = self.browser_manager.serialized_project(page.project_name)
            if project.get("browsers", []) != browsers:
                project["browsers"] = browsers
                self.config.save()

    def _on_right_page_changed(
        self, _notebook: Gtk.Notebook, _page: Gtk.Widget, page_number: int
    ) -> None:
        """Activate file loading only while its third-column page is visible."""

        files_visible = page_number == 1
        self._close_preview()
        if files_visible:
            project = self.config.find_project(self.active_project_name or "")
            if project is not None:
                self._configure_file_manager(project)
            else:
                self.file_manager.clear_project()
        self.file_manager.set_active(files_visible)

    def _configure_file_manager(self, project: dict) -> None:
        """Bind the file page to one project unless it is already current."""

        root = str(Path(project["path"]).resolve())
        if (
            self.file_manager.project_name == project["name"]
            and self.file_manager.root == root
        ):
            return
        preferences = project.setdefault(
            "file_manager",
            {
                "show_hidden": False,
                "show_excluded": False,
                "expanded_paths": [],
            },
        )
        # 2026-08-16: il binding viene verificato anche aprendo direttamente la
        # tab File, così una selezione GTK non può lasciare la pagina senza root.
        self.file_manager.set_project(
            project["name"],
            root,
            preferences,
            self._project_ignored_paths(project["name"]),
            # 2026-08-17: nested repository watchers do not cover files placed
            # directly in the workspace; only a root watcher can replace the
            # File manager's own lazy monitors without leaving a stale tree.
            any(
                repository.path == "."
                for repository in self.repositories_by_project.get(
                    project["name"], set()
                )
            ),
        )

    def _save_file_manager_preferences(self, project_name: str, preferences: dict[str, object]) -> None:
        """Persist file-browser preferences in the project that produced them."""

        project = self.config.find_project(project_name)
        if project is None:
            return
        # 2026-08-16: filtri ed espansione appartengono al progetto, non alla
        # sessione terminale, e restano nel solo file config previsto da SLATE.
        # 2026-11-04: il flush di un'espansione interrotta può arrivare mentre
        # è già selezionato un altro progetto; usare sempre l'origine esplicita.
        project["file_manager"] = preferences
        self.config.save()

    def _update_terminal_attention(
        self, terminal: Gtk.Widget, requires_attention: bool
    ) -> None:
        """Show a bell on each ringing terminal row until it regains focus."""

        if requires_attention:
            self.attention_terminals.add(terminal)
        else:
            self.attention_terminals.discard(terminal)
        # 2026-08-16: l'avviso appartiene alla sessione che ha emesso BEL; una
        # campanella per riga permette di capire subito quale terminale è idle.
        project_iter = self.project_store.get_iter_first()
        while project_iter:
            terminal_iter = self.project_store.iter_children(project_iter)
            while terminal_iter:
                if (
                    self.project_store.get_value(terminal_iter, self.COL_KIND)
                    != "terminal"
                ):
                    terminal_iter = self.project_store.iter_next(terminal_iter)
                    continue
                project_name = self.project_store.get_value(
                    terminal_iter, self.COL_PROJECT
                )
                terminal_name_value = self.project_store.get_value(
                    terminal_iter, self.COL_ITEM
                )
                candidate = self.terminals.terminals.get(
                    terminal_key(project_name, terminal_name_value)
                )
                attention = (
                    candidate in self.attention_terminals
                    or ("terminal", project_name, terminal_name_value)
                    in self.manual_attention
                )
                if (
                    self.project_store.get_value(
                        terminal_iter, self.COL_ATTENTION
                    )
                    != attention
                ):
                    self.project_store.set_value(
                        terminal_iter, self.COL_ATTENTION, attention
                    )
                terminal_iter = self.project_store.iter_next(terminal_iter)
            project_iter = self.project_store.iter_next(project_iter)

    def _queue_browser_bell_reload(
        self, project_name: str, _terminal_name: str
    ) -> None:
        """Debounce a project's terminal BELL before activating its browser target."""

        self.browser_bell_project_name = project_name
        if self.browser_bell_timeout_id is not None:
            GLib.source_remove(self.browser_bell_timeout_id)
        # 2026-08-18: un solo debounce globale evita raffiche di reload e fa
        # prevalere l'ultimo progetto quando più terminali suonano insieme.
        self.browser_bell_timeout_id = GLib.timeout_add(
            self.BROWSER_BELL_DEBOUNCE_MS,
            self._finish_browser_bell_reload,
        )

    def _finish_browser_bell_reload(self) -> bool:
        """Show, hard-reload and present the runtime browser selected for BELL."""

        self.browser_bell_timeout_id = None
        project_name = self.browser_bell_project_name
        self.browser_bell_project_name = None
        if project_name is None:
            return GLib.SOURCE_REMOVE
        target = self.browser_manager.reload_on_bell_target(project_name)
        if target is None or target.page is None:
            return GLib.SOURCE_REMOVE
        if not self._select_tree_row(
            target.project_name, target.identifier, "browser"
        ):
            return GLib.SOURCE_REMOVE
        target.page.reload_bypass_cache()
        self.present()
        return GLib.SOURCE_REMOVE

    def _header_action_button(
        self,
        label: str,
        icon_name: str,
        callback: Callable[[Gtk.Widget], None],
        *,
        icon_path: Path | None = None,
    ) -> Gtk.Button:
        """Create an accessible HeaderBar action with a themed or bundled icon."""

        button = Gtk.Button()
        content = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        # 2026-08-18: normalize bundled artwork to GTK's button-icon dimensions
        # so official assets do not alter the HeaderBar height.
        icon = (
            Gtk.Image.new_from_pixbuf(
                GdkPixbuf.Pixbuf.new_from_file_at_scale(
                    str(icon_path), 16, 16, True
                )
            )
            if icon_path is not None
            else Gtk.Image.new_from_icon_name(icon_name, Gtk.IconSize.BUTTON)
        )
        content.pack_start(
            icon,
            False,
            False,
            0,
        )
        content.pack_start(Gtk.Label(label=label), False, False, 0)
        button.add(content)
        button.set_tooltip_text(label)
        button.get_accessible().set_name(label)
        button.connect("clicked", callback)
        return button

    def _build_project_tree(self) -> Gtk.Widget:
        """Create the fixed two-level project/terminal tree."""

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        box.get_style_context().add_class("project-sidebar")
        box.set_size_request(190, -1)
        title_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=2)
        title_bar.get_style_context().add_class("project-title-bar")
        sidebar_title = Gtk.Label(label="PROJECTS")
        sidebar_title.set_xalign(0)
        sidebar_title.get_style_context().add_class("sidebar-title")
        title_bar.pack_start(sidebar_title, True, True, 0)
        self.sort_projects_button = Gtk.Button()
        self.sort_projects_button.set_relief(Gtk.ReliefStyle.NONE)
        self.sort_projects_button.set_tooltip_text("Sort projects alphabetically")
        self.sort_projects_button.add(
            Gtk.Image.new_from_icon_name(
                "view-sort-ascending-symbolic", Gtk.IconSize.MENU
            )
        )
        self.sort_projects_button.connect("clicked", self._on_sort_projects)
        title_bar.pack_start(self.sort_projects_button, False, False, 0)
        self.active_projects_button = Gtk.Button()
        self.active_projects_button.set_relief(Gtk.ReliefStyle.NONE)
        self.active_projects_button.set_tooltip_text("Move expanded projects to the top")
        self.active_projects_button.add(
            Gtk.Image.new_from_icon_name("go-top-symbolic", Gtk.IconSize.MENU)
        )
        self.active_projects_button.connect("clicked", self._on_active_projects_first)
        title_bar.pack_start(self.active_projects_button, False, False, 0)
        box.pack_start(title_bar, False, False, 0)
        self.empty_label = Gtk.Label(label="Add a project to get started")
        self.empty_label.set_line_wrap(True)
        self.empty_label.get_style_context().add_class("sidebar-empty")
        box.pack_start(self.empty_label, False, False, 8)
        self.project_store = Gtk.TreeStore(str, str, str, str, bool, str, bool)
        self.project_tree = Gtk.TreeView(model=self.project_store)
        self.project_tree.set_headers_visible(False)
        # 2026-08-16: la ricerca incrementale GTK intercetta i tasti non gestiti
        # e confligge con le scorciatoie della sidebar, quindi resta disabilitata.
        self.project_tree.set_enable_search(False)
        # 2026-08-18: GtkTreeView interpreta la colonna tooltip come markup
        # Pango; ogni valore dinamico viene quindi salvato già escaped.
        self.project_tree.set_tooltip_column(self.COL_TOOLTIP)
        self.project_tree.get_style_context().add_class("project-tree")
        self.project_tree.set_level_indentation(0)

        found_base, base_color = self.project_tree.get_style_context().lookup_color(
            "theme_base_color"
        )
        found_foreground, foreground_color = (
            self.project_tree.get_style_context().lookup_color("theme_fg_color")
        )
        self.project_row_background = Gdk.RGBA()
        if found_base and found_foreground:
            self.project_row_background.red = (
                base_color.red * 0.92 + foreground_color.red * 0.08
            )
            self.project_row_background.green = (
                base_color.green * 0.92 + foreground_color.green * 0.08
            )
            self.project_row_background.blue = (
                base_color.blue * 0.92 + foreground_color.blue * 0.08
            )
            self.project_row_background.alpha = 1.0
        else:
            self.project_row_background.parse("#e8e8e8")

        icon_renderer = Gtk.CellRendererPixbuf()
        # 2026-09-16: il launcher Codex e i suoi terminali condividono l'asset
        # ufficiale; il pixbuf resta in cache invece di ricaricarlo a ogni riga.
        self.codex_icon = GdkPixbuf.Pixbuf.new_from_file_at_scale(
            str(Path(__file__).with_name("codex.svg")), 16, 16, True
        )
        self.claude_icon = GdkPixbuf.Pixbuf.new_from_file_at_scale(
            str(Path(__file__).with_name("claude.svg")), 16, 16, True
        )
        self.name_renderer = Gtk.CellRendererText()
        self.name_renderer.set_property("ellipsize", Pango.EllipsizeMode.END)
        activity_renderer = Gtk.CellRendererPixbuf()
        attention_renderer = Gtk.CellRendererPixbuf()
        pin_renderer = Gtk.CellRendererPixbuf()
        expander_renderer = Gtk.CellRendererPixbuf()
        expander_renderer.set_property("stock-size", Gtk.IconSize.BUTTON)
        self.project_expander_column = Gtk.TreeViewColumn()
        self.project_expander_column.set_sizing(Gtk.TreeViewColumnSizing.FIXED)
        self.project_expander_column.set_fixed_width(18)
        self.project_expander_column.pack_start(expander_renderer, False)
        self.project_expander_column.set_cell_data_func(
            expander_renderer, self._render_expander_cell
        )
        column = Gtk.TreeViewColumn("Project")
        column.pack_start(icon_renderer, False)
        column.pack_start(self.name_renderer, True)
        column.pack_end(activity_renderer, False)
        column.pack_end(attention_renderer, False)
        column.pack_end(pin_renderer, False)
        column.set_cell_data_func(icon_renderer, self._render_tree_icon)
        column.set_cell_data_func(self.name_renderer, self._render_tree_name)
        column.set_cell_data_func(activity_renderer, self._render_activity_icon)
        column.set_cell_data_func(attention_renderer, self._render_attention_icon)
        column.set_cell_data_func(pin_renderer, self._render_pin_icon)
        column.set_expand(True)
        self.project_tree.append_column(self.project_expander_column)
        self.project_tree.append_column(column)
        # 2026-08-17: l'indicatore personalizzato vive dentro la cella colorata;
        # quello nativo resterebbe fuori dallo sfondo e sarebbe troppo piccolo.
        self.project_tree.set_show_expanders(False)
        self.project_tree.set_expander_column(self.project_expander_column)
        # 2026-08-17: il DnD viene avviato manualmente per imporre Ctrl e per
        # impedire a GtkTreeView di spostare righe fra livelli o progetti. GTK
        # associa Ctrl a COPY: va dichiarata anche quell'azione di protocollo,
        # sebbene SLATE applichi sempre e soltanto un riordino in-place.
        drag_target = Gtk.TargetEntry.new(
            self.PROJECT_DRAG_TARGET, Gtk.TargetFlags.SAME_WIDGET, 0
        )
        self.project_drag_targets = Gtk.TargetList.new([drag_target])
        self.project_tree.drag_dest_set(
            Gtk.DestDefaults(0), [drag_target], self.PROJECT_DRAG_ACTIONS
        )
        self.project_tree.add_events(
            Gdk.EventMask.BUTTON1_MOTION_MASK | Gdk.EventMask.BUTTON_RELEASE_MASK
        )
        self.project_tree.get_selection().set_select_function(
            self._can_select_project_row
        )
        self.project_tree.get_selection().connect("changed", self._on_tree_selection)
        self.project_tree.connect("row-expanded", self._on_row_expanded)
        self.project_tree.connect("row-collapsed", self._on_row_collapsed)
        self.project_tree.connect("button-press-event", self._on_tree_button)
        self.project_tree.connect("button-release-event", self._on_tree_button_release)
        self.project_tree.connect("motion-notify-event", self._on_tree_motion)
        self.project_tree.connect("drag-data-get", self._on_tree_drag_data_get)
        self.project_tree.connect("drag-motion", self._on_tree_drag_motion)
        self.project_tree.connect("drag-drop", self._on_tree_drag_drop)
        self.project_tree.connect(
            "drag-data-received", self._on_tree_drag_data_received
        )
        self.project_tree.connect("drag-leave", self._on_tree_drag_leave)
        self.project_tree.connect("drag-end", self._on_tree_drag_end)
        self.project_tree.connect("popup-menu", self._on_tree_popup_menu)
        scroller = Gtk.ScrolledWindow()
        scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroller.add(self.project_tree)
        box.pack_start(scroller, True, True, 0)
        return box

    def _build_empty_terminal(self) -> Gtk.Widget:
        """Create terminal placeholder with an explicit creation action."""

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        box.set_halign(Gtk.Align.CENTER)
        box.set_valign(Gtk.Align.CENTER)
        label = Gtk.Label(label="No terminals for this project")
        button = Gtk.Button(label="Open Terminal")
        button.connect("clicked", self._on_add_terminal)
        box.pack_start(label, False, False, 0)
        box.pack_start(button, False, False, 0)
        return box

    def _ordered_project_items(self, project: dict) -> list[tuple[str, str]]:
        """Return all project children in their shared persistent order."""

        editors = {
            entry.relative_path
            for entry in self.editor_workspace.editors.values()
            if entry.project_name == project["name"]
        }
        available = {("terminal", name) for name in project["terminals"]}
        available.update(("editor", path) for path in editors)
        browser_entries = getattr(
            getattr(self, "browser_manager", None), "pages", {}
        ).values()
        browsers = [
            entry
            for entry in browser_entries
            if entry.project_name == project["name"]
        ]
        available.update(
            ("browser", entry.identifier) for entry in browsers
        )
        ordered: list[tuple[str, str]] = []
        for item in project.setdefault("item_order", []):
            reference = (item.get("kind", ""), item.get("value", ""))
            if reference in available and reference not in ordered:
                ordered.append(reference)
        # 2026-08-16: le voci prive di ordine provengono da configurazioni
        # precedenti; vengono accodate una volta senza separarle nuovamente per tipo.
        missing_candidates = [
            ("terminal", name) for name in project["terminals"]
        ]
        missing_candidates.extend(
            ("editor", entry.relative_path)
            for entry in self.editor_workspace.editors.values()
            if entry.project_name == project["name"]
        )
        missing_candidates.extend(
            ("browser", entry.identifier) for entry in browsers
        )
        for reference in missing_candidates:
            if reference not in ordered:
                ordered.append(reference)
        project["item_order"] = [
            {"kind": kind, "value": value} for kind, value in ordered
        ]
        return ordered

    @staticmethod
    def _append_project_item(project: dict, kind: str, value: str) -> bool:
        """Append one new project child unless its stable identity already exists."""

        order = project.setdefault("item_order", [])
        if any(
            item.get("kind") == kind and item.get("value") == value
            for item in order
        ):
            return False
        order.append({"kind": kind, "value": value})
        return True

    def _populate_projects(self) -> None:
        """Rebuild project rows while restoring, never deriving, expansion state."""

        availability = getattr(self, "project_availability", None)
        if availability is not None:
            availability.set_projects(self.config.data["projects"])
        # 2026-10-01: `clear()` emette eventi e rende impossibile conoscere quali
        # righe fossero aperte. Questa funzione deve soltanto leggere la lista
        # persistita e ripristinarla: non deve mai ricavare né sovrascrivere
        # `expanded_projects` osservando il TreeStore dopo averlo svuotato.
        expanded = set(self.config.data["expanded_projects"])
        valid_children: set[_SidebarIdentity] = set()
        self.restoring_tree = True
        self.project_store.clear()
        for project in self.config.data["projects"]:
            revision_count = getattr(self, "revision_counts", {}).get(
                project["name"], 0
            )
            parent = self.project_store.append(
                None,
                [
                    f"{project['name']} ({revision_count})"
                    if revision_count
                    else project["name"],
                    "project",
                    project["name"],
                    "",
                    False,
                    GLib.markup_escape_text(project["name"]),
                    False,
                ],
            )
            for kind, value in self._ordered_project_items(project):
                valid_children.add((kind, project["name"], value))
                if kind == "terminal":
                    terminal = self.terminals.terminals.get(
                        terminal_key(project["name"], value)
                    )
                    self.project_store.append(
                        parent,
                        [
                            value,
                            kind,
                            project["name"],
                            value,
                            False,
                            GLib.markup_escape_text(value),
                            terminal in self.attention_terminals
                            or (kind, project["name"], value)
                            in self.manual_attention,
                        ],
                    )
                    continue
                if kind == "browser":
                    entry = self.browser_manager.pages[(project["name"], value)]
                    self.project_store.append(
                        parent,
                        [
                            entry.display_title,
                            kind,
                            project["name"],
                            value,
                            False,
                            GLib.markup_escape_text(entry.display_title),
                            (kind, project["name"], value)
                            in self.manual_attention,
                        ],
                    )
                    continue
                entry = self.editor_workspace.editors[(project["name"], value)]
                editor = entry.document
                self.project_store.append(
                    parent,
                    [
                        Path(value).name,
                        kind,
                        project["name"],
                        value,
                        editor.dirty if editor is not None else False,
                        GLib.markup_escape_text(value),
                        (editor.attention if editor is not None else False)
                        or (kind, project["name"], value)
                        in self.manual_attention,
                    ],
                )
            if project["name"] in expanded:
                self.project_tree.expand_row(self.project_store.get_path(parent), False)
        if self.config.data["projects"]:
            # 2026-10-01: una riga vuota scorrevole lascia respiro dopo l'ultimo
            # progetto senza creare una fascia esterna distinta dalla colonna.
            self.project_store.append(
                None, ["", "spacer", "", "", False, "", False]
            )
        self.manual_attention.intersection_update(valid_children)
        self.restoring_tree = False

    def _ordered_top_level_projects(
        self, remaining: list[dict]
    ) -> list[dict]:
        """Place FIFO-pinned projects before an already ordered remainder."""

        pinned_names = self.config.data.get("pinned_projects", [])
        projects_by_name = {
            project["name"]: project for project in self.config.data["projects"]
        }
        pinned = [
            projects_by_name[name] for name in pinned_names if name in projects_by_name
        ]
        pinned_set = set(pinned_names)
        return pinned + [
            project for project in remaining if project["name"] not in pinned_set
        ]

    def _apply_project_order(self, projects: list[dict]) -> None:
        """Persist a top-level project order and rebuild only the sidebar model."""

        model, tree_iter = self.project_tree.get_selection().get_selected()
        selected_identity = (
            (
                model.get_value(tree_iter, self.COL_PROJECT),
                model.get_value(tree_iter, self.COL_ITEM),
                model.get_value(tree_iter, self.COL_KIND),
            )
            if tree_iter is not None
            else None
        )
        self.config.data["projects"] = self._ordered_top_level_projects(projects)
        self.config.save()
        self._populate_projects()
        if selected_identity is not None:
            self._select_tree_row(*selected_identity)

    def _on_sort_projects(self, _button: Gtk.Widget) -> None:
        """Sort unpinned projects alphabetically while preserving FIFO pins."""

        ordered = sorted(
            self.config.data["projects"], key=_project_casefold_name
        )
        self._apply_project_order(ordered)

    def _on_active_projects_first(self, _button: Gtk.Widget) -> None:
        """Move expanded unpinned projects before collapsed ones, stably."""

        expanded_names: list[str] = []
        tree_iter = self.project_store.get_iter_first()
        # 2026-10-01: la configurazione può ricordare come espanso un progetto
        # rimasto senza figli, ma GTK lo mostra chiuso; il sort deve riflettere
        # ciò che l'utente vede realmente nella sidebar.
        while tree_iter is not None:
            if (
                self.project_store.get_value(tree_iter, self.COL_KIND) == "project"
                and self.project_tree.row_expanded(
                    self.project_store.get_path(tree_iter)
                )
            ):
                expanded_names.append(
                    self.project_store.get_value(tree_iter, self.COL_PROJECT)
                )
            tree_iter = self.project_store.iter_next(tree_iter)
        self.config.data["expanded_projects"] = expanded_names
        expanded = set(expanded_names)
        # La partizione conserva l'ordine relativo sia degli aperti sia dei
        # chiusi, evitando che questa azione diventi anche un sort implicito.
        ordered = [
            project
            for project in self.config.data["projects"]
            if project["name"] in expanded
        ] + [
            project
            for project in self.config.data["projects"]
            if project["name"] not in expanded
        ]
        self._apply_project_order(ordered)

    def _ensure_project_repositories(self, project: dict) -> list[RepositoryRef]:
        """Attach cached repositories immediately and start first-use discovery."""

        project_name = project["name"]
        preferences = project.setdefault(
            "repositories", {"known": [], "excluded": []}
        )
        repositories = self.repositories_by_project.setdefault(project_name, set())
        excluded = {
            RepositoryRef(item["path"], item["type"])
            for item in preferences.get("excluded", [])
        }
        changed = False
        for item in tuple(preferences.get("known", [])):
            repository = RepositoryRef(item.get("path", ""), item.get("type", ""))
            root = self._repository_root(project, repository.path)
            if (
                repository.scm_type in {"hg", "git"}
                and repository not in excluded
                and root is not None
                and is_normal_repository(root, repository.scm_type)
            ):
                self._attach_repository(project, repository)
            else:
                preferences["known"].remove(item)
                changed = True
        if changed:
            self.config.save()
        if (
            project_name not in self.discovery_by_project
            and project_name not in self.scanned_projects
        ):
            self._scan_project_repositories(project)
        return SlateWindow._sorted_repositories(repositories)

    def _attach_repository(self, project: dict, repository: RepositoryRef) -> None:
        """Create or restore the SCM adapter and watcher for one repository root."""

        project_name = project["name"]
        key = (project_name, repository)
        root = self._repository_root(project, repository.path)
        if root is None or key in self.watchers:
            return
        scm = self.scm_by_repository.get(key)
        if scm is None:
            scm = GitSCM(root) if repository.scm_type == "git" else MercurialSCM(root)
            self.scm_by_repository[key] = scm
        self.repositories_by_project.setdefault(project_name, set()).add(repository)

        def status_changed(
            statuses: list[FileStatus],
            branch: str,
            repo_key: tuple[str, RepositoryRef] = key,
        ) -> None:
            """Publish a repository-qualified snapshot to the visible project."""

            qualified = [
                FileStatus(
                    status.path,
                    status.state,
                    status.staged,
                    repo_key[1].path,
                    status.source_path,
                    repo_key[1].scm_type,
                )
                for status in statuses
                if self._status_owned_by_repository(
                    repo_key[0], repo_key[1], status.path
                )
            ]
            if not self.project_limit.accept(repo_key[0], repo_key[1], qualified, branch):
                return
            self.snapshots[repo_key] = (qualified, branch)
            # 2026-10-30: anche il documento temporaneo segue il nuovo stato SCM,
            # senza promuoverlo a scheda persistente nel pannello Progetti.
            entries = list(self.editor_workspace.editors.values())
            if self.editor_workspace.preview_entry is not None:
                entries.append(self.editor_workspace.preview_entry)
            documents = [entry.document for entry in entries]
            historical = getattr(self.editor_workspace, "historical_document", None)
            if historical is not None:
                documents.append(historical)
            for document in documents:
                if (document is not None and document.project_name == repo_key[0]
                        and document.experimental is not None
                        and getattr(document.experimental, "repository_root", None) == scm.root
                        and document.get_mapped()):
                    # 2026-10-30: configure_base riusa la base già valida. I
                    # documenti nascosti si riallineano alla prossima apertura.
                    historical_status = getattr(document, "history_status", None)
                    if historical_status is not None:
                        self._configure_experimental(document, historical_status)
                    else:
                        self._configure_experimental(document)
            if repo_key[0] == self.active_project_name:
                self.panel.update_status(qualified, branch, repo_key[1])
                self._update_active_revision_count()
                self._refresh_visible_preview(qualified, repo_key[1])

        def watcher_error(
            message: str, repo_key: tuple[str, RepositoryRef] = key
        ) -> None:
            """Show errors only for repositories in the visible project."""

            if message:
                self.project_limit.fail_scan(repo_key[0])
            if repo_key[0] == self.active_project_name:
                SlateWindow._refresh_repository_errors(
                    self, repo_key[0], f"{repo_key[1]}: {message}" if message else ""
                )

        def file_changed(
            relative: str, repo_key: tuple[str, RepositoryRef] = key
        ) -> None:
            """Translate repository paths to the encompassing workspace path."""

            workspace_path = self._workspace_repository_path(repo_key[1].path, relative)
            self.file_manager.project_filesystem_changed(repo_key[0], workspace_path)
            self._editor_resource_changed(repo_key[0], workspace_path)

        def ignored_changed(
            ignored: set[str], repo_key: tuple[str, RepositoryRef] = key
        ) -> None:
            """Aggregate repository-relative ignore rules for the File manager."""

            self.ignored_by_repository[repo_key] = {
                self._workspace_repository_path(repo_key[1].path, path)
                for path in ignored
            }
            self.file_manager.project_ignored_changed(
                repo_key[0], self._project_ignored_paths(repo_key[0])
            )

        def history_changed(
            repo_key: tuple[str, RepositoryRef] = key,
        ) -> None:
            """Invalidate an explicit remote result after detected history changes."""

            self.panel.set_project_remote_status(
                repo_key[0], repo_key[1], RepositorySyncStatus()
            )
            # 2026-10-30: invalidare solo il repository proprietario, senza
            # avviare letture mentre la transazione SCM può essere ancora attiva.
            entries = list(self.editor_workspace.editors.values())
            if self.editor_workspace.preview_entry is not None:
                entries.append(self.editor_workspace.preview_entry)
            documents = [entry.document for entry in entries]
            historical = getattr(self.editor_workspace, "historical_document", None)
            if historical is not None:
                documents.append(historical)
            for document in documents:
                presentation = document.experimental if document is not None else None
                if (document is not None and document.project_name == repo_key[0]
                        and presentation is not None
                        and getattr(presentation, "repository_root", None) == scm.root):
                    presentation.base_identity = None

        # 2026-08-26: ogni working copy mantiene un solo watcher, ma dopo
        # un'ora di inattività il progetto può ricrearlo riusando adapter e
        # snapshot già in cache, senza toccare terminali o viste persistenti.
        watcher = RepoWatcher(
            root,
            scm,
            status_changed,
            watcher_error,
            file_changed,
            ignored_changed,
            history_changed,
            row_limit=ProjectStatusLimit.LIMIT,
        )
        self.watchers[key] = watcher
        if project_name in self.project_limit.blocked:
            watcher.suspend_for_limit()
        self._update_repository_boundaries(project_name)
        watcher.set_active(project_name == self.active_project_name)

    def _refresh_repository_errors(self, project_name: str, fallback: str = "") -> None:
        """Display unresolved read errors across all repositories of the active project."""

        # 2026-11-03: ogni lettura rimuove soltanto il proprio errore;
        # la ripresa di un repository e il cambio scheda non nascondono gli altri.
        errors = [
            f"{repository}: {detail}"
            for (name, repository), watcher in self.watchers.items()
            if name == project_name
            for detail in watcher.read_errors.values()
        ]
        if errors:
            self.panel.show_error("\n".join(errors))
        elif fallback:
            self.panel.show_error(fallback)
        else:
            self.panel.clear_error()

    def _block_project_revisions(self, project_name: str) -> None:
        """Suspend all SCM observers for an overloaded project, including inactive ones."""

        # 2026-10-23: a visual cap alone leaves recursive mount and event storms
        # alive; stop all project observers and invalidate their pending callbacks.
        discovery = self.discovery_by_project.pop(project_name, None)
        if discovery is not None:
            discovery.cancel()
        for (name, repository), watcher in tuple(self.watchers.items()):
            if name == project_name:
                watcher.suspend_for_limit()
                self._remove_unattended_repository_verification((name, repository))
        self.panel.set_project_blocked(project_name, True)

    def _probe_project_revisions(self, project_name: str) -> None:
        """Start a manual recovery with no automatic monitor active in the project."""

        watchers = {ref: watcher for (name, ref), watcher in self.watchers.items() if name == project_name}
        for watcher in watchers.values():
            watcher.suspend_for_limit()
        self.panel.set_limit_scan_running(project_name)
        self.project_limit.begin_scan(project_name, set(watchers))
        for watcher in watchers.values():
            watcher.probe_limit()

    def _resume_project_revisions(self, project_name: str) -> None:
        """Publish a complete below-limit recovery before restoring automatic watching."""

        snapshots = self.project_limit.snapshots.get(project_name, {})
        for repository, snapshot in snapshots.items():
            self.snapshots[(project_name, repository)] = snapshot
        self.panel.set_project_blocked(project_name, False)
        if project_name == self.active_project_name:
            self.panel.set_repositories(self._sorted_repositories(
                self.repositories_by_project.get(project_name, set())))
            for repository, snapshot in snapshots.items():
                self.panel.update_status(*snapshot, repository)
            self._update_active_revision_count()
        for (name, _repository), watcher in self.watchers.items():
            if name == project_name:
                watcher.resume_after_limit()
        self._queue_unattended_project_verification(project_name, force=True)

    def _schedule_inactive_watcher_eviction(self, project_name: str) -> None:
        """Schedule one watcher cleanup after a project remains inactive for an hour."""

        if not project_name or project_name in self.inactive_watcher_eviction_ids:
            return
        source_id = GLib.timeout_add(
            self.INACTIVE_WATCHER_EVICTION_MS,
            self._evict_inactive_project_watchers,
            project_name,
        )
        self.inactive_watcher_eviction_ids[project_name] = source_id
        self._debug_watcher_lifecycle(
            project_name,
            "inactive cleanup scheduled in 60 minutes",
        )

    def _cancel_inactive_watcher_eviction(self, project_name: str) -> None:
        """Cancel a pending inactive cleanup when its project becomes active."""

        source_id = self.inactive_watcher_eviction_ids.pop(project_name, None)
        if source_id is None:
            return
        GLib.source_remove(source_id)
        self._debug_watcher_lifecycle(
            project_name,
            "inactive cleanup cancelled",
        )

    def _evict_inactive_project_watchers(self, project_name: str) -> bool:
        """Close repository watchers after one uninterrupted inactive interval."""

        self.inactive_watcher_eviction_ids.pop(project_name, None)
        if self.closing or project_name == self.active_project_name:
            return GLib.SOURCE_REMOVE
        evicted = 0
        for key, watcher in tuple(self.watchers.items()):
            if key[0] != project_name:
                continue
            watcher.close()
            self.watchers.pop(key, None)
            evicted += 1
        if evicted:
            self.evicted_watcher_projects.add(project_name)
        self._debug_watcher_lifecycle(
            project_name,
            f"inactive cleanup completed watchers={evicted}",
        )
        return GLib.SOURCE_REMOVE

    @staticmethod
    def _debug_watcher_lifecycle(project_name: str, message: str) -> None:
        """Write project watcher eviction diagnostics only under explicit --debug."""

        if os.environ.get("SLATE_DEBUG") == "1":
            print(
                f"[SLATE watcher] project={project_name} {message}",
                file=sys.stderr,
                flush=True,
            )

    def _scan_project_repositories(
        self, project: dict, refresh_existing: bool = False
    ) -> None:
        """Discover repositories and optionally rescan existing watcher metadata."""

        project_name = project["name"]
        existing_repositories = set(
            self.repositories_by_project.get(project_name, set())
        )
        previous = self.discovery_by_project.pop(project_name, None)
        if previous is not None:
            previous.cancel()
        preferences = project.setdefault(
            "repositories", {"known": [], "excluded": []}
        )
        cache_changed = False
        for item in tuple(preferences.get("known", [])):
            repository = RepositoryRef(item.get("path", ""), item.get("type", ""))
            root = self._repository_root(project, repository.path)
            if (
                root is None
                or repository.scm_type not in {"hg", "git"}
                or not is_normal_repository(root, repository.scm_type)
            ):
                preferences["known"].remove(item)
                self._remove_repository_runtime(project_name, repository)
                cache_changed = True
        if cache_changed:
            self.config.save()

        def repository_found(repository: RepositoryRef) -> None:
            """Persist and attach a newly discovered supported working copy."""

            known = preferences.setdefault("known", [])
            if not any(
                item.get("path") == repository.path
                and item.get("type") == repository.scm_type
                for item in known
            ):
                known.append(
                    {"path": repository.path, "type": repository.scm_type}
                )
                self.config.save()
            self._attach_repository(project, repository)
            if project_name == self.active_project_name:
                repositories = self.repositories_by_project.get(project_name, set())
                self.panel.set_repositories(self._sorted_repositories(repositories))

        def scan_complete(error: str | None) -> None:
            """Finish discovery without hiding clean repository nodes."""

            self.discovery_by_project.pop(project_name, None)
            if project_name in self.project_limit.blocked:
                if error:
                    if project_name == self.active_project_name:
                        self.panel.scan_button.set_sensitive(True)
                        self.panel.show_error(f"Repository scan failed: {error}")
                else:
                    self._probe_project_revisions(project_name)
                return
            if refresh_existing:
                # 2026-08-17: Scansiona is the sole routine UI action that
                # deliberately rereads branch and complete repository state.
                for repository in existing_repositories:
                    watcher = self.watchers.get((project_name, repository))
                    if watcher is not None:
                        watcher.request_scan()
            if project_name != self.active_project_name:
                return
            repositories = self._sorted_repositories(
                self.repositories_by_project.get(project_name, set())
            )
            self.panel.set_repositories(repositories, False)
            if error:
                self.panel.show_error(f"Repository scan failed: {error}")
            self._queue_unattended_project_verification(
                project_name,
                force=refresh_existing,
            )

        discovery = RepositoryDiscovery(
            project["path"],
            {
                RepositoryRef(item["path"], item["type"])
                for item in preferences.get("excluded", [])
            },
            repository_found,
            scan_complete,
        )
        self.discovery_by_project[project_name] = discovery
        self.scanned_projects.add(project_name)
        if project_name == self.active_project_name:
            self.panel.set_repositories(
                self._sorted_repositories(
                    self.repositories_by_project.get(project_name, set())
                ),
                True,
            )
        discovery.start()

    def _scan_active_project(self) -> None:
        """Run manual repository discovery for the currently visible project."""

        project = self.config.find_project(self.active_project_name or "")
        if project is not None:
            availability = getattr(self, "project_availability", None)
            if availability is not None:
                availability.refresh(project["name"])
            if project["name"] in self.project_limit.pending:
                return
            self._scan_project_repositories(project, refresh_existing=True)

    def _queue_unattended_project_verification(
        self, project_name: str, *, force: bool = False
    ) -> None:
        """Queue one lazy sequential remote check for an initialized project."""

        if (
            project_name != self.active_project_name
            or (getattr(self, "project_limit", None) is not None and project_name in self.project_limit.blocked)
            or project_name in self.discovery_by_project
            or (not force and project_name in self.verified_projects)
        ):
            return
        self.verified_projects.add(project_name)
        queued = set(self.unattended_verification_queue)
        current = self.unattended_verifier_key
        for repository in self._sorted_repositories(
            self.repositories_by_project.get(project_name, set())
        ):
            key = (project_name, repository)
            # 2026-08-19: a manual Scan made during a running initial check must
            # still schedule one fresh comparison after that in-flight result.
            if key in queued or (key == current and not force):
                continue
            self.unattended_verification_queue.append(key)
            queued.add(key)
        self._start_next_unattended_verification()

    def _start_next_unattended_verification(self) -> None:
        """Start the next queued check while keeping remote traffic single-flight."""

        if self.unattended_verifier is not None:
            return
        while self.unattended_verification_queue:
            key = self.unattended_verification_queue.pop(0)
            project_name, repository = key
            if project_name != self.active_project_name:
                self.verified_projects.discard(project_name)
                continue
            scm = self.scm_by_repository.get(key)
            watcher = self.watchers.get(key)
            if scm is None or watcher is None:
                continue

            def verified(
                status: RepositorySyncStatus,
                repo_key: tuple[str, RepositoryRef] = key,
            ) -> None:
                """Publish a headless result to the owning cached panel model."""

                self.panel.set_project_remote_status(
                    repo_key[0], repo_key[1], status
                )

            def closed(repo_key: tuple[str, RepositoryRef] = key) -> None:
                """Release the completed task and continue the global queue."""

                self._on_unattended_verification_closed(repo_key)

            self.unattended_verifier_key = key
            self.unattended_verifier = UnattendedRepositoryVerifier(
                scm,
                verified,
                closed,
            )
            self.unattended_verifier.start()
            return

    def _on_unattended_verification_closed(
        self, key: tuple[str, RepositoryRef]
    ) -> None:
        """Forget one headless task and launch the next queued repository."""

        if self.unattended_verifier_key != key:
            return
        self.unattended_verifier = None
        self.unattended_verifier_key = None
        self._start_next_unattended_verification()

    def _stop_unattended_verification(self) -> None:
        """Cancel background verification before an explicit repository modal."""

        self.unattended_verification_queue.clear()
        verifier = self.unattended_verifier
        if verifier is not None:
            verifier.close()

    def _remove_unattended_repository_verification(
        self, key: tuple[str, RepositoryRef]
    ) -> None:
        """Drop queued or active verification for a repository being removed."""

        self.unattended_verification_queue = [
            queued for queued in self.unattended_verification_queue if queued != key
        ]
        self.verified_projects.discard(key[0])
        if self.unattended_verifier_key == key and self.unattended_verifier is not None:
            self.unattended_verifier.close()

    def _reset_active_project_repositories(self) -> None:
        """Clear repository cache and exclusions, then rediscover from disk."""

        project = self.config.find_project(self.active_project_name or "")
        if project is None:
            return
        self._remove_project_repository_runtime(project["name"])
        self.scanned_projects.discard(project["name"])
        project["repositories"] = {"known": [], "excluded": []}
        self.config.save()
        self.panel.set_repositories([], True)
        self._scan_project_repositories(project)

    def _exclude_repository(self, repository: RepositoryRef) -> None:
        """Exclude an explicit repository node without touching its files."""

        project = self.config.find_project(self.active_project_name or "")
        if project is None:
            return
        preferences = project.setdefault(
            "repositories", {"known": [], "excluded": []}
        )
        serialized = {"path": repository.path, "type": repository.scm_type}
        if serialized not in preferences["excluded"]:
            preferences["excluded"].append(serialized)
        preferences["known"] = [
            item
            for item in preferences["known"]
            if not (
                item.get("path") == repository.path
                and item.get("type") == repository.scm_type
            )
        ]
        self._remove_repository_runtime(project["name"], repository)
        self.config.save()
        self.panel.set_repositories(
            self._sorted_repositories(
                self.repositories_by_project.get(project["name"], set())
            )
        )
        self._update_active_revision_count()
        if project["name"] in self.discovery_by_project:
            self._scan_project_repositories(project)

    def _remove_repository_runtime(
        self, project_name: str, repository: RepositoryRef
    ) -> None:
        """Close and forget runtime objects belonging to one repository."""

        key = (project_name, repository)
        self._remove_unattended_repository_verification(key)
        watcher = self.watchers.pop(key, None)
        if watcher is not None:
            watcher.close()
        self.scm_by_repository.pop(key, None)
        self.snapshots.pop(key, None)
        if getattr(self, "project_limit", None) is not None:
            self.project_limit.remove_repository(project_name, repository)
        self.ignored_by_repository.pop(key, None)
        self.repositories_by_project.setdefault(project_name, set()).discard(repository)
        self._update_repository_boundaries(project_name)
        self._refresh_project_watchers(project_name)

    def _remove_project_repository_runtime(self, project_name: str) -> None:
        """Close discovery and every repository object owned by one project."""

        self._cancel_inactive_watcher_eviction(project_name)
        self.evicted_watcher_projects.discard(project_name)
        discovery = self.discovery_by_project.pop(project_name, None)
        if discovery is not None:
            discovery.cancel()
        for name, repository in tuple(self.watchers):
            if name == project_name:
                self._remove_repository_runtime(name, repository)
        self.repositories_by_project.pop(project_name, None)
        self.scanned_projects.discard(project_name)
        if getattr(self, "project_limit", None) is not None:
            self.project_limit.forget_project(project_name)
            self.panel.set_project_blocked(project_name, False)

    def _repository_root(self, project: dict, repository: str) -> str | None:
        """Resolve a cached repository path without allowing workspace escape."""

        root = Path(project["path"]).resolve()
        candidate = root if repository == "." else (root / repository).resolve()
        try:
            candidate.relative_to(root)
        except ValueError:
            return None
        return str(candidate)

    @staticmethod
    def _workspace_repository_path(repository: str, relative: str) -> str:
        """Prefix a repository path for File-manager operations in the workspace."""

        return relative if repository == "." else f"{repository}/{relative}"

    def _project_ignored_paths(self, project_name: str) -> set[str]:
        """Return all repository ignore paths translated to one workspace."""

        combined: set[str] = set()
        for (name, _repository), ignored in self.ignored_by_repository.items():
            if name == project_name:
                combined.update(ignored)
        return combined

    def _update_repository_boundaries(self, project_name: str) -> None:
        """Tell ancestor watchers which nested working copies they must ignore."""

        repositories = self.repositories_by_project.get(project_name, set())
        for (name, repository), watcher in self.watchers.items():
            if name != project_name:
                continue
            if repository.path == ".":
                nested = {
                    candidate.path
                    for candidate in repositories
                    if candidate.path != "."
                }
            else:
                prefix = f"{repository.path}/"
                nested = {
                    candidate.path[len(prefix):]
                    for candidate in repositories
                    if candidate.path.startswith(prefix)
                }
            watcher.set_nested_repositories(nested)

    def _status_owned_by_repository(
        self, project_name: str, repository: RepositoryRef, path: str
    ) -> bool:
        """Reject ancestor status rows that belong to a discovered child repository."""

        repositories = self.repositories_by_project.get(project_name, set())
        for candidate in repositories:
            if candidate == repository:
                continue
            if repository.path == ".":
                child = candidate.path
            else:
                prefix = f"{repository.path}/"
                if not candidate.path.startswith(prefix):
                    continue
                child = candidate.path[len(prefix):]
            if path == child or path.startswith(f"{child}/"):
                return False
        return True

    def _update_active_revision_count(self) -> None:
        """Publish the aggregate visible status count for the active project."""

        project_name = self.active_project_name or ""
        count = sum(
            len(statuses)
            for (name, _repository), (statuses, _branch) in self.snapshots.items()
            if name == project_name
        )
        self._set_revision_count(count)

    @staticmethod
    def _sorted_repositories(
        repositories: Sequence[RepositoryRef] | set[RepositoryRef],
    ) -> list[RepositoryRef]:
        """Return root-first deterministic repository order across SCM types."""

        return sorted(repositories, key=SlateWindow._repository_sort_key)

    @staticmethod
    def _repository_sort_key(repository: RepositoryRef) -> tuple[bool, str, str]:
        """Build the root-first alphabetical key for one repository reference."""

        return (
            repository.path != ".",
            repository.path.casefold(),
            repository.scm_type,
        )

    def _restore_active_terminal(self) -> None:
        """Restore the active editor or terminal, then use the first project."""

        self.restoring_selection = True
        active_editor = self.config.data.get("editor", {}).get("active_tab")
        if isinstance(active_editor, dict) and self._select_tree_row(
            active_editor.get("project", ""),
            active_editor.get("path", ""),
            "editor",
        ):
            self.restoring_selection = False
            return
        active = self.config.data.get("active_terminal")
        if isinstance(active, str) and "/" in active:
            project_name, terminal_name_value = active.split("/", 1)
            if self._select_tree_row(project_name, terminal_name_value, "terminal"):
                self.restoring_selection = False
                return
        projects = self.config.data["projects"]
        if projects:
            project = projects[0]
            terminal_name_value = project.get("last_terminal")
            self._select_tree_row(
                project["name"], terminal_name_value or "", "terminal"
            )
        else:
            self._show_inactive_workspace()
        self.restoring_selection = False

    def _show_inactive_workspace(self) -> None:
        """Leave central content blank and disable project-specific controls."""

        if hasattr(self, "project_search"):
            self._close_project_search()
        self.active_project_name = None
        self.active_terminal_name = None
        self.active_editor_ref = None
        self.project_tree.get_selection().unselect_all()
        self.inactive_terminal.show()
        self.terminal_stack.set_visible_child_name("__inactive__")
        self.editor_workspace.show_inactive()
        self.add_terminal_button.set_sensitive(False)
        self.add_command_button.set_sensitive(False)
        extra_commands_button = getattr(self, "extra_commands_button", None)
        if extra_commands_button is not None:
            extra_commands_button.set_sensitive(False)
        self.resume_codex_button.set_sensitive(False)
        resume_claude_button = getattr(self, "resume_claude_button", None)
        if resume_claude_button is not None:
            resume_claude_button.set_sensitive(False)
        add_browser_button = getattr(self, "add_browser_button", None)
        if add_browser_button is not None:
            add_browser_button.set_sensitive(False)
        add_private_browser_button = getattr(self, "add_private_browser_button", None)
        if add_private_browser_button is not None:
            add_private_browser_button.set_sensitive(False)
        search_button = getattr(self, "search_button", None)
        if search_button is not None:
            search_button.set_sensitive(False)
        self.right_notebook.set_sensitive(False)
        self.file_manager.clear_project()

    def _finish_inactive_startup(self) -> bool:
        """Clear post-map GTK selection before accepting explicit user choices."""

        self._show_inactive_workspace()
        self.startup_inactive = False
        self.terminals.set_activity_monitoring(self.is_active())
        return GLib.SOURCE_REMOVE

    def _select_tree_row(
        self, project_name: str, item_value: str, kind: str = "terminal"
    ) -> bool:
        """Select and reveal a project child by its kind and stable identity."""

        tree_iter = self.project_store.get_iter_first()
        while tree_iter:
            if self.project_store.get_value(tree_iter, self.COL_PROJECT) == project_name:
                target = tree_iter
                child = self.project_store.iter_children(tree_iter)
                while child:
                    if (
                        self.project_store.get_value(child, self.COL_KIND) == kind
                        and self.project_store.get_value(child, self.COL_ITEM)
                        == item_value
                    ):
                        target = child
                        break
                    child = self.project_store.iter_next(child)
                path = self.project_store.get_path(target)
                self.project_tree.get_selection().select_path(path)
                self.project_tree.scroll_to_cell(path, None, True, 0.5, 0.0)
                return True
            tree_iter = self.project_store.iter_next(tree_iter)
        return False

    def _on_project_availability_changed(self, _name: str, _available: bool) -> None:
        """Redraw cached access colors without changing selection, rows or expansion."""

        self.project_tree.queue_draw()

    def _render_tree_name(
        self,
        _column: Gtk.TreeViewColumn,
        renderer: Gtk.CellRendererText,
        model: Gtk.TreeModel,
        tree_iter: Gtk.TreeIter,
        _data: object = None,
    ) -> None:
        """Render row names without changing their searchable stored values."""

        name = model.get_value(tree_iter, self.COL_TEXT)
        kind = model.get_value(tree_iter, self.COL_KIND)
        project_row = kind == "project"
        availability = getattr(self, "project_availability", None)
        unavailable = project_row and availability is not None and not availability.available.get(
            model.get_value(tree_iter, self.COL_PROJECT), True
        )
        # 2026-11-06: GTK riusa il renderer: azzerare foreground-set sulle
        # altre righe evita di propagare il rosso a figli o progetti accessibili.
        renderer.set_property("foreground", "#e01b24")
        renderer.set_property("foreground-set", unavailable)
        renderer.set_property("text", name)
        renderer.set_property("ypad", 12 if kind == "spacer" else 0)
        renderer.set_property("weight", Pango.Weight.BOLD if project_row else Pango.Weight.NORMAL)
        renderer.set_property("weight-set", True)
        self._set_project_row_background(renderer, project_row)

    def _render_tree_icon(
        self,
        _column: Gtk.TreeViewColumn,
        renderer: Gtk.CellRendererPixbuf,
        model: Gtk.TreeModel,
        tree_iter: Gtk.TreeIter,
        _data: object = None,
    ) -> None:
        """Render terminal, editor and browser icons below iconless projects."""

        kind = model.get_value(tree_iter, self.COL_KIND)
        project_row = kind == "project"
        self._set_project_row_background(renderer, project_row)
        renderer.set_property("visible", not project_row)
        # Gtk reuses one renderer for every row, so clear a custom bitmap before
        # selecting the themed or MIME icon belonging to the current item.
        renderer.set_property("pixbuf", None)
        if project_row:
            renderer.set_property("gicon", None)
            renderer.set_property("icon-name", None)
            return
        if kind == "editor":
            content_type, _uncertain = Gio.content_type_guess(
                model.get_value(tree_iter, self.COL_ITEM), None
            )
            renderer.set_property("icon-name", None)
            renderer.set_property("gicon", Gio.content_type_get_icon(content_type))
            return
        if kind == "browser":
            reference = (
                model.get_value(tree_iter, self.COL_PROJECT),
                model.get_value(tree_iter, self.COL_ITEM),
            )
            entry = self.browser_manager.pages.get(reference)
            renderer.set_property("gicon", None)
            if entry is not None and entry.private:
                renderer.set_property("icon-name", None)
                renderer.set_property("pixbuf", self.incognito_icon)
            else:
                renderer.set_property("icon-name", "web-browser")
            return
        icon_name = None
        if kind == "terminal":
            icon_name = DEFAULT_EXTRA_COMMAND_ICON
            config = getattr(self, "config", None)
            project = (
                config.find_project(model.get_value(tree_iter, self.COL_PROJECT))
                if config is not None
                else None
            )
            if project is not None:
                terminal_name_value = model.get_value(tree_iter, self.COL_ITEM)
                initial_command = project.get("terminal_commands", {}).get(
                    terminal_name_value, ""
                )
                if is_codex_launcher_command(initial_command):
                    renderer.set_property("gicon", None)
                    renderer.set_property("icon-name", None)
                    renderer.set_property("pixbuf", self.codex_icon)
                    return
                if is_claude_launcher_command(initial_command):
                    renderer.set_property("gicon", None)
                    renderer.set_property("icon-name", None)
                    renderer.set_property("pixbuf", self.claude_icon)
                    return
                configured_icon = project.get("terminal_icons", {}).get(
                    terminal_name_value,
                    DEFAULT_EXTRA_COMMAND_ICON,
                )
                theme = Gtk.IconTheme.get_default()
                if is_extra_command_icon(configured_icon) and theme.has_icon(
                    configured_icon
                ):
                    icon_name = configured_icon
        renderer.set_property("gicon", None)
        renderer.set_property("icon-name", icon_name)

    def _render_expander_cell(
        self,
        _column: Gtk.TreeViewColumn,
        renderer: Gtk.CellRendererPixbuf,
        model: Gtk.TreeModel,
        tree_iter: Gtk.TreeIter,
        _data: object = None,
    ) -> None:
        """Render a readable project toggle inside the shaded first cell."""

        project_row = model.get_value(tree_iter, self.COL_KIND) == "project"
        renderer.set_property("visible", project_row)
        renderer.set_property("icon-name", None)
        renderer.set_property(
            "gicon",
            Gio.ThemedIcon.new(
                "pan-down"
                if self.project_tree.row_expanded(model.get_path(tree_iter))
                else "pan-end"
            )
            if project_row
            else None,
        )
        self._set_project_row_background(
            renderer, project_row
        )

    def _render_activity_icon(
        self,
        _column: Gtk.TreeViewColumn,
        renderer: Gtk.CellRendererPixbuf,
        model: Gtk.TreeModel,
        tree_iter: Gtk.TreeIter,
        _data: object = None,
    ) -> None:
        """Show terminal activity or unsaved editor state beside the row."""

        active = model.get_value(tree_iter, self.COL_ACTIVITY)
        # 2026-10-12: i renderer finali invisibili non devono riservare celle;
        # la campanella o il pallino presente arriva fino al bordo destro.
        renderer.set_property("visible", active)
        renderer.set_property("icon-name", "media-record" if active else None)
        self._set_project_row_background(
            renderer, model.get_value(tree_iter, self.COL_KIND) == "project"
        )

    def _render_attention_icon(
        self,
        _column: Gtk.TreeViewColumn,
        renderer: Gtk.CellRendererPixbuf,
        model: Gtk.TreeModel,
        tree_iter: Gtk.TreeIter,
        _data: object = None,
    ) -> None:
        """Render the colored bell for terminals or editors needing attention."""

        attention = model.get_value(tree_iter, self.COL_ATTENTION)
        renderer.set_property("visible", attention)
        renderer.set_property("icon-name", None)
        renderer.set_property("pixbuf", self.attention_icon if attention else None)
        self._set_project_row_background(
            renderer, model.get_value(tree_iter, self.COL_KIND) == "project"
        )

    def _native_row_attention(self, identity: _SidebarIdentity) -> bool:
        """Return attention raised by a terminal or editor independently of manual bells."""

        kind, project_name, item = identity
        if kind == "terminal":
            terminal = self.terminals.terminals.get(
                terminal_key(project_name, item)
            )
            return terminal in self.attention_terminals
        if kind == "editor":
            entry = self.editor_workspace.editors.get((project_name, item))
            return bool(
                entry is not None
                and entry.document is not None
                and entry.document.attention
            )
        return False

    def _clear_manual_attention(
        self,
        identity: _SidebarIdentity,
        tree_iter: Gtk.TreeIter | None = None,
    ) -> None:
        """Consume one manual bell while preserving native terminal/editor attention."""

        if identity not in self.manual_attention:
            return
        self.manual_attention.discard(identity)
        target = tree_iter or self._find_sidebar_iter(identity)
        if target is not None:
            self.project_store.set_value(
                target,
                self.COL_ATTENTION,
                self._native_row_attention(identity),
            )

    def _render_pin_icon(
        self,
        _column: Gtk.TreeViewColumn,
        renderer: Gtk.CellRendererPixbuf,
        model: Gtk.TreeModel,
        tree_iter: Gtk.TreeIter,
        _data: object = None,
    ) -> None:
        """Show a pin at the right edge of pinned project rows only."""

        project_row = model.get_value(tree_iter, self.COL_KIND) == "project"
        project_name = model.get_value(tree_iter, self.COL_PROJECT)
        pinned = project_name in self.config.data.get("pinned_projects", [])
        renderer.set_property("visible", project_row and pinned)
        renderer.set_property(
            "icon-name", "view-pin-symbolic" if project_row and pinned else None
        )
        self._set_project_row_background(renderer, project_row)

    def _set_project_row_background(
        self, renderer: Gtk.CellRenderer, project_row: bool
    ) -> None:
        """Apply the theme-derived gray background only to project cells."""

        # 2026-08-17: una lieve miscela del colore testo con la base rimane
        # grigia e leggibile sia nei temi chiari sia in quelli scuri.
        renderer.set_property("cell-background-set", project_row)
        if project_row:
            renderer.set_property(
                "cell-background-rgba", self.project_row_background
            )

    def _on_tree_selection(self, selection: Gtk.TreeSelection) -> None:
        """Activate the selected terminal, editor or browser without expanding."""

        # 2026-08-17: GtkTreeStore rebuilds emit transient selections; accepting
        # them eagerly activated every project and defeated lazy repository load.
        if self.restoring_tree or self.startup_inactive or self.selecting_context_row:
            return
        model, tree_iter = selection.get_selected()
        if tree_iter is None:
            return
        project_name = model.get_value(tree_iter, self.COL_PROJECT)
        kind = model.get_value(tree_iter, self.COL_KIND)
        project = self.config.find_project(project_name)
        if not project:
            return
        item_value = model.get_value(tree_iter, self.COL_ITEM)
        if kind == "editor":
            self._activate_editor(project, item_value)
            return
        if kind == "browser":
            self._activate_browser(project, item_value)
            return
        if kind == "project":
            item_value = project.get("last_terminal") or (
                project["terminals"][0] if project["terminals"] else ""
            )
        self._activate(project, item_value)

    def _activate_editor(self, project: dict, relative_path: str) -> None:
        """Show an editor row while aligning the shared project-side context."""

        terminal_name_value = project.get("last_terminal") or (
            project["terminals"][0] if project["terminals"] else ""
        )
        # 2026-08-16: riutilizziamo l'attivazione del progetto senza mostrare il
        # VTE, così watcher e colonna destra seguono il file selezionato.
        self._activate(project, terminal_name_value, show_terminal=False)
        if not self.editor_workspace.show_editor(project["name"], relative_path):
            self._activate(project, terminal_name_value)
            return
        self.active_editor_ref = (project["name"], relative_path)
        document = self.editor_workspace.current_editor()
        if document is not None:
            self._configure_experimental(document)

    def _activate_browser(self, project: dict, identifier: str) -> None:
        """Show a browser row while aligning its shared project-side context."""

        terminal_name_value = project.get("last_terminal") or (
            project["terminals"][0] if project["terminals"] else ""
        )
        # 2026-08-17: come l'editor, il browser attiva watcher e pannello senza
        # creare il VTE relativo all'ultimo terminale configurato.
        self._activate(project, terminal_name_value, show_terminal=False)
        if not self.browser_manager.show_page(project["name"], identifier):
            self._activate(project, terminal_name_value)
            return
        self.active_editor_ref = None

    def _activate(
        self,
        project: dict,
        terminal_name_value: str,
        show_terminal: bool = True,
    ) -> None:
        """Switch terminal and project panel without remounting a shared watcher."""

        self._close_preview()
        availability = getattr(self, "project_availability", None)
        if availability is not None:
            availability.refresh(project["name"])
        previous_project_name = self.active_project_name
        project_changed = previous_project_name != project["name"]
        if project_changed and hasattr(self, "project_search"):
            self._close_project_search()
        valid_terminal = (
            terminal_name_value
            if terminal_name_value and terminal_name_value in project["terminals"]
            else ""
        )
        destination_changed = self.active_project_name is not None and (
            project_changed or self.active_terminal_name != valid_terminal
        )
        # 2026-08-16: il messaggio appartiene al contesto terminale/progetto in
        # cui è stato scritto e viene scartato soltanto passando a un altro.
        if destination_changed:
            self.panel.clear_message()
        self.active_terminal_name = valid_terminal
        if show_terminal:
            self.active_editor_ref = None
        self.add_terminal_button.set_sensitive(True)
        self.add_command_button.set_sensitive(True)
        extra_commands_button = getattr(self, "extra_commands_button", None)
        if extra_commands_button is not None:
            extra_commands_button.set_sensitive(True)
        self.resume_codex_button.set_sensitive(True)
        resume_claude_button = getattr(self, "resume_claude_button", None)
        if resume_claude_button is not None:
            resume_claude_button.set_sensitive(True)
        add_browser_button = getattr(self, "add_browser_button", None)
        if add_browser_button is not None:
            add_browser_button.set_sensitive(True)
        add_private_browser_button = getattr(self, "add_private_browser_button", None)
        if add_private_browser_button is not None:
            add_private_browser_button.set_sensitive(True)
        search_button = getattr(self, "search_button", None)
        if search_button is not None:
            search_button.set_sensitive(bool(getattr(self, "search_available", False)))
        self.right_notebook.set_sensitive(True)
        if valid_terminal:
            if show_terminal:
                # 2026-08-17: configured rows are cheap; only an explicit
                # terminal selection materializes its VTE/tmux client once.
                initial_command = project.get("terminal_commands", {}).get(
                    terminal_name_value
                )
                self.terminals.add(
                    project,
                    terminal_name_value,
                    initial_command=initial_command,
                )
                self.terminals.show(project["name"], terminal_name_value)
                self.editor_workspace.show_terminal()
            project["last_terminal"] = terminal_name_value
            self.config.data["active_terminal"] = terminal_key(
                project["name"], terminal_name_value
            )
            if not self.restoring_selection:
                self.config.save()
        else:
            self.terminal_stack.set_visible_child_name("__empty__")
            if show_terminal:
                self.editor_workspace.show_terminal()
            self.config.data["active_terminal"] = None
        if not project_changed:
            return
        # 2026-08-16: ogni cambio progetto riparte dalla vista Revisioni come
        # scelta esplicita, mentre filtri ed espansioni File restano persistiti.
        self.right_notebook.set_current_page(0)
        self.file_manager.set_active(False)
        self.active_project_name = project["name"]
        self._cancel_inactive_watcher_eviction(project["name"])
        # 2026-08-17: attach the cached project model before discovery; binding
        # it as supported avoids clearing clean repository roots during switch.
        self.panel.bind_project(project["name"], True)
        restoring_evicted_watchers = project["name"] in self.evicted_watcher_projects
        repositories = self._ensure_project_repositories(project)
        if restoring_evicted_watchers:
            restored_count = sum(
                1 for name, _repository in self.watchers if name == project["name"]
            )
            self.evicted_watcher_projects.discard(project["name"])
            self._debug_watcher_lifecycle(
                project["name"],
                f"watchers reinitialized count={restored_count}; full reconciliation queued",
            )
        for (name, _repository), watcher in self.watchers.items():
            watcher.set_active(name == self.active_project_name)
        if previous_project_name is not None:
            self._schedule_inactive_watcher_eviction(previous_project_name)
        self.panel.set_repositories(
            repositories, project["name"] in self.discovery_by_project
        )
        SlateWindow._refresh_repository_errors(self, project["name"])
        for repository in repositories:
            cached = self.snapshots.get((project["name"], repository))
            if cached:
                self.panel.update_status(*cached, repository)
        self._update_active_revision_count()
        self._queue_unattended_project_verification(project["name"])

    def _on_row_expanded(
        self, _tree: Gtk.TreeView, tree_iter: Gtk.TreeIter, _path: Gtk.TreePath
    ) -> None:
        """Persist expansion only when it changes through the tree interaction."""

        if self.restoring_tree:
            return
        name = self.project_store.get_value(tree_iter, self.COL_PROJECT)
        expanded = self.config.data["expanded_projects"]
        if name not in expanded:
            expanded.append(name)
            self.config.save()

    def _can_select_project_row(
        self,
        _selection: Gtk.TreeSelection,
        model: Gtk.TreeModel,
        path: Gtk.TreePath,
        _currently_selected: bool,
    ) -> bool:
        """Keep the final spacing row inert while allowing every real item."""

        tree_iter = model.get_iter(path)
        return model.get_value(tree_iter, self.COL_KIND) != "spacer"

    def _on_row_collapsed(
        self, _tree: Gtk.TreeView, tree_iter: Gtk.TreeIter, _path: Gtk.TreePath
    ) -> None:
        """Persist an explicit project collapse without affecting other rows."""

        if self.restoring_tree:
            return
        name = self.project_store.get_value(tree_iter, self.COL_PROJECT)
        expanded = self.config.data["expanded_projects"]
        if name in expanded:
            expanded.remove(name)
            self.config.save()

    def _on_tree_button(self, tree: Gtk.TreeView, event: Gdk.EventButton) -> bool:
        """Suppress parent double-click expansion and open contextual actions."""

        self.project_drag_candidate = None
        hit = tree.get_path_at_pos(int(event.x), int(event.y))
        if hit:
            path = hit[0]
            tree_iter = self.project_store.get_iter(path)
            kind = self.project_store.get_value(tree_iter, self.COL_KIND)
            if kind == "spacer":
                return True
            if (
                event.button == 1
                and kind == "project"
                and hit[1] is self.project_expander_column
            ):
                tree.get_selection().select_path(path)
                if tree.row_expanded(path):
                    tree.collapse_row(path)
                else:
                    tree.expand_row(path, False)
                tree.queue_draw()
                return True
            if (
                event.button == 1
                and event.state & Gdk.ModifierType.CONTROL_MASK
            ):
                self.project_drag_candidate = (
                    (
                        kind,
                        self.project_store.get_value(tree_iter, self.COL_PROJECT),
                        self.project_store.get_value(tree_iter, self.COL_ITEM),
                    ),
                    path.copy(),
                    int(event.x),
                    int(event.y),
                )
                # Il press Ctrl non seleziona la sorgente: un riordino non deve
                # cambiare terminale, editor o progetto attivo.
                return True
            if event.button == 3:
                # 2026-10-01: il menu deve poter rimuovere una campanella senza
                # consumarla semplicemente selezionando la sua riga col destro.
                self.selecting_context_row = True
                tree.get_selection().select_path(path)
                self.selecting_context_row = False
                self._show_tree_menu(kind, event)
                return True
            selection = tree.get_selection()
            editor_click = event.button == 1 and kind == "editor"
            already_selected = event.button == 1 and selection.path_is_selected(path)
            selection.select_path(path)
            # 2026-10-15: la riga già selezionata non emette changed; il clic
            # deve comunque riattivare l'editor e restituirgli la tastiera.
            # 2026-10-30: anche terminali, browser e progetti già evidenziati
            # devono tornare visibili dopo l'apertura di un file nella workspace.
            if already_selected:
                self._on_tree_selection(selection)
            if event.button == 1 and kind in {"terminal", "editor", "browser"}:
                self._clear_manual_attention(
                    (
                        kind,
                        self.project_store.get_value(tree_iter, self.COL_PROJECT),
                        self.project_store.get_value(tree_iter, self.COL_ITEM),
                    ),
                    tree_iter,
                )
            if (
                event.button == 1
                and event.type == Gdk.EventType.DOUBLE_BUTTON_PRESS
                and kind == "editor"
            ):
                # 2026-08-20: il doppio clic sulla riga editor collega il file
                # centrale al browser Files senza cambiare filtri o ricrearlo.
                self.right_notebook.set_current_page(1)
                relative_path = self.project_store.get_value(
                    tree_iter, self.COL_ITEM
                )
                self.file_manager.reveal_path(relative_path)
                return True
            if event.type == Gdk.EventType.DOUBLE_BUTTON_PRESS and kind == "project":
                return True
            # 2026-10-15: il gestore GTK predefinito riprenderebbe il focus
            # appena assegnato all'editor durante la selezione della riga.
            if editor_click:
                return True
        return False

    def _on_tree_button_release(
        self, _tree: Gtk.TreeView, _event: Gdk.EventButton
    ) -> bool:
        """Discard a Ctrl press that ended before crossing the drag threshold."""

        self.project_drag_candidate = None
        return False

    def _on_tree_motion(self, tree: Gtk.TreeView, event: Gdk.EventMotion) -> bool:
        """Start one internal sidebar drag after Ctrl+left crosses GTK's threshold."""

        candidate = self.project_drag_candidate
        if candidate is None:
            return False
        required = Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.BUTTON1_MASK
        if event.state & required != required:
            self.project_drag_candidate = None
            return False
        identity, path, start_x, start_y = candidate
        if not tree.drag_check_threshold(
            start_x, start_y, int(event.x), int(event.y)
        ):
            return True
        self.project_drag_candidate = None
        self.project_drag_source = identity
        context = tree.drag_begin(
            self.project_drag_targets, self.PROJECT_DRAG_ACTIONS, 1, event
        )
        Gtk.drag_set_icon_surface(context, tree.create_row_drag_icon(path))
        return True

    def _sidebar_drop_order(
        self,
        source: _SidebarIdentity,
        target: _SidebarIdentity,
        before: bool,
    ) -> list[object] | None:
        """Plan a valid project or same-project child reorder without mutating state."""

        source_kind, source_project, source_item = source
        target_kind, target_project, target_item = target
        if source_kind == "project":
            if target_kind != "project":
                return None
            names = [project["name"] for project in self.config.data["projects"]]
            return _moved_sequence(names, source_project, target_project, before)
        if (
            source_kind not in {"terminal", "editor", "browser"}
            or target_kind not in {"terminal", "editor", "browser"}
            or source_project != target_project
        ):
            return None
        project = self.config.find_project(source_project)
        if project is None:
            return None
        items = [
            (item.get("kind", ""), item.get("value", ""))
            for item in project.setdefault("item_order", [])
        ]
        return _moved_sequence(
            items,
            (source_kind, source_item),
            (target_kind, target_item),
            before,
        )

    def _sidebar_drop_at(
        self, tree: Gtk.TreeView, x: int, y: int
    ) -> tuple[
        _SidebarIdentity,
        bool,
        Gtk.TreePath,
        Gtk.TreeViewDropPosition,
    ] | None:
        """Resolve coordinates to one effective drop on the same sidebar level."""

        source = self.project_drag_source
        if source is None:
            return None
        destination = tree.get_dest_row_at_pos(x, y)
        if destination is None:
            return None
        # 2026-08-17: PyGObject omette il gboolean C dalla tupla restituita;
        # il binding GTK 3 espone quindi soltanto TreePath e posizione.
        path, position = destination
        target_iter = self.project_store.get_iter(path)
        target = (
            self.project_store.get_value(target_iter, self.COL_KIND),
            self.project_store.get_value(target_iter, self.COL_PROJECT),
            self.project_store.get_value(target_iter, self.COL_ITEM),
        )
        before = position in {
            Gtk.TreeViewDropPosition.BEFORE,
            Gtk.TreeViewDropPosition.INTO_OR_BEFORE,
        }
        normalized = (
            Gtk.TreeViewDropPosition.BEFORE
            if before
            else Gtk.TreeViewDropPosition.AFTER
        )
        if self._sidebar_drop_order(source, target, before) is None:
            return None
        indicator_path = path
        if source[0] == "project" and not before:
            # 2026-08-17: AFTER su un parent viene disegnato da GTK subito sotto
            # l'intestazione, sembrando un drop interno. Mostriamo invece il
            # confine dopo l'intero blocco progetto, inclusi i figli visibili.
            next_project = self.project_store.iter_next(target_iter)
            if next_project is not None:
                indicator_path = self.project_store.get_path(next_project)
                normalized = Gtk.TreeViewDropPosition.BEFORE
            else:
                last_child = self.project_store.iter_children(target_iter)
                if last_child is not None:
                    following_child = self.project_store.iter_next(last_child)
                    while following_child is not None:
                        last_child = following_child
                        following_child = self.project_store.iter_next(last_child)
                    indicator_path = self.project_store.get_path(last_child)
        return target, before, indicator_path, normalized

    def _find_sidebar_iter(
        self, identity: _SidebarIdentity
    ) -> Gtk.TreeIter | None:
        """Find a sidebar row by its stable kind, project and item identity."""

        kind, project_name, item = identity
        # 2026-08-17: la ricerca sui due soli livelli usa identità stabili invece
        # dei TreePath, che cambiano proprio durante il riordino in-place.
        parent = self.project_store.get_iter_first()
        while parent:
            if kind == "project":
                if self.project_store.get_value(parent, self.COL_PROJECT) == project_name:
                    return parent
            else:
                child = self.project_store.iter_children(parent)
                while child:
                    if (
                        self.project_store.get_value(child, self.COL_KIND) == kind
                        and self.project_store.get_value(child, self.COL_PROJECT)
                        == project_name
                        and self.project_store.get_value(child, self.COL_ITEM) == item
                    ):
                        return child
                    child = self.project_store.iter_next(child)
            parent = self.project_store.iter_next(parent)
        return None

    def _apply_sidebar_drop(
        self,
        source: _SidebarIdentity,
        target: _SidebarIdentity,
        before: bool,
    ) -> bool:
        """Persist and mirror one already validated sidebar reorder in place."""

        reordered = self._sidebar_drop_order(source, target, before)
        source_iter = self._find_sidebar_iter(source)
        target_iter = self._find_sidebar_iter(target)
        if reordered is None or source_iter is None or target_iter is None:
            return False
        if source[0] == "project":
            projects_by_name = {
                project["name"]: project for project in self.config.data["projects"]
            }
            requested_projects = [
                projects_by_name[str(name)] for name in reordered
            ]
            pinned_names = self.config.data.get("pinned_projects", [])
            if pinned_names:
                self.config.data["projects"] = self._ordered_top_level_projects(
                    requested_projects
                )
                # 2026-10-01: il DnD può riordinare soltanto la fascia libera;
                # ricostruire il modello impedisce di separare i pin FIFO.
                self.config.save()
                self._populate_projects()
                self._select_tree_row(source[1], "", "project")
                return True
            self.config.data["projects"] = requested_projects
        else:
            project = self.config.find_project(source[1])
            if project is None:
                return False
            project["item_order"] = [
                {"kind": str(kind), "value": str(value)}
                for kind, value in reordered
            ]
        if before:
            self.project_store.move_before(source_iter, target_iter)
        else:
            self.project_store.move_after(source_iter, target_iter)
        self.config.save()
        return True

    def _clear_tree_drag_destination(self, tree: Gtk.TreeView) -> None:
        """Remove GTK's insertion marker after an invalid or completed drag."""

        tree.set_drag_dest_row(None, Gtk.TreeViewDropPosition.BEFORE)

    def _on_tree_drag_data_get(
        self,
        _tree: Gtk.TreeView,
        _context: Gdk.DragContext,
        selection_data: Gtk.SelectionData,
        _info: int,
        _time: int,
    ) -> None:
        """Publish an opaque same-widget token without serializing row contents."""

        if self.project_drag_source is not None:
            selection_data.set(
                selection_data.get_target(), 8, self.PROJECT_DRAG_PAYLOAD
            )

    def _on_tree_drag_motion(
        self,
        tree: Gtk.TreeView,
        context: Gdk.DragContext,
        x: int,
        y: int,
        time: int,
    ) -> bool:
        """Expose a move cursor and insertion marker only for valid destinations."""

        drop = self._sidebar_drop_at(tree, x, y)
        if drop is None:
            self._clear_tree_drag_destination(tree)
            Gdk.drag_status(context, Gdk.DragAction(0), time)
            return True
        _target, _before, path, position = drop
        tree.set_drag_dest_row(path, position)
        protocol_action = context.get_suggested_action()
        if protocol_action not in {Gdk.DragAction.COPY, Gdk.DragAction.MOVE}:
            protocol_action = Gdk.DragAction.COPY
        Gdk.drag_status(context, protocol_action, time)
        return True

    def _on_tree_drag_drop(
        self,
        tree: Gtk.TreeView,
        context: Gdk.DragContext,
        x: int,
        y: int,
        time: int,
    ) -> bool:
        """Request the internal token only after validating the final coordinates."""

        if self._sidebar_drop_at(tree, x, y) is None:
            self._clear_tree_drag_destination(tree)
            return False
        target = tree.drag_dest_find_target(context, None)
        if target is None:
            return False
        tree.drag_get_data(context, target, time)
        return True

    def _on_tree_drag_data_received(
        self,
        tree: Gtk.TreeView,
        context: Gdk.DragContext,
        x: int,
        y: int,
        selection_data: Gtk.SelectionData,
        _info: int,
        time: int,
    ) -> None:
        """Apply a valid internal reorder and finish the DnD transaction once."""

        source = self.project_drag_source
        drop = self._sidebar_drop_at(tree, x, y)
        payload = bytes(selection_data.get_data() or b"")
        success = False
        if source is not None and drop is not None and payload == self.PROJECT_DRAG_PAYLOAD:
            target, before, _path, _position = drop
            success = self._apply_sidebar_drop(source, target, before)
        self._clear_tree_drag_destination(tree)
        Gtk.drag_finish(context, success, False, time)

    def _on_tree_drag_leave(
        self, tree: Gtk.TreeView, _context: Gdk.DragContext, _time: int
    ) -> None:
        """Clear insertion feedback when the pointer exits the sidebar."""

        self._clear_tree_drag_destination(tree)

    def _on_tree_drag_end(
        self, tree: Gtk.TreeView, _context: Gdk.DragContext
    ) -> None:
        """Release all transient drag state after success or cancellation."""

        self.project_drag_candidate = None
        self.project_drag_source = None
        self._clear_tree_drag_destination(tree)

    def _on_tree_popup_menu(self, _tree: Gtk.TreeView) -> bool:
        """Open the selected row context menu from Menu or Shift+F10."""

        model, tree_iter = self.project_tree.get_selection().get_selected()
        if tree_iter is None:
            return False
        self._show_tree_menu(model.get_value(tree_iter, self.COL_KIND), None)
        return True

    def _show_tree_menu(
        self, kind: str, event: Gdk.EventButton | None
    ) -> None:
        """Show actions appropriate to a project or one of its child rows."""

        menu = Gtk.Menu()
        if kind == "project":
            add_item = Gtk.MenuItem(label="Open Terminal")
            project = self._selected_project()
            pinned = bool(
                project
                and project["name"]
                in self.config.data.get("pinned_projects", [])
            )
            pin_item = Gtk.MenuItem(label="Remove Pin" if pinned else "Pin Project")
            remove_item = Gtk.MenuItem(label="Remove Project")
            add_item.connect("activate", self._on_add_terminal)
            pin_item.connect("activate", self._on_toggle_project_pin)
            remove_item.connect("activate", self._on_remove_project)
            menu.append(add_item)
            menu.append(pin_item)
            menu.append(Gtk.SeparatorMenuItem())
            menu.append(remove_item)
        elif kind == "terminal":
            rename_item = Gtk.MenuItem(label="Rename")
            rename_item.set_tooltip_text("Rename terminal (F2)")
            close_item = Gtk.MenuItem(label="Close")
            rename_item.connect("activate", self._prompt_terminal_rename)
            close_item.connect("activate", self._on_close_terminal)
            menu.append(rename_item)
            menu.append(close_item)
        elif kind == "editor":
            close_item = Gtk.MenuItem(label="Close")
            close_item.connect("activate", self._on_close_editor)
            menu.append(close_item)
        elif kind == "browser":
            close_item = Gtk.MenuItem(label="Close")
            close_item.connect("activate", self._on_close_browser)
            menu.append(close_item)
        if kind in {"terminal", "editor", "browser"}:
            identity = self._selected_sidebar_identity()
            if identity is not None:
                bell_item = Gtk.MenuItem(
                    label=(
                        "Remove Bell"
                        if identity in self.manual_attention
                        else "Add Bell"
                    )
                )
                bell_item.connect("activate", self._on_toggle_manual_attention)
                menu.prepend(bell_item)
        menu.show_all()
        if event is not None:
            menu.popup_at_pointer(event)
        else:
            menu.popup_at_widget(
                self.project_tree,
                Gdk.Gravity.CENTER,
                Gdk.Gravity.CENTER,
                None,
            )

    def _selected_sidebar_identity(self) -> _SidebarIdentity | None:
        """Return the stable identity of the selected actionable child row."""

        model, tree_iter = self.project_tree.get_selection().get_selected()
        if tree_iter is None:
            return None
        kind = model.get_value(tree_iter, self.COL_KIND)
        if kind not in {"terminal", "editor", "browser"}:
            return None
        return (
            kind,
            model.get_value(tree_iter, self.COL_PROJECT),
            model.get_value(tree_iter, self.COL_ITEM),
        )

    def _on_toggle_manual_attention(self, _item: Gtk.MenuItem) -> None:
        """Toggle a runtime bell on the explicitly selected project child."""

        identity = self._selected_sidebar_identity()
        if identity is None:
            return
        if identity in self.manual_attention:
            self.manual_attention.remove(identity)
        else:
            self.manual_attention.add(identity)
        tree_iter = self._find_sidebar_iter(identity)
        if tree_iter is not None:
            self.project_store.set_value(
                tree_iter,
                self.COL_ATTENTION,
                identity in self.manual_attention
                or self._native_row_attention(identity),
            )

    def _on_toggle_project_pin(self, _item: Gtk.MenuItem) -> None:
        """Add or remove the selected project from the persistent FIFO pin list."""

        project = self._selected_project()
        if project is None:
            return
        pinned = self.config.data.setdefault("pinned_projects", [])
        if project["name"] in pinned:
            pinned.remove(project["name"])
        else:
            pinned.append(project["name"])
        self._apply_project_order(list(self.config.data["projects"]))

    def _on_close_editor(self, *_args: object) -> None:
        """Close the selected editor row while protecting unsaved changes."""

        model, tree_iter = self.project_tree.get_selection().get_selected()
        if tree_iter is None or model.get_value(tree_iter, self.COL_KIND) != "editor":
            return
        reference = (
            model.get_value(tree_iter, self.COL_PROJECT),
            model.get_value(tree_iter, self.COL_ITEM),
        )
        self.editor_workspace.request_close_reference(reference)

    def _on_close_browser(self, *_args: object) -> None:
        """Close the runtime browser explicitly targeted in the project tree."""

        model, tree_iter = self.project_tree.get_selection().get_selected()
        if tree_iter is None or model.get_value(tree_iter, self.COL_KIND) != "browser":
            return
        reference = (
            model.get_value(tree_iter, self.COL_PROJECT),
            model.get_value(tree_iter, self.COL_ITEM),
        )
        self.browser_manager.close_page(reference)

    def _on_key_press(self, _widget: Gtk.Widget, event: Gdk.EventKey) -> bool:
        """Close previews or handle global shortcuts while preserving tree arrows."""

        focused = self.get_focus()
        if focused is self.panel.message:
            # 2026-10-12: il testo di commit possiede ogni battuta; la preview
            # visibile non deve catturare E, A, Space o F5 mentre si scrive.
            return False
        if isinstance(focused, Gtk.Entry):
            # 2026-10-13: un campo di ricerca nell'editor coperto non possiede
            # più la tastiera; gli input ancora visibili conservano i loro tasti.
            covered_entry = self.preview.get_visible() and (
                SlateWindow._is_widget_below(focused, self.editor_workspace)
                or SlateWindow._is_widget_below(focused, self.project_tree)
            )
            if not covered_entry:
                return False
        modifiers = event.state & Gtk.accelerator_get_default_mod_mask()
        if (
            Gdk.keyval_to_lower(event.keyval) == Gdk.KEY_f
            and modifiers
            == (
                Gdk.ModifierType.CONTROL_MASK
                | Gdk.ModifierType.SHIFT_MASK
            )
        ):
            # 2026-08-20: la ricerca progetto precede l'editor perché il suo
            # gestore storico considera Ctrl+Shift+F equivalente a Ctrl+F.
            self._show_project_search()
            return True
        if (
            event.keyval == Gdk.KEY_Escape
            and hasattr(self, "project_search")
            and self.project_search.get_visible()
        ):
            self._close_project_search()
            return True
        if self.project_search.get_visible():
            # 2026-09-02: l'overlay opaco possiede i propri tasti; nessuna
            # scorciatoia deve raggiungere le viste ancora montate sotto di lui.
            return False
        project_tree = getattr(self, "project_tree", None)
        if (Gdk.keyval_to_lower(event.keyval) == Gdk.KEY_w
                and modifiers == Gdk.ModifierType.CONTROL_MASK
                and focused is not None and project_tree is not None
                and SlateWindow._is_widget_below(focused, project_tree)):
            # 2026-11-11: dalla prima colonna Ctrl+W riguarda la riga browser
            # selezionata, anche se il contenuto centrale è coperto dall'editor.
            # Le altre shortcut restano al proprietario del focus corrente.
            identity = SlateWindow._selected_sidebar_identity(self)
            if identity is not None and identity[0] == "browser":
                self.browser_manager.close_page((identity[1], identity[2]))
                return True
            # 2026-11-22: Ctrl+W sulla riga editor chiude quel riferimento,
            # anche se la vista centrale è coperta. Consumare pure l'annullamento
            # del salvataggio impedisce di chiudere un'altra vista sottostante.
            if identity is not None and identity[0] == "editor":
                self.editor_workspace.request_close_reference((identity[1], identity[2]))
                return True
        if event.keyval == Gdk.KEY_F2 and modifiers == Gdk.ModifierType(0):
            # F2 riguarda la scheda terminale selezionata: gli handler delle
            # viste contestuali non devono intercettarlo prima della rinomina.
            if self._selected_terminal() is not None:
                self._prompt_terminal_rename(send_codex_rename=True)
                return True
            return False
        # 2026-10-13: GTK può lasciare il focus all'editor coperto quando la
        # preview è visibile; i suoi tasti appartengono alla preview, mentre la
        # colonna Revisioni/File mantiene i propri comandi contestuali.
        preview_visible = self.preview.get_visible()
        preview_has_focus = focused is not None and SlateWindow._is_widget_below(
            focused, self.preview
        )
        workspace_focused = focused is not None and not preview_has_focus and (
            SlateWindow._is_widget_below(focused, self.editor_workspace)
        )
        project_tree = getattr(self, "project_tree", None)
        sidebar_covered_focus = (
            focused is not None and not preview_has_focus and project_tree is not None
            and SlateWindow._is_widget_below(focused, project_tree)
        )
        preview_key_target = preview_visible and (
            focused is None or preview_has_focus or workspace_focused or sidebar_covered_focus
        )
        if preview_key_target and self.preview.handle_key(event):
            return True
        # 2026-10-13: una vista centrale visibile non possiede necessariamente
        # il focus; F5 in Files e i comandi della sidebar non vanno al browser.
        if (
            not preview_visible and workspace_focused
            and self.browser_manager.handle_key(event)
        ):
            return True
        if (
            Gdk.keyval_to_lower(event.keyval) == Gdk.KEY_b
            and event.state & Gdk.ModifierType.CONTROL_MASK
            and preview_visible
            and preview_key_target
            and not self.project_search.get_visible()
        ):
            if not self.preview.go_to_definition():
                self._show_error("Place the preview cursor on a source symbol first.")
            return True
        if (
            not preview_visible and workspace_focused
            and self.editor_workspace.handle_key(event)
        ):
            return True
        if event.keyval == Gdk.KEY_Escape and preview_visible:
            self._close_preview()
            return True
        if event.keyval == Gdk.KEY_q and event.state & Gdk.ModifierType.CONTROL_MASK:
            self._request_close()
            return True
        return False

    def _on_project_search(self, _button: Gtk.Widget) -> None:
        """Open project-content search from the HeaderBar action."""

        self._show_project_search()

    def _show_project_search(self) -> None:
        """Open or refocus the ephemeral search for the active project."""

        if not self.search_available:
            self._show_error(
                "Project search is unavailable: install ripgrep (rg) to enable it."
            )
            return
        project = self.config.find_project(self.active_project_name or "")
        if project is None:
            return
        if self.project_search.get_visible():
            self.project_search.focus_query()
            return
        self._close_preview()
        self._raise_project_search()
        self.project_search.open(project["name"], project["path"])

    def _raise_project_search(self) -> None:
        """Keep global search above a diff-editor overlay created later."""

        # 2026-10-01: GtkOverlay paints children by stacking order; the
        # diff-editor is created after Search and would otherwise cover it while
        # shortcuts and focus continue acting on the hidden search surface.
        self.content_overlay.reorder_overlay(self.project_search, -1)

    def _start_definition_search(
        self, source_root: str, source_path: str, symbol: str
    ) -> None:
        """Resolve one editor or preview symbol asynchronously within its project."""

        if not self.search_available:
            self._show_error(
                "Go to Definition is unavailable: install ripgrep (rg)."
            )
            return
        project = self.config.find_project(self.active_project_name or "")
        if project is None:
            return
        project_root = Path(project["path"]).resolve()
        source = (Path(source_root).resolve() / source_path).resolve()
        try:
            relative_source = str(source.relative_to(project_root))
        except ValueError:
            self._show_error("Go to Definition rejected a path outside the project.")
            return
        if self.definition_search is not None:
            self.definition_search.cancel()
        # 2026-09-02: una ricerca per volta evita risultati tardivi appartenenti
        # a un simbolo o progetto non più attivo, mantenendo il flusso event-driven.
        self.definition_search = DefinitionSearch(
            str(project_root),
            symbol,
            partial(
                self._on_definition_search_complete,
                project["name"],
                str(project_root),
                relative_source,
            ),
        )

    def _on_definition_search_complete(
        self,
        project_name: str,
        project_root: str,
        source_path: str,
        symbol: str,
        results: tuple[SearchResult, ...],
        completion: SearchCompletion,
    ) -> None:
        """Open one definition directly or show the existing result chooser."""

        self.definition_search = None
        if project_name != self.active_project_name:
            return
        if completion.error:
            self._show_error(f"Go to Definition failed: {completion.error}")
            return

        def candidate_key(result: SearchResult) -> tuple[bool, bool, str, int]:
            """Prioritize the current file and then its source-language suffix."""

            return (
                result.path != source_path,
                Path(result.path).suffix != Path(source_path).suffix,
                result.path,
                result.line,
            )

        unique = {(result.path, result.line): result for result in results}
        ordered = tuple(sorted(unique.values(), key=candidate_key))
        if not ordered:
            # 2026-09-06: una ricerca strutturale senza risultati degrada alla
            # ricerca testuale già disponibile, mantenendo il simbolo modificabile.
            self._close_preview()
            self._raise_project_search()
            self.project_search.search_for(
                project_name, project_root, symbol
            )
            return
        if len(ordered) == 1:
            self._edit_search_result_internal(ordered[0].path, ordered[0].line)
            return
        self._close_preview()
        self._raise_project_search()
        self.project_search.show_definition_results(
            project_name, project_root, symbol, ordered
        )

    def _close_project_search(self) -> None:
        """Cancel project search and reveal the unchanged workbench below it."""

        if not hasattr(self, "project_search"):
            return
        self.project_search.dismiss()

    def _prompt_terminal_rename(
        self, *_args: object, send_codex_rename: bool = False
    ) -> None:
        """Request a terminal session name in a modal text-entry dialog."""

        selected = self._selected_terminal()
        if selected is None:
            return
        project, old_name = selected
        project_name = project["name"]
        # 2026-11-05: una seconda F2 non deve accodare una rinomina sul nome
        # originale mentre tmux sta ancora completando la prima.
        pending = getattr(self, "pending_terminal_renames", None)
        if pending is None:
            pending = self.pending_terminal_renames = set()
        rename_key = (project_name, old_name)
        if rename_key in pending:
            return
        dialog = Gtk.Dialog(
            title="Rename Terminal",
            transient_for=self,
            modal=True,
        )
        dialog.add_buttons(
            "Cancel", Gtk.ResponseType.CANCEL, "Rename", Gtk.ResponseType.OK
        )
        entry = Gtk.Entry()
        entry.set_text(old_name)
        entry.select_region(0, -1)
        entry.set_activates_default(True)
        entry.set_margin_start(12)
        entry.set_margin_end(12)
        entry.set_margin_top(12)
        entry.set_margin_bottom(12)
        dialog.get_content_area().add(entry)
        dialog.set_default_response(Gtk.ResponseType.OK)
        dialog.show_all()
        response = dialog.run()
        clean_name = entry.get_text().strip()
        dialog.destroy()
        if response != Gtk.ResponseType.OK or clean_name == old_name:
            return
        error = self._validate_terminal_name(project, clean_name, old_name)
        if error:
            self._show_error(error)
            return

        def renamed(success: bool) -> None:
            """Update config and tree only after the session rename succeeds."""

            pending.discard(rename_key)
            if not success or not project or old_name not in project["terminals"]:
                return
            index = project["terminals"].index(old_name)
            project["terminals"][index] = clean_name
            terminal_commands = project.setdefault("terminal_commands", {})
            if old_name in terminal_commands:
                # 2026-08-18: il launcher appartiene al terminale persistente,
                # quindi una rinomina deve conservarne il comportamento.
                terminal_commands[clean_name] = terminal_commands.pop(old_name)
            # 2026-10-16: renaming the tab must retain its original history.
            history_ids = project.setdefault("terminal_history_ids", {})
            if old_name in history_ids:
                history_ids[clean_name] = history_ids.pop(old_name)
            terminal_icons = project.setdefault("terminal_icons", {})
            if old_name in terminal_icons:
                terminal_icons[clean_name] = terminal_icons.pop(old_name)
            for item in project.setdefault("item_order", []):
                if item.get("kind") == "terminal" and item.get("value") == old_name:
                    item["value"] = clean_name
                    break
            if project.get("last_terminal") == old_name:
                project["last_terminal"] = clean_name
            # 2026-11-05: la rinomina aggiorna il progetto di origine senza
            # riattivarlo se l'utente è passato a un altro progetto o elemento.
            active_reference = self.config.data.get("active_terminal") == terminal_key(project_name, old_name)
            selected_now = self._selected_terminal()
            still_selected = (self.active_project_name == project_name and active_reference
                              and selected_now is not None and selected_now[0]["name"] == project_name
                              and selected_now[1] == old_name
                              and self.editor_workspace.get_visible_child() is self.editor_workspace.terminal_page
                              and not self.preview.get_visible() and not self.project_search.get_visible())
            if active_reference:
                self.config.data["active_terminal"] = terminal_key(project_name, clean_name)
            self.config.save()
            self._populate_projects()
            if still_selected:
                self._select_tree_row(project_name, clean_name)
            # 2026-10-08: F2 sincronizza la rinomina con Codex soltanto dopo
            # il successo di tmux e della configurazione locale.
            if send_codex_rename:
                self.terminals.request_agent_rename(project_name, clean_name)

        pending.add(rename_key)
        self.terminals.rename(project_name, old_name, clean_name, renamed)

    def _on_add_project(self, _button: Gtk.Widget) -> None:
        """Choose and explicitly add one local project directory."""

        dialog = Gtk.FileChooserDialog(
            title="New Project",
            transient_for=self,
            action=Gtk.FileChooserAction.SELECT_FOLDER,
        )
        dialog.add_buttons(
            "Cancel", Gtk.ResponseType.CANCEL, "Add", Gtk.ResponseType.OK
        )
        response = dialog.run()
        selected = dialog.get_filename()
        dialog.destroy()
        if response != Gtk.ResponseType.OK or not selected:
            return
        path = str(Path(selected).resolve())
        if any(project["path"] == path for project in self.config.data["projects"]):
            self._show_error("The project has already been added.")
            return
        name = Path(path).name
        error = self._validate_project_name(name)
        if error:
            self._show_error(error)
            return
        project = new_project_config(name, path, ("main",))
        self.config.data["projects"].append(project)
        self.config.data["expanded_projects"].append(name)
        self.config.save()
        self._populate_projects()
        self.empty_label.hide()
        self._select_tree_row(name, "main")

    def _on_remove_project(self, _button: Gtk.Widget) -> None:
        """Ask whether configured terminal sessions should survive project removal."""

        project = self._selected_project()
        if not project:
            return
        self.editor_workspace.request_close_project(
            project["name"], partial(self._after_project_editors_closed, project)
        )

    def _after_project_editors_closed(
        self, project: dict, proceed: bool
    ) -> None:
        """Continue project removal only after dirty editors are resolved."""

        if proceed:
            self.terminals.query_panes(
                partial(self._show_remove_project_dialog, project)
            )

    def _show_remove_project_dialog(
        self, project: dict, panes: list[PaneInfo]
    ) -> None:
        """List project foreground activity before removal or termination."""

        project_sessions = {
            session_name(project["name"], terminal_name_value)
            for terminal_name_value in project["terminals"]
        }
        relevant = [pane for pane in panes if pane.session in project_sessions]
        dialog = Gtk.MessageDialog(
            transient_for=self,
            modal=True,
            message_type=Gtk.MessageType.WARNING,
            buttons=Gtk.ButtonsType.NONE,
            text=f"Remove {project['name']} from SLATE?",
        )
        if not relevant:
            # 2026-08-17: senza sessioni tmux reali non esiste alcuna scelta
            # lascia/termina; proporla in base alla sola config è fuorviante.
            dialog.format_secondary_text(
                "No running tmux sessions were found. "
                "The project files will not be deleted."
            )
            dialog.add_button("Cancel", Gtk.ResponseType.CANCEL)
            dialog.add_button("Remove", Gtk.ResponseType.OK)
            response = dialog.run()
            dialog.destroy()
            if response == Gtk.ResponseType.OK:
                for terminal_name_value in tuple(project["terminals"]):
                    self.terminals.forget(project["name"], terminal_name_value)
                self._finish_project_removal(project)
            return
        details = ["You can leave tmux sessions in the background or terminate them."]
        for pane in relevant:
            if pane.running_process:
                details.append(f"⚠ {pane.session}: {pane.command} is running")
            else:
                details.append(f"✓ {pane.session}: shell at prompt")
        dialog.format_secondary_text("\n".join(details))
        dialog.add_button("Cancel", Gtk.ResponseType.CANCEL)
        dialog.add_button("Leave in Background", 1)
        dialog.add_button("Terminate Sessions", 2)
        response = dialog.run()
        dialog.destroy()
        if response == 1:
            for terminal_name_value in tuple(project["terminals"]):
                self.terminals.forget(project["name"], terminal_name_value)
            self._finish_project_removal(project)
        elif response == 2:
            self._kill_project_sessions(project)

    def _kill_project_sessions(self, project: dict) -> None:
        """Terminate every project session before removing its configuration."""

        pending = set(project["terminals"])
        if not pending:
            self._finish_project_removal(project)
            return

        def make_closed(name: str):
            """Create a completion handler for one terminal name."""

            def closed(success: bool) -> None:
                """Finish removal only when all explicit kills succeed."""

                if success:
                    pending.discard(name)
                if not pending:
                    self._finish_project_removal(project)

            return closed

        for terminal_name_value in tuple(pending):
            self.terminals.close(
                project["name"], terminal_name_value, make_closed(terminal_name_value)
            )

    def _finish_project_removal(self, project: dict) -> None:
        """Remove project UI/config and close its shared watcher."""

        # 2026-08-17: la rimozione ricostruisce l'intero albero subito dopo;
        # evitare il callback intermedio impedisce di riattivare il progetto.
        self.browser_manager.close_project(project["name"], notify=False)
        self._remove_project_repository_runtime(project["name"])
        self.panel.forget_project(project["name"])
        self.file_manager.forget_project(project["name"])
        self.revision_counts.pop(project["name"], None)
        self.config.data["projects"].remove(project)
        pinned = self.config.data.get("pinned_projects", [])
        if project["name"] in pinned:
            pinned.remove(project["name"])
        if project["name"] in self.config.data["expanded_projects"]:
            self.config.data["expanded_projects"].remove(project["name"])
        self.config.data["active_terminal"] = None
        self.config.save()
        self.active_project_name = None
        self._populate_projects()
        self._restore_active_terminal()
        self.empty_label.set_visible(not bool(self.config.data["projects"]))

    def _on_add_terminal(self, _button: Gtk.Widget) -> None:
        """Add a terminal immediately with the next available default name."""

        self._create_terminal(None)

    def _on_add_command(self, _button: Gtk.Widget) -> None:
        """Prompt for one persistent shell command and create its terminal."""

        dialog = Gtk.Dialog(title="Execute", transient_for=self, modal=True)
        dialog.add_button("Cancel", Gtk.ResponseType.CANCEL)
        dialog.add_button("Create", Gtk.ResponseType.OK)
        dialog.set_default_response(Gtk.ResponseType.OK)
        content = dialog.get_content_area()
        content.set_spacing(6)
        content.set_border_width(12)
        label = Gtk.Label(label="Command")
        label.set_xalign(0)
        entry = Gtk.Entry()
        entry.set_activates_default(True)
        error_label = Gtk.Label()
        error_label.set_xalign(0)
        error_label.set_line_wrap(True)
        error_label.get_style_context().add_class("error")
        content.pack_start(label, False, False, 0)
        content.pack_start(entry, False, False, 0)
        content.pack_start(error_label, False, False, 0)
        dialog.show_all()
        entry.grab_focus()

        command = ""
        name_prefix = ""
        while dialog.run() == Gtk.ResponseType.OK:
            command = entry.get_text().strip()
            if not command or "\n" in command or "\r" in command or "\0" in command:
                error_label.set_text("Enter a valid single-line command.")
                continue
            try:
                words = shlex.split(command, posix=True)
            except ValueError:
                error_label.set_text("The command quoting is invalid.")
                continue
            # 2026-08-18: gli assegnamenti iniziali configurano l'ambiente ma
            # non identificano l'eseguibile utile per nominare il terminale.
            executable = next(
                (
                    word
                    for word in words
                    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*=.*", word)
                ),
                "",
            )
            executable_name = os.path.basename(executable.rstrip("/"))
            name_prefix = slug(executable_name, 20) or "command"
            break
        dialog.destroy()
        if not command or not name_prefix:
            return
        self._create_terminal(command, name_prefix=name_prefix)

    def _on_add_browser(self, _button: Gtk.Widget) -> None:
        """Open one persistent browser page under the selected project."""

        project = self._selected_project()
        if project is not None:
            self.browser_manager.open_page(project["name"])

    def _on_add_private_browser(self, _button: Gtk.Widget) -> None:
        """Open one persistently listed browser with an ephemeral web profile."""

        project = self._selected_project()
        if project is not None:
            self.browser_manager.open_page(project["name"], private=True)

    def _on_resume_claude(self, _button: Gtk.Widget) -> None:
        """Open Claude's project session picker with terminal bell notifications."""

        self._create_terminal(_CLAUDE_RESUME_COMMAND, name_prefix="claude")

    def _on_resume_codex(self, _button: Gtk.Widget) -> None:
        """Open the Codex resume selector with native BEL notifications."""

        self._create_terminal(
            _CODEX_RESUME_COMMAND,
            name_prefix="codex",
        )

    def _create_terminal(
        self,
        initial_command: str | None,
        working_directory: str | None = None,
        *,
        name_prefix: str | None = None,
        icon_name: str | None = None,
    ) -> None:
        """Create one configured terminal with an optional first shell command."""

        project = self._selected_project()
        if not project:
            return
        if name_prefix:
            # 2026-08-18: launcher differenti conservano contatori leggibili e
            # indipendenti; il prefisso viene accorciato per mantenere sempre il
            # suffisso numerico dentro il limite tmux di venti caratteri.
            normalized_prefix = slug(name_prefix, 20) or "command"
            existing_slugs = {slug(existing, 20) for existing in project["terminals"]}
            number = 1
            while True:
                suffix = f"-{number}"
                bounded_prefix = normalized_prefix[: 20 - len(suffix)].rstrip("-")
                name = f"{bounded_prefix or 'command'}{suffix}"
                if (
                    name not in project["terminals"]
                    and slug(name, 20) not in existing_slugs
                ):
                    break
                number += 1
        elif not project["terminals"]:
            name = "main"
        else:
            number = 2
            while f"term-{number}" in project["terminals"]:
                number += 1
            name = f"term-{number}"
        project["terminals"].append(name)
        if initial_command:
            project.setdefault("terminal_commands", {})[name] = initial_command
        else:
            # 2026-10-16: persist identity before materializing a new shell so
            # history is stable across recreation and tab renaming.
            project.setdefault("terminal_history_ids", {})[name] = uuid.uuid4().hex
        if is_extra_command_icon(icon_name):
            # 2026-08-21: l'icona appartiene al terminale materializzato, non
            # al launcher modificabile che lo ha creato, e sopravvive quindi
            # alle successive revisioni delle impostazioni globali.
            project.setdefault("terminal_icons", {})[name] = icon_name
        self._append_project_item(project, "terminal", name)
        project["last_terminal"] = name
        self.config.data["active_terminal"] = terminal_key(project["name"], name)
        expanded_projects = self.config.data.setdefault("expanded_projects", [])
        if project["name"] not in expanded_projects:
            # 2026-10-01: creare un figlio invisibile sotto un progetto chiuso
            # sembra un mancato click e induce a creare terminali duplicati.
            expanded_projects.append(project["name"])
        self.config.save()
        if working_directory is None:
            self.terminals.add(
                project,
                name,
                initial_command=initial_command,
            )
        else:
            self.terminals.add(
                project,
                name,
                initial_command=initial_command,
                working_directory=working_directory,
            )
        self._populate_projects()
        self._select_tree_row(project["name"], name)

    def _open_terminal_in_project_directory(self, relative_path: str) -> None:
        """Create and select a terminal whose initial cwd is one safe directory."""

        absolute_path = self._project_file_path(relative_path)
        if absolute_path is None or not os.path.isdir(absolute_path):
            self._show_file_error(f"The directory does not exist: {relative_path}")
            return
        # 2026-08-16: una nuova sessione evita di inviare `cd` a un terminale
        # che potrebbe contenere un agente o un altro processo in foreground.
        self._create_terminal(None, absolute_path)

    def _set_revision_count(self, count: int) -> None:
        """Mirror the received active-project count on its tab and sidebar row."""

        self.changes_tab.set_text(f"Revisions ({count})" if count else "Revisions")
        project_name = getattr(self, "active_project_name", None)
        if not project_name:
            return
        self.revision_counts[project_name] = count
        project_iter = self._find_sidebar_iter(("project", project_name, ""))
        if project_iter is not None:
            self.project_store.set_value(
                project_iter,
                self.COL_TEXT,
                f"{project_name} ({count})" if count else project_name,
            )

    def _on_close_terminal(self, *_args: object) -> None:
        """Confirm and kill the explicitly selected terminal session."""

        selected = self._selected_terminal()
        if not selected:
            return
        project, terminal_name_value = selected
        dialog = Gtk.MessageDialog(
            transient_for=self,
            modal=True,
            message_type=Gtk.MessageType.WARNING,
            buttons=Gtk.ButtonsType.OK_CANCEL,
            text=f"Close terminal {terminal_name_value}?",
        )
        dialog.format_secondary_text("The tmux session and its processes will terminate.")
        response = dialog.run()
        dialog.destroy()
        if response != Gtk.ResponseType.OK:
            return

        def closed(success: bool) -> None:
            """Remove terminal config after tmux termination succeeds."""

            if not success:
                return
            self._remove_terminal_configuration(project, terminal_name_value)

        self.terminals.close(project["name"], terminal_name_value, closed)

    def _on_terminal_exited(
        self, project_name: str, terminal_name_value: str, _status: int
    ) -> None:
        """Drop config for a shell/session that has already ended by itself."""

        project = self.config.find_project(project_name)
        if project is not None:
            self._remove_terminal_configuration(project, terminal_name_value)

    def _remove_terminal_configuration(
        self, project: dict, terminal_name_value: str
    ) -> None:
        """Remove one terminal from config and select a deterministic fallback."""

        if terminal_name_value not in project["terminals"]:
            return
        model, tree_iter = self.project_tree.get_selection().get_selected()
        selection = None if tree_iter is None else (
            model.get_value(tree_iter, self.COL_PROJECT),
            model.get_value(tree_iter, self.COL_ITEM),
            model.get_value(tree_iter, self.COL_KIND),
        )
        dead_key = terminal_key(project["name"], terminal_name_value)
        active_key = self.config.data.get("active_terminal")
        was_visible = (active_key == dead_key
                       and self.editor_workspace.get_visible_child() is self.editor_workspace.terminal_page
                       and not self.preview.get_visible() and not self.project_search.get_visible())
        project["terminals"].remove(terminal_name_value)
        project.setdefault("terminal_commands", {}).pop(terminal_name_value, None)
        project.setdefault("terminal_icons", {}).pop(terminal_name_value, None)
        project.setdefault("terminal_history_ids", {}).pop(terminal_name_value, None)
        project["item_order"] = [
            item
            for item in project.setdefault("item_order", [])
            if not (
                item.get("kind") == "terminal"
                and item.get("value") == terminal_name_value
            )
        ]
        if project.get("last_terminal") == terminal_name_value:
            project["last_terminal"] = (
                project["terminals"][0] if project["terminals"] else None
            )
        if active_key == dead_key:
            fallback = project.get("last_terminal") or ""
            active_key = terminal_key(project["name"], fallback) if fallback else None
            self.config.data["active_terminal"] = active_key
        self.config.save()
        self._populate_projects()
        # 2026-08-16: una ricostruzione dell'albero non deve spostare l'utente
        # su un altro progetto quando termina un terminale non attivo.
        # 2026-11-05: ripristinare la selezione senza attivarla preserva anche
        # editor, browser e overlay che coprono il terminale ricordato in config.
        if not was_visible:
            if selection is not None and selection != (project["name"], terminal_name_value, "terminal"):
                restoring = self.restoring_tree
                self.restoring_tree = True
                try:
                    self._select_tree_row(*selection)
                finally:
                    self.restoring_tree = restoring
            return
        if isinstance(active_key, str) and "/" in active_key:
            active_project, active_terminal = active_key.split("/", 1)
            self._select_tree_row(active_project, active_terminal)
        else:
            self._select_tree_row(project["name"], "")

    def _on_orphans(self, _button: Gtk.Widget) -> None:
        """Query and present dedicated-server sessions missing from config."""

        configured_sessions = {
            session_name(project["name"], terminal_name_value)
            for project in self.config.data["projects"]
            for terminal_name_value in project["terminals"]
        }
        self.terminals.list_orphans(
            configured_sessions, self._show_orphans_dialog
        )

    def _show_orphans_dialog(self, orphans: list[OrphanSession]) -> None:
        """Allow explicit adoption or termination of one orphan at a time."""

        if not orphans:
            self._info("Orphan Sessions", "No orphan sessions.")
            return
        dialog = Gtk.Dialog(title="Orphan Sessions", transient_for=self, modal=True)
        dialog.add_button("Close", Gtk.ResponseType.CLOSE)
        dialog.add_button("Terminate", 2)
        dialog.add_button("Adopt", 1)
        combo = Gtk.ComboBoxText()
        for orphan in orphans:
            path = orphan.project_path or orphan.session_path
            combo.append_text(f"{orphan.session} — {path}")
        combo.set_active(0)
        dialog.get_content_area().pack_start(combo, False, False, 12)
        dialog.show_all()
        response = dialog.run()
        index = combo.get_active()
        dialog.destroy()
        if index < 0 or response not in (1, 2):
            return
        orphan = orphans[index]
        if response == 2:
            self.terminals.kill_session(orphan.session, self._on_orphan_killed)
        else:
            self._adopt_orphan(orphan)

    def _adopt_orphan(self, orphan: OrphanSession) -> None:
        """Recreate config from tmux metadata after explicit user selection."""

        project_path = orphan.project_path or orphan.session_path
        project_name = orphan.project_name or Path(project_path).name
        terminal_name_value = orphan.terminal_name
        if not terminal_name_value and "--" in orphan.session:
            terminal_name_value = orphan.session.split("--", 1)[1]
        if (
            not project_path
            or not Path(project_path).is_dir()
            or not project_name
            or not terminal_name_value
            or session_name(project_name, terminal_name_value) != orphan.session
        ):
            self._show_error(
                "The session does not contain enough metadata for safe adoption."
            )
            return
        project = self.config.find_project(project_name)
        if project is None:
            if any(
                existing["path"] == project_path
                for existing in self.config.data["projects"]
            ):
                self._show_error("The session path already belongs to another project.")
                return
            error = self._validate_project_name(project_name)
            if error:
                self._show_error(error)
                return
            project = new_project_config(project_name, project_path)
            self.config.data["projects"].append(project)
            if project_name not in self.config.data["expanded_projects"]:
                self.config.data["expanded_projects"].append(project_name)
        elif project["path"] != project_path:
            self._show_error("The tmux metadata specifies a different path from the existing project.")
            return
        terminal_error = self._validate_terminal_name(
            project, terminal_name_value, terminal_name_value
        )
        if terminal_error and terminal_name_value not in project["terminals"]:
            self._show_error(terminal_error)
            return
        if terminal_name_value not in project["terminals"]:
            project["terminals"].append(terminal_name_value)
            self._append_project_item(project, "terminal", terminal_name_value)
        project["last_terminal"] = terminal_name_value
        self.config.save()
        self._populate_projects()
        self._select_tree_row(project_name, terminal_name_value)

    def _on_orphan_killed(self, result: CommandResult) -> None:
        """Report an orphan termination failure without altering configuration."""

        if not result.ok:
            self._show_error(result.stderr.strip() or "Unable to terminate the session.")

    def _commit(self, message: str, statuses: list[FileStatus]) -> None:
        """Commit checked files repository-by-repository, stopping on first error."""

        if (getattr(self, "project_limit", None) is not None
                and self.active_project_name in self.project_limit.blocked):
            return

        if not message:
            self.panel.show_error("Enter a commit message.")
            return
        if not statuses:
            self.panel.show_error("Select at least one file to commit.")
            return
        untracked = [status.path for status in statuses if status.state == "untracked"]
        if untracked:
            self.panel.show_error(
                "Untracked files are not added automatically. "
                "Use Add and try again."
            )
            return
        groups = SlateWindow._group_statuses_by_repository(statuses)
        operations: list[tuple[RepositoryRef, list[FileStatus], list[str], SCM, RepoWatcher | None]] = []
        project_name = self.active_project_name
        # 2026-11-06: catturare adapter e watcher prima del primo commit;
        # un hook può lasciare tempo per cambiare progetto, ma i comandi
        # successivi devono restare nei repository originariamente selezionati.
        for repository, repository_statuses in groups:
            scm = self._repository_scm(repository)
            if scm is None:
                self.panel.show_error(
                    f"Repository unavailable: {repository.path}"
                )
                return
            operations.append(
                (
                    repository,
                    repository_statuses,
                    scm.commit_argv(
                        message,
                        sorted(
                            {
                                path
                                for status in repository_statuses
                                for path in status.operation_paths()
                            }
                        ),
                    ),
                    scm,
                    self._repository_watcher(repository),
                )
            )
        self._close_preview()
        self.panel.set_commit_busy(True)

        def run_commit(index: int) -> None:
            """Run the next repository commit after the previous one succeeds."""

            if index >= len(operations):
                self.panel.set_commit_busy(False)
                if project_name == self.active_project_name:
                    self.panel.clear_error()
                return
            repository, repository_statuses, argv, scm, watcher = operations[index]
            if watcher is not None:
                watcher.mute_metadata_events()

            def committed(result: CommandResult) -> None:
                """Advance only after success and retain all unprocessed targets."""

                if watcher is not None:
                    watcher.request_full(refresh_base=True)
                if not result.ok:
                    self.panel.set_commit_busy(False)
                    detail = result.stderr.strip() or "Commit failed."
                    target = (repository.path if project_name == self.active_project_name
                              else f"{project_name} / {repository.path}")
                    self.panel.show_error(f"{target}: {detail}")
                    return
                # 2026-08-19: the successful commit invalidates the displayed
                # comparison and queues a fresh unattended Verify behind any
                # remote check already in progress.
                self.panel.set_project_remote_status(
                    project_name, repository, RepositorySyncStatus()
                )
                verification_key = (project_name, repository)
                if (
                    project_name is not None
                    and verification_key not in self.unattended_verification_queue
                ):
                    self.unattended_verification_queue.append(verification_key)
                    self._start_next_unattended_verification()
                # 2026-08-17: cross-repository commits cannot be atomic; clearing
                # only successful targets makes partial completion explicit.
                if project_name == self.active_project_name:
                    self.panel.uncheck_statuses(repository_statuses)
                run_commit(index + 1)

            run_async(argv, committed, cwd=scm.root, env=scm.environment)

        run_commit(0)

    def _preview_file(
        self, status: FileStatus | None, force: bool = False
    ) -> None:
        """Show one asynchronous file preview unless it is already current."""

        if status is not None:
            relative = self._workspace_repository_path(status.repository, status.path)
            if status.state in {"missing", "removed"}:
                self._open_experimental_history(status)
                return
            if self._open_experimental_file(relative, status) is not None:
                return
        self._preview_legacy_status(status, force)

    def _preview_legacy_status(self, status: FileStatus | None, force: bool = False) -> None:
        """Keep the old read-only preview available for non-text fallback only."""

        repository = (
            RepositoryRef(status.repository, status.scm_type) if status else None
        )
        scm = self._repository_scm(repository) if repository else None
        if status is None or scm is None:
            self._close_preview()
            return
        if status.state == "missing":
            # Un path fisicamente assente non ha contenuto corrente da mostrare;
            # chiudere l'overlay lascia inoltre accessibile il menu Revisioni.
            self._close_preview()
            return
        # 2026-08-21: un secondo clic sulla stessa riga, inclusa la sua checkbox,
        # non deve cancellare e rilanciare la preview asincrona già visibile.
        if (
            not force
            and self.preview.get_visible()
            and self.preview.current_path == status.path
            and getattr(self, "preview_status", None) == status
        ):
            self._protect_preview_background()
            return
        self.preview_status = status
        self.preview.show_status(scm.root, scm, status)
        self._update_preview_geometry()
        # Conditional children use no-show-all so unrelated window refreshes
        # cannot reopen a preview that the user explicitly dismissed.
        self.preview.set_no_show_all(False)
        self.preview.show_all()
        self.preview.set_no_show_all(True)
        self._protect_preview_background()

    def _preview_project_file(self, relative_path: str | None) -> None:
        """Preview a normal file selected from the active project's file tree."""

        project = self.config.find_project(self.active_project_name or "")
        if relative_path is None or project is None:
            self._close_preview()
            return
        inside = False
        try:
            (Path(project["path"]) / relative_path).resolve().relative_to(Path(project["path"]).resolve())
            inside = True
        except (OSError, RuntimeError, ValueError):
            pass
        if inside and self._open_experimental_file(relative_path) is not None:
            return
        self._preview_legacy_project_file(relative_path)

    def _preview_legacy_project_file(self, relative_path: str | None) -> None:
        """Retain the original file preview as a fallback, without making it the editor."""

        project = self.config.find_project(self.active_project_name or "")
        if relative_path is None or project is None:
            self._close_preview()
            return
        if (
            (project["name"], relative_path) in self.editor_workspace.editors
            or (
                self.editor_workspace.editors
                and self.editor_workspace.find_open_reference(
                    project["name"], project["path"], relative_path
                ) is not None
            )
        ):
            # 2026-09-03: una scheda editor già aperta è la rappresentazione
            # principale del file; il click in File deve riportarvi l'utente
            # invece di sovrapporre una seconda rappresentazione in preview.
            self._edit_project_file_internal(relative_path)
            return
        # 2026-09-23: la preview è condivisa con Revisioni; azzerarne l'origine
        # impedisce a E/V/M/Delete di colpire lo status SCM mostrato in precedenza.
        self.preview_status = None
        self.preview.show_file(project["path"], relative_path)
        self._update_preview_geometry()
        self.preview.set_no_show_all(False)
        self.preview.show_all()
        self.preview.set_no_show_all(True)
        self._protect_preview_background()

    def _protect_preview_background(self) -> None:
        """Block covered widgets without moving focus away from the sidebar."""

        # 2026-10-13: gli editor e la sidebar sotto l'overlay non possono
        # ricevere tasti; disabilitarli fa rilasciare anche un focus GTK rimasto
        # sul documento coperto dopo un click in Revisioni.
        self.project_tree.set_sensitive(False)
        self.editor_workspace.set_sensitive(False)
        # 2026-10-13: la selezione nella colonna destra conserva il focus;
        # soltanto un click nella preview la rende destinataria dei tasti.

    def _handle_file_preview_action(self, action: str) -> None:
        """Apply a focused shared-preview shortcut to its exact current file."""

        path = self.preview.current_path
        if path is None:
            return
        status = getattr(self, "preview_status", None)
        if (status is not None and action != "refresh"
                and getattr(self, "project_limit", None) is not None
                and self.active_project_name in self.project_limit.blocked):
            return
        if status is not None:
            if action == "view":
                self._view_status(status)
            elif action == "edit-internal":
                line = self.preview.edit_line_at_cursor()
                # 2026-10-13: E apre il file anche sulle intestazioni e sulla
                # riga finale del diff; la mappa serve solo a scegliere la riga.
                if line is None:
                    self._edit_status_internal(status)
                else:
                    self._edit_status_internal(status, line)
            elif action == "edit-with-diff":
                self._open_diff_editor_from_status(status)
            elif action == "add" and status.state == "untracked":
                self._add_statuses([status])
            elif action == "toggle-selection" and status.state not in {
                "untracked", "missing"
            }:
                # 2026-10-12: il focus sull'anteprima non cambia la selezione
                # dell'albero; Space agisce sulla riga mostrata esplicitamente.
                key = self.panel._status_key(status)
                self.panel._set_operation_checkboxes(
                    [status], key not in self.panel.checked_paths
                )
            elif action == "delete":
                self._delete_status(status)
            elif action == "refresh":
                self._scan_active_project()
            elif action == "meld" and status.state not in {
                "untracked",
                "added",
                "missing",
                "removed",
            }:
                self._open_diff(
                    RepositoryRef(status.repository, status.scm_type),
                    status.operation_paths(),
                )
            return
        if action == "view":
            self._view_project_file(path)
        elif action == "edit-internal":
            self._edit_project_file_internal(path)
        elif action == "rename":
            self._rename_project_file(path)
        elif action == "delete":
            self._delete_project_file(path)
        elif action == "refresh":
            self.file_manager.refresh()
        elif action == "meld":
            self._open_search_result_meld(path)

    def _refresh_visible_preview(
        self,
        statuses: list[FileStatus],
        repository: RepositoryRef = RepositoryRef(".", "hg"),
    ) -> None:
        """Refresh a preview only from its owning repository snapshot."""

        if not self.preview.get_visible() or not self.preview.current_path:
            return
        if self.right_notebook.get_current_page() == 1:
            return
        current_status = getattr(self, "preview_status", None)
        if (
            current_status is None
            or current_status.repository != repository.path
            or current_status.scm_type != repository.scm_type
        ):
            return
        current = next(
            (
                status
                for status in statuses
                if status.repository == current_status.repository
                and status.scm_type == current_status.scm_type
                and status.path == current_status.path
            ),
            None,
        )
        if current is None:
            self._close_preview()
        else:
            # Il watcher richiede un reload anche quando l'identità della riga
            # non cambia, perché il contenuto sul filesystem può essere mutato.
            self._preview_file(current, force=True)

    def _close_preview(self) -> None:
        """Cancel pending preview work and hide the overlay immediately."""

        if not hasattr(self, "preview"):
            return
        # 2026-10-13: anche Escape e un cambio vista invalidano il click
        # differito, così il timer non può riaprire l'overlay appena chiuso.
        self.panel._cancel_pending_preview()
        self.preview.cancel()
        self.preview.current_path = None
        self.preview_status = None
        self.preview.hide()
        # Il centro torna interattivo soltanto dopo che l'overlay è chiuso.
        self.project_tree.set_sensitive(True)
        self.editor_workspace.set_sensitive(True)

    def _update_preview_geometry(self, *_args: object) -> None:
        """Size the overlay through the second pane while leaving SCM visible."""

        if not hasattr(self, "preview"):
            return
        # inner_paned.position is relative to outer pane's second child; adding
        # the outer divider position yields the right edge of column two.
        width = self.outer_paned.get_position() + self.inner_paned.get_position()
        self.preview.set_size_request(max(320, width), -1)

    def _on_window_button_press(
        self, _window: Gtk.Widget, event: Gdk.EventButton
    ) -> bool:
        """Dismiss an open preview when a click lands outside it or its file tree."""

        if not hasattr(self, "preview") or not self.preview.get_visible():
            return False
        target = Gtk.get_event_widget(event)
        if target is None:
            self._close_preview()
            return False
        if self._is_widget_below(target, self.preview):
            return False
        # File-tree clicks decide whether to replace or close the preview in
        # SCMPanel, avoiding a race with this window-level dismissal handler.
        if self._is_widget_below(target, self.panel.tree) or self._is_widget_below(
            target, self.file_manager.tree
        ):
            return False
        self._close_preview()
        return False

    @staticmethod
    def _is_widget_below(widget: Gtk.Widget, ancestor: Gtk.Widget) -> bool:
        """Return whether a GTK event target belongs to a given widget subtree."""

        current: Gtk.Widget | None = widget
        while current is not None:
            if current is ancestor:
                return True
            current = current.get_parent()
        return False

    def _add_statuses(self, statuses: list[FileStatus]) -> None:
        """Add selected new files through their owning repositories."""

        operations: list[tuple[RepositoryRef, list[str], list[str]]] = []
        for repository, items in SlateWindow._group_statuses_by_repository(statuses):
            paths = sorted({status.path for status in items if status.state == "untracked"})
            scm = self._repository_scm(repository)
            if scm is not None and paths:
                operations.append((repository, scm.add_argv(paths), paths))
        # 2026-08-17: la selezione contestuale o il pulsante sono già una scelta
        # esplicita e l'aggiunta al tracking non elimina contenuti.
        self._run_scm_mutations(operations, "Add")

    def _forget_statuses(self, statuses: list[FileStatus]) -> None:
        """Return explicitly selected added files to their SCM's untracked state."""

        operations: list[tuple[RepositoryRef, list[str], list[str]]] = []
        for repository, items in SlateWindow._group_statuses_by_repository(statuses):
            paths = sorted({status.path for status in items if status.state == "added"})
            scm = self._repository_scm(repository)
            if scm is not None and paths:
                operations.append((repository, scm.forget_argv(paths), paths))
        # 2026-08-17: entrambi gli adapter conservano il contenuto sul disco,
        # quindi non serve una conferma distruttiva superflua.
        self._run_scm_mutations(operations, "Untrack")

    def _revert_statuses(self, statuses: list[FileStatus]) -> None:
        """Confirm irreversible discard before reverting selected tracked files."""

        groups = SlateWindow._group_statuses_by_repository(statuses)
        display_paths = [
            self._workspace_repository_path(repository.path, path)
            for repository, items in groups
            for status in items
            if status.state != "untracked"
            for path in status.operation_paths()
        ]
        if not display_paths:
            return
        if not self._confirm_scm_paths(
            "Revert the selected files?",
            "Local changes will be discarded without creating backup files.",
            "Revert",
            display_paths,
            Gtk.MessageType.WARNING,
        ):
            return
        operations: list[tuple[RepositoryRef, list[str], list[str]]] = []
        for repository, items in groups:
            scm = self._repository_scm(repository)
            paths = sorted(
                {
                    path
                    for status in items
                    if status.state not in {"untracked", "added"}
                    for path in status.operation_paths()
                }
            )
            if scm is not None and paths:
                operations.append((repository, scm.revert_argv(paths), paths))
            added_paths = sorted(
                status.path for status in items if status.state == "added"
            )
            if isinstance(scm, GitSCM) and added_paths:
                # 2026-08-17: HEAD has no version to restore for newly added
                # Git paths; removing only their index entries matches hg revert
                # while preserving the user's working files.
                operations.append(
                    (repository, scm.forget_argv(added_paths), added_paths)
                )
            elif scm is not None and added_paths:
                operations.append(
                    (repository, scm.revert_argv(added_paths), added_paths)
                )
        # 2026-08-17: un ripristino può ricreare file mancanti, quindi si
        # riconcilia il repository completo invece dei soli vecchi path.
        self._run_scm_mutations(
            operations, "Revert", full_refresh=True
        )

    def _project_file_path(
        self, relative_path: str, follow_symlink: bool = True
    ) -> str | None:
        """Resolve a project-relative path while rejecting traversal and unsafe links."""

        project = self.config.find_project(self.active_project_name or "")
        if project is None:
            return None
        if (
            not relative_path
            or os.path.isabs(relative_path)
            or ".." in relative_path.split("/")
        ):
            self._show_file_error(f"Invalid path: {relative_path}")
            return None
        root = os.path.realpath(os.path.abspath(project["path"]))
        candidate = os.path.abspath(os.path.join(root, relative_path))
        try:
            inside_root = os.path.commonpath((root, candidate)) == root
        except ValueError:
            inside_root = False
        if not inside_root:
            self._show_file_error(f"Invalid path: {relative_path}")
            return None
        parent_resolved = os.path.realpath(os.path.dirname(candidate))
        try:
            parent_inside = os.path.commonpath((root, parent_resolved)) == root
        except ValueError:
            parent_inside = False
        if not parent_inside:
            self._show_file_error(
                f"The path traverses an external link: {relative_path}"
            )
            return None
        if follow_symlink and os.path.lexists(candidate):
            resolved = os.path.realpath(candidate)
            try:
                resolved_inside = os.path.commonpath((root, resolved)) == root
            except ValueError:
                resolved_inside = False
            if not resolved_inside:
                self._show_file_error(
                    f"The symbolic link points outside the project: {relative_path}"
                )
                return None
        return candidate

    def _view_status(self, status: FileStatus) -> None:
        """Open a working-copy file through the desktop's default application."""

        self._view_project_file(
            self._workspace_repository_path(status.repository, status.path)
        )

    def _view_project_file(self, relative_path: str) -> None:
        """Open one safe project file through the desktop's default application."""

        path = self._project_file_path(relative_path)
        project = self.config.find_project(self.active_project_name or "")
        if path is None or project is None:
            return
        try:
            # 2026-08-16: xdg-open delegates images, documents and binaries to
            # the user's desktop association without embedding format logic.
            spawn_detached(("xdg-open", path), cwd=project["path"])
        except (GLib.Error, OSError) as error:
            self._show_file_error(
                f"Unable to view {relative_path}: {error}"
            )


    def _open_diff_editor_from_status(self, status: FileStatus) -> None:
        """Promote the selected document and explicitly show its editable diff."""

        document = self._open_experimental_file(self._workspace_repository_path(status.repository, status.path), status, focus=True)
        if document is not None and document.experimental.mode not in {"unified", "side", "compact"}:
            document.experimental.set_mode("compact")

    def _edit_status_internal(
        self, status: FileStatus, line: int | None = None
    ) -> EditorDocument | None:
        """Open a working-copy status file as a project editor row."""

        relative_path = self._workspace_repository_path(
            status.repository, status.path
        )
        if line is None:
            return self._edit_project_file_internal(relative_path)
        return self._edit_project_file_internal(relative_path, line)


    def _edit_project_file_internal(self, relative_path: str, line: int | None = None) -> EditorDocument | None:
        """Promote a selected file into a persistent editable document."""

        editor = self._open_experimental_file(relative_path, focus=True)
        if editor is not None and line is not None:
            editor.goto_line_number(line, focus=False)
        return editor

    def _edit_search_result_internal(self, relative_path: str, line: int | None = None) -> EditorDocument | None:
        """Open a search result in the shared editor and promote it for editing."""

        return self._edit_project_file_internal(relative_path, line)

    def _delete_status(self, status: FileStatus) -> None:
        """Delete one Revision path and record tracked removal in its SCM."""

        project_name = self.active_project_name or ""
        relative_path = self._workspace_repository_path(
            status.repository, status.path
        )
        absolute_path = self._project_file_path(
            relative_path, follow_symlink=False
        )
        if absolute_path is None:
            return
        repository = RepositoryRef(status.repository, status.scm_type)
        scm = self._repository_scm(repository)
        if status.state != "untracked" and scm is None:
            self.panel.show_error(
                f"Repository unavailable: {repository.path}"
            )
            return
        exists = os.path.lexists(absolute_path)
        scm_detail = (
            f" and the removal will be recorded in {scm.display_name}"
            if scm is not None and status.state != "untracked"
            else ""
        )
        detail = (
            f"The file will be permanently deleted from disk{scm_detail}."
            if exists
            else f"The file is already missing from disk{scm_detail}."
        )
        if not self._confirm_scm_paths(
            "Delete the selected file?",
            detail,
            "Delete",
            [relative_path],
            Gtk.MessageType.WARNING,
        ):
            return
        # 2026-08-17: il pannello Revisioni conosce repository e stato; dopo la
        # cancellazione deve registrare il path nello SCM, non lasciarlo missing.
        callback = partial(
            self._on_status_entry_deleted, project_name, status, relative_path
        )
        if exists:
            self.project_file_operations.delete_entry(absolute_path, callback)
        else:
            callback(None)

    def _delete_missing_statuses(self, statuses: list[FileStatus]) -> None:
        """Confirm and record several already absent paths in their repositories."""

        missing = [status for status in statuses if status.state == "missing"]
        if len(missing) != len(statuses) or not missing:
            return
        # 2026-09-15: i file sono già assenti, quindi una selezione multipla può
        # diventare direttamente un'operazione SCM senza cancellazioni seriali.
        groups = SlateWindow._group_statuses_by_repository(missing)
        display_paths = [
            self._workspace_repository_path(repository.path, status.path)
            for repository, items in groups
            for status in items
        ]
        operations: list[tuple[RepositoryRef, list[str], list[str]]] = []
        for repository, items in groups:
            scm = self._repository_scm(repository)
            paths = sorted({status.path for status in items})
            if scm is None:
                self.panel.show_error(
                    f"Repository unavailable: {repository.path}"
                )
                return
            operations.append(
                (repository, scm.record_removal_argv(paths), paths)
            )
        if not self._confirm_scm_paths(
            "Delete the selected files?",
            "The files are already missing from disk and their removal will be recorded.",
            "Delete",
            display_paths,
            Gtk.MessageType.WARNING,
        ):
            return
        self._run_scm_mutations(operations, "Record removal")

    def _on_status_entry_deleted(
        self,
        project_name: str,
        status: FileStatus,
        relative_path: str,
        error: str | None,
    ) -> None:
        """Record a successful Revision deletion or refresh an untracked path."""

        if error is not None:
            self._show_file_error(
                f"{project_name}: Failed to delete {relative_path}: {error}"
            )
            return
        self._refresh_project_file_views(project_name, (relative_path,))
        self._close_project_path_preview(project_name, relative_path)
        if status.state == "untracked":
            return
        repository = RepositoryRef(status.repository, status.scm_type)
        scm = self.scm_by_repository.get((project_name, repository))
        if scm is None:
            self.panel.show_error(
                f"{project_name}: Repository unavailable: {repository.path}"
            )
            return
        paths = sorted(set(status.operation_paths()))
        self._run_scm_mutations(
            [(repository, scm.record_removal_argv(paths), paths)],
            "Record removal",
            project_name=project_name,
        )

    def _new_project_file(self, parent_relative: str) -> None:
        """Prompt for and asynchronously create an empty project file."""

        self._prompt_project_entry(parent_relative, directory=False)

    def _new_project_directory(self, parent_relative: str) -> None:
        """Prompt for and asynchronously create a project directory."""

        self._prompt_project_entry(parent_relative, directory=True)

    def _rename_project_file(self, relative_path: str) -> None:
        """Prompt for a sibling name and asynchronously rename one project entry."""

        source_path = self._project_file_path(relative_path, follow_symlink=False)
        if source_path is None or not os.path.lexists(source_path):
            self._show_file_error(f"The path does not exist: {relative_path}")
            return
        old_name = os.path.basename(relative_path)
        parent_relative = os.path.dirname(relative_path)
        project_name = self.active_project_name or ""
        dialog = Gtk.Dialog(title="Rename", transient_for=self, modal=True)
        dialog.add_button("Cancel", Gtk.ResponseType.CANCEL)
        dialog.add_button("Rename", Gtk.ResponseType.OK)
        dialog.set_default_response(Gtk.ResponseType.OK)
        content = dialog.get_content_area()
        content.set_spacing(6)
        content.set_border_width(12)
        label = Gtk.Label(label="New name")
        label.set_xalign(0)
        entry = Gtk.Entry(text=old_name)
        entry.set_activates_default(True)
        entry.select_region(0, -1)
        error_label = Gtk.Label()
        error_label.set_xalign(0)
        error_label.set_line_wrap(True)
        error_label.get_style_context().add_class("error")
        content.pack_start(label, False, False, 0)
        content.pack_start(entry, False, False, 0)
        content.pack_start(error_label, False, False, 0)
        dialog.show_all()
        entry.grab_focus()

        new_relative = None
        destination_path = None
        while dialog.run() == Gtk.ResponseType.OK:
            # 2026-11-05: ogni tentativo riparte senza la destinazione rifiutata;
            # ripristinare il nome originale deve restare un'operazione nulla.
            new_relative = None
            destination_path = None
            new_name = entry.get_text().strip()
            if (
                not new_name
                or new_name in {".", ".."}
                or "/" in new_name
                or "\0" in new_name
            ):
                error_label.set_text("Enter a simple, valid name.")
                continue
            if new_name == old_name:
                break
            new_relative = (
                f"{parent_relative}/{new_name}" if parent_relative else new_name
            )
            destination_path = self._project_file_path(
                new_relative, follow_symlink=False
            )
            if destination_path is None:
                new_relative = None
                break
            if os.path.lexists(destination_path):
                error_label.set_text("A file or folder with this name already exists.")
                continue
            break
        else:
            # Annulla e la chiusura della finestra non autorizzano una rinomina.
            new_relative = None
        dialog.destroy()
        if new_relative is None or destination_path is None:
            return
        if not self.editor_workspace.can_relocate_path(project_name, relative_path, new_relative):
            self._show_file_error("Close the editor tabs at the destination before renaming.")
            return
        if not self.editor_workspace.set_rename_pending(project_name, relative_path, True):
            self._show_file_error("A save or rename is in progress for this path. Wait for it to finish and retry.")
            return
        # 2026-08-16: il rename resta nella directory corrente, così la nuova
        # scorciatoia non diventa implicitamente anche un'operazione di spostamento.
        self.project_file_operations.rename_entry(
            source_path,
            destination_path,
            partial(
                self._on_project_entry_renamed,
                project_name,
                relative_path,
                new_relative,
            ),
        )

    def _on_project_entry_renamed(
        self,
        project_name: str,
        old_relative: str,
        new_relative: str,
        error: str | None,
    ) -> None:
        """Reconcile editors and filesystem views after an asynchronous rename."""

        # 2026-10-30: il move è terminato; il main loop aggiorna l'identità
        # subito dopo, prima che possano partire altri salvataggi da tastiera.
        self.editor_workspace.set_rename_pending(project_name, old_relative, False)
        if error is not None:
            self._show_file_error(
                f"{project_name}: Failed to rename {old_relative}: {error}"
            )
            return
        # 2026-11-05: ripetere il controllo dopo il move asincrono: una scheda
        # aperta nel frattempo non deve mai essere sovrascritta nel registro.
        relocated = self.editor_workspace.relocate_path(project_name, old_relative, new_relative)
        project = self.config.find_project(project_name)
        if project is not None and relocated:
            old_prefix = f"{old_relative}/"
            preferences = project.setdefault("file_manager", {})
            expanded = preferences.get("expanded_paths", [])
            if isinstance(expanded, list):
                preferences["expanded_paths"] = [
                    f"{new_relative}{path[len(old_relative):]}"
                    if isinstance(path, str)
                    and (path == old_relative or path.startswith(old_prefix))
                    else path
                    for path in expanded
                ]
            # 2026-08-16: rinominare una directory non deve spostare in fondo
            # espansioni o schede, anche se nel frattempo si cambia progetto.
            for item in project.setdefault("item_order", []):
                value = item.get("value", "")
                if item.get("kind") == "editor" and (
                    value == old_relative or value.startswith(old_prefix)
                ):
                    item["value"] = f"{new_relative}{value[len(old_relative):]}"
            self.config.save()
        if not relocated:
            self._show_file_error(
                f"{project_name}: Renamed on disk, but editor tabs conflict at {new_relative}. "
                "All buffers were kept; close the conflicting tabs and reopen the file."
            )
        self._close_project_path_preview(project_name, old_relative)
        if self.file_manager.project_name == project_name:
            self.file_manager.relocate_path(old_relative, new_relative)
            self.file_manager.refresh()
        self._queue_project_status_paths(
            project_name, (old_relative, new_relative)
        )

    def _prompt_project_entry(self, parent_relative: str, directory: bool) -> None:
        """Validate a modal entry name before starting one create operation."""

        project_name = self.active_project_name
        title = "New Folder" if directory else "New File"
        dialog = Gtk.Dialog(title=title, transient_for=self, modal=True)
        dialog.add_button("Cancel", Gtk.ResponseType.CANCEL)
        dialog.add_button("Create", Gtk.ResponseType.OK)
        dialog.set_default_response(Gtk.ResponseType.OK)
        content = dialog.get_content_area()
        content.set_spacing(6)
        content.set_border_width(12)
        label = Gtk.Label(label="Name")
        label.set_xalign(0)
        entry = Gtk.Entry()
        entry.set_activates_default(True)
        error_label = Gtk.Label()
        error_label.set_xalign(0)
        error_label.set_line_wrap(True)
        error_label.get_style_context().add_class("error")
        content.pack_start(label, False, False, 0)
        content.pack_start(entry, False, False, 0)
        content.pack_start(error_label, False, False, 0)
        dialog.show_all()
        entry.grab_focus()

        relative_path = None
        absolute_path = None
        while dialog.run() == Gtk.ResponseType.OK:
            # 2026-11-06: BELL e altri callback continuano durante dialog.run;
            # non risolvere il nome nel progetto attivato nel frattempo.
            if self.active_project_name != project_name:
                relative_path = None
                break
            name = entry.get_text().strip()
            if not name or name in {".", ".."} or "/" in name or "\0" in name:
                error_label.set_text("Enter a simple, valid name.")
                continue
            relative_path = f"{parent_relative}/{name}" if parent_relative else name
            absolute_path = self._project_file_path(
                relative_path, follow_symlink=False
            )
            if absolute_path is None:
                relative_path = None
                break
            if os.path.lexists(absolute_path):
                error_label.set_text("A file or folder with this name already exists.")
                continue
            break
        else:
            relative_path = None
        dialog.destroy()
        if relative_path is None or absolute_path is None:
            return
        callback = partial(self._on_project_entry_created, project_name or "", relative_path)
        if directory:
            self.project_file_operations.create_directory(absolute_path, callback)
        else:
            self.project_file_operations.create_file(absolute_path, callback)

    def _on_project_entry_created(
        self, project_name: str, relative_path: str, error: str | None
    ) -> None:
        """Report creation errors or refresh views without changing their cursor."""

        if error is not None:
            self._show_file_error(f"{project_name}: Failed to create {relative_path}: {error}")
            return
        self._refresh_project_file_views(project_name, (relative_path,))

    def _delete_project_file(self, relative_path: str) -> None:
        """Request safe deletion of a file-manager file, link or directory."""

        self._delete_project_path(relative_path)

    def _delete_project_path(self, relative_path: str) -> None:
        """Validate and dispatch confirmed deletion for one project entry."""

        project_name = self.active_project_name or ""
        path = self._project_file_path(relative_path, follow_symlink=False)
        if path is None:
            return
        if os.path.isdir(path) and not os.path.islink(path):
            self.project_file_operations.inspect_directory(
                path,
                partial(self._on_project_directory_inspected, project_name, relative_path, path),
            )
            return
        if not self._confirm_scm_paths(
            "Delete the selected file?",
            "The file will be permanently deleted from disk.",
            "Delete",
            [relative_path],
            Gtk.MessageType.WARNING,
        ):
            return
        self.project_file_operations.delete_entry(
            path,
            partial(self._on_project_entry_deleted, project_name, relative_path),
        )

    def _on_project_directory_inspected(
        self,
        project_name: str,
        relative_path: str,
        absolute_path: str,
        inspection: DirectoryInspection | None,
        error: str | None,
    ) -> None:
        """Reject nested directories or ask the appropriate deletion confirmation."""

        # 2026-11-04: una conferma tardiva non deve riferirsi a un progetto
        # diverso da quello ora mostrato; l'utente può ripetere l'azione lì.
        if project_name != self.active_project_name:
            return

        if error is not None or inspection is None:
            self._show_file_error(
                f"Failed to inspect {relative_path}: {error or 'unknown error'}"
            )
            return
        if inspection.contains_directory:
            self._show_file_error(
                "The folder contains other folders and cannot be deleted."
            )
            return
        if inspection.empty:
            title = "Delete the folder?"
            detail = "The empty folder will be permanently deleted."
        else:
            title = "Destroy the non-empty folder?"
            detail = (
                "All contained files and links will be permanently deleted. "
                "The folder contains no subfolders."
            )
        if not self._confirm_scm_paths(
            title,
            detail,
            "Delete",
            [relative_path],
            Gtk.MessageType.WARNING,
        ):
            return
        # 2026-08-16: l'helper ripete l'ispezione dopo la conferma e non scende
        # mai in sottodirectory, anche se il contenuto cambia durante il dialogo.
        self.project_file_operations.delete_flat_directory(
            absolute_path,
            partial(self._on_project_entry_deleted, project_name, relative_path),
        )

    def _on_project_entry_deleted(
        self, project_name: str, relative_path: str, error: str | None
    ) -> None:
        """Report deletion failure or reconcile both file and SCM views."""

        if error is not None:
            self._show_file_error(f"{project_name}: Failed to delete {relative_path}: {error}")
            return
        self._close_project_path_preview(project_name, relative_path)
        self._refresh_project_file_views(project_name, (relative_path,))

    def _close_project_path_preview(self, project_name: str, relative_path: str) -> None:
        """Close a legacy preview only when it belongs to the mutated project and path."""

        # 2026-11-04: una modifica terminata in background non deve chiudere
        # l'anteprima di un altro progetto o di un file non coinvolto.
        if project_name != self.active_project_name:
            return
        status = getattr(self, "preview_status", None)
        path = (self._workspace_repository_path(status.repository, status.path)
                if status is not None else getattr(getattr(self, "preview", None), "current_path", None))
        if path is not None and (path == relative_path or path.startswith(relative_path + "/")):
            self._close_preview()

    def _refresh_project_file_views(self, project_name: str, paths: Sequence[str]) -> None:
        """Refresh file-manager and SCM state after a filesystem mutation."""

        if self.file_manager.project_name == project_name:
            self.file_manager.refresh()
        self._queue_project_status_paths(project_name, paths)

    def _show_file_error(self, message: str) -> None:
        """Show path-operation errors in whichever third-column page is visible."""

        if self.right_notebook.get_current_page() == 1:
            self.file_manager.show_error(message)
        else:
            self.panel.show_error(message)

    def _confirm_scm_paths(
        self,
        title: str,
        detail: str,
        action_label: str,
        paths: Sequence[str],
        message_type: Gtk.MessageType,
    ) -> bool:
        """Require an explicit user decision before any working-copy mutation."""

        dialog = Gtk.MessageDialog(
            transient_for=self,
            modal=True,
            message_type=message_type,
            buttons=Gtk.ButtonsType.NONE,
            text=title,
        )
        dialog.format_secondary_text(f"{detail}\n\n" + "\n".join(paths))
        cancel = dialog.add_button("Cancel", Gtk.ResponseType.CANCEL)
        dialog.add_button(action_label, Gtk.ResponseType.OK)
        dialog.set_default_response(Gtk.ResponseType.CANCEL)
        dialog.set_focus(cancel)
        response = dialog.run()
        dialog.destroy()
        return response == Gtk.ResponseType.OK

    def _run_scm_mutations(
        self,
        operations: Sequence[tuple[RepositoryRef, list[str], Sequence[str]]],
        action_name: str,
        *,
        full_refresh: bool = False,
        project_name: str | None = None,
    ) -> None:
        """Run mutations against captured adapters, independent of later project selection."""

        project_name = project_name if project_name is not None else self.active_project_name or ""
        if (getattr(self, "project_limit", None) is not None
                and project_name in self.project_limit.blocked):
            return
        if not operations:
            return
        # 2026-11-04: risolvere tutti i destinatari prima del primo comando;
        # i callback non devono usare il progetto selezionato nel frattempo.
        captured = []
        for repository, argv, paths in operations:
            if project_name == self.active_project_name:
                scm = self._repository_scm(repository)
                watcher = self._repository_watcher(repository)
            else:
                scm = self.scm_by_repository.get((project_name, repository))
                watcher = self.watchers.get((project_name, repository))
            if scm is None:
                self.panel.show_error(f"{project_name}: Repository unavailable: {repository.path}")
                return
            captured.append((repository, list(argv), tuple(paths), scm, watcher))
        for repository, _argv, paths, _scm, _watcher in captured:
            for path in paths:
                self._close_project_path_preview(
                    project_name, self._workspace_repository_path(repository.path, path)
                )

        def run_operation(index: int) -> None:
            """Execute the next captured mutation after its predecessor succeeds."""

            if index >= len(captured):
                if project_name == self.active_project_name:
                    SlateWindow._refresh_repository_errors(self, project_name)
                return
            repository, argv, paths, scm, watcher = captured[index]
            if watcher is not None:
                watcher.mute_metadata_events()

            def completed(result: CommandResult) -> None:
                """Refresh the original watcher and continue using captured recipients."""

                if watcher is not None:
                    if full_refresh:
                        watcher.request_full()
                    else:
                        watcher.request_paths(paths)
                if not result.ok:
                    detail = result.stderr.strip() or f"{action_name} failed."
                    self.panel.show_error(f"{project_name} / {repository.path}: {detail}")
                    return
                run_operation(index + 1)

            run_async(argv, completed, cwd=scm.root, env=scm.environment)

        run_operation(0)

    def _open_diff(
        self, repository: RepositoryRef, paths: Sequence[str]
    ) -> None:
        """Launch Meld using the repository selected in the Revision tree."""

        scm = self._repository_scm(repository)
        if not scm:
            return
        try:
            spawn_detached(scm.diff_argv(paths), cwd=scm.root, env=scm.environment)
        except GLib.Error as error:
            self.panel.show_error(f"Failed to start Meld: {error}")

    def _search_result_status(
        self, workspace_path: str
    ) -> tuple[RepositoryRef, FileStatus] | None:
        """Resolve a search path to its most specific cached repository status."""

        project_name = self.active_project_name or ""
        repositories = self.repositories_by_project.get(project_name, set())
        owners = [
            repository
            for repository in repositories
            if repository.path == "."
            or workspace_path == repository.path
            or workspace_path.startswith(f"{repository.path}/")
        ]
        if not owners:
            return None
        repository = max(owners, key=self._repository_path_length)
        repository_path = (
            workspace_path
            if repository.path == "."
            else workspace_path[len(repository.path):].strip("/")
        )
        snapshot = self.snapshots.get((project_name, repository))
        if snapshot is None:
            return None
        statuses, _branch = snapshot
        status = next(
            (item for item in statuses if item.path == repository_path), None
        )
        return (repository, status) if status is not None else None

    def _can_open_search_result_meld(self, workspace_path: str) -> bool:
        """Return whether a search result has a tracked Meld-compatible patch."""

        resolved = self._search_result_status(workspace_path)
        return bool(
            resolved is not None
            and resolved[1].state
            not in {"untracked", "added", "missing", "removed"}
            and self._repository_scm(resolved[0]) is not None
        )

    def _open_search_result_meld(self, workspace_path: str) -> None:
        """Launch path-limited Meld for one eligible search result."""

        resolved = self._search_result_status(workspace_path)
        if (
            resolved is None
            or resolved[1].state in {"untracked", "added", "missing", "removed"}
        ):
            return
        repository, status = resolved
        self._open_diff(repository, status.operation_paths())

    def _open_external(self, repository: RepositoryRef) -> None:
        """Launch TortoiseHg using the contextual repository root."""

        scm = self._repository_scm(repository)
        if not isinstance(scm, MercurialSCM):
            return
        try:
            spawn_detached(scm.external_tool_argv(), cwd=scm.root, env=scm.environment)
        except GLib.Error as error:
            self.panel.show_error(f"Failed to start TortoiseHg: {error}")

    def _update_repository(self, repository: RepositoryRef) -> None:
        """Open the dedicated update workflow for the contextual repository."""

        if self.repository_dialog is not None:
            self.repository_dialog.present()
            return
        self._stop_unattended_verification()
        scm = self._repository_scm(repository)
        watcher = self._repository_watcher(repository)
        if scm is None or watcher is None:
            self.panel.show_error(f"Repository unavailable: {repository.path}")
            return
        self.panel.set_remote_status(repository, RepositorySyncStatus())
        # 2026-08-17: the modal owns one explicit network/update transaction so
        # the main window never mixes it with another repository action.
        self.repository_dialog = RepositoryUpdateDialog(
            self,
            scm,
            watcher,
            self._on_repository_dialog_closed,
            partial(self._open_update_merge_heads, scm, watcher),
        )
        self.repository_dialog.show_all()
        self.repository_dialog.start()

    def _open_update_merge_heads(self, scm: SCM, watcher: RepoWatcher) -> None:
        """Open the explicit head merge on the repository captured by Update."""

        if self.repository_dialog is not None:
            self.repository_dialog.present()
            return
        self.repository_dialog = RepositoryMergeHeadsDialog(
            self, scm, watcher, self._on_repository_dialog_closed,
        )
        self.repository_dialog.show_all()
        self.repository_dialog.start()

    def _open_repository_action(
        self, action: str, repository: RepositoryRef
    ) -> None:
        """Open one dedicated simple repository-action dialog."""

        if (getattr(self, "project_limit", None) is not None
                and self.active_project_name in self.project_limit.blocked):
            return

        if self.repository_dialog is not None:
            self.repository_dialog.present()
            return
        self._stop_unattended_verification()
        scm = self._repository_scm(repository)
        watcher = self._repository_watcher(repository)
        if scm is None or watcher is None:
            self.panel.show_error(f"Repository unavailable: {repository.path}")
            return
        # 2026-08-18: explicit dispatch keeps each modal independent without
        # introducing a workflow controller or a configurable command engine.
        dialog_types = {
            "verify": RepositoryVerifyDialog,
            "publish": RepositoryPublishDialog,
            "new_branch": RepositoryCreateBranchDialog,
            "switch_branch": RepositorySwitchBranchDialog,
            "merge_branch": RepositoryMergeBranchDialog,
            "merge_heads": RepositoryMergeHeadsDialog,
            "tag": RepositoryTagDialog,
        }
        dialog_type = dialog_types.get(action)
        if dialog_type is None:
            self.panel.show_error(f"Unsupported repository action: {action}")
            return
        if dialog_type is RepositoryVerifyDialog:
            self.repository_dialog = RepositoryVerifyDialog(
                self,
                scm,
                watcher,
                self._on_repository_dialog_closed,
                partial(self._on_repository_verified, repository),
            )
        else:
            # 2026-08-19: branch and history actions invalidate a previous
            # comparison locally; they never trigger an implicit remote check.
            self.panel.set_remote_status(repository, RepositorySyncStatus())
            self.repository_dialog = dialog_type(
                self,
                scm,
                watcher,
                self._on_repository_dialog_closed,
            )
        self.repository_dialog.show_all()
        self.repository_dialog.start()

    def _on_repository_verified(
        self,
        repository: RepositoryRef,
        status: RepositorySyncStatus,
    ) -> None:
        """Publish an explicit remote comparison on the active repository row."""

        self.panel.set_remote_status(repository, status)

    def _on_repository_dialog_closed(self) -> None:
        """Forget the completed modal so another repository action may open."""

        self.repository_dialog = None

    def _on_delete_event(self, _window: Gtk.Window, _event: Gdk.Event) -> bool:
        """Intercept clean window closure to inspect tmux foreground processes."""

        if self.config.data["settings"]["general"]["close_to_tray"]:
            self._save_window_state()
            self.terminals.set_activity_monitoring(False)
            self.hide()
            return True
        self._request_close()
        return True

    def _on_window_activity_changed(
        self, window: Gtk.Window, _property: GObject.ParamSpec
    ) -> None:
        """Enable debounced process monitoring only for the foreground window."""

        self.terminals.set_activity_monitoring(window.is_active())

    def _request_close(self) -> None:
        """Protect dirty editors before beginning the terminal exit decision."""

        if self.closing:
            return
        self.closing = True
        self.editor_workspace.request_close_all(self._after_editors_close)

    def _after_editors_close(self, proceed: bool) -> None:
        """Query terminal activity only after editor closure is approved."""

        if proceed:
            # 2026-11-06: freeze input after editor approval so edits made while
            # the asynchronous tmux query runs cannot escape the dirty check.
            self.set_sensitive(False)
            self.terminals.set_activity_monitoring(False)
            self.terminals.query_panes(self._decide_close)
        else:
            self.closing = False

    def _decide_close(self, panes: list[PaneInfo]) -> None:
        """Offer explicit retention or termination whenever tmux panes exist."""

        # 2026-10-16: an idle custom launcher or a shell with background jobs
        # must not take the automatic terminate-all path.
        if not panes:
            self._save_window_state()
            self._final_destroy()
            return
        lines = [f"{len(panes)} open sessions:"]
        for pane in panes:
            if pane.running_process:
                duration = self._format_duration(pane.duration)
                lines.append(f"⚠ {pane.session} ({pane.command} — running {duration})")
            else:
                lines.append(f"✓ {pane.session} (shell at prompt)")
        dialog = Gtk.MessageDialog(
            transient_for=self,
            modal=True,
            message_type=Gtk.MessageType.WARNING,
            buttons=Gtk.ButtonsType.NONE,
            text="Close SLATE?",
        )
        dialog.format_secondary_text("\n".join(lines))
        cancel_button = dialog.add_button("Cancel", Gtk.ResponseType.CANCEL)
        dialog.add_button("Leave in Background", 1)
        dialog.add_button("Terminate All", 2)
        dialog.set_default_response(Gtk.ResponseType.CANCEL)
        dialog.set_focus(cancel_button)
        response = dialog.run()
        dialog.destroy()
        if response == 1:
            self.set_sensitive(False)
            self.terminals.begin_shutdown()
            self._save_window_state()
            self.terminals.retire_idle_shells(self.config.data["projects"], self._final_destroy)
        elif response == 2:
            self._terminate_all(panes)
        else:
            self.closing = False
            self.set_sensitive(True)
            self.terminals.set_activity_monitoring(self.is_active())

    def _terminate_all(self, panes: list[PaneInfo]) -> None:
        """Kill sessions, then poll briefly before cleaning server remnants."""

        # 2026-08-16: i child-exited provocati dalla chiusura dell'app non sono
        # terminali rimossi dall'utente e non devono cancellare la configurazione.
        self.terminals.begin_shutdown()
        self.set_sensitive(False)
        self._save_window_state()
        configured_sessions = {
            session_name(project["name"], terminal_name_value)
            for project in self.config.data["projects"]
            for terminal_name_value in project["terminals"]
        }
        sessions = {pane.session for pane in panes} | configured_sessions
        if not sessions:
            self.terminals.kill_server(self._after_server_kill)
            return
        pending = set(sessions)

        def make_killed(name: str):
            """Create a completion handler for one shutdown session."""

            def killed(_result: CommandResult) -> None:
                """Start disappearance polling after every kill has returned."""

                pending.discard(name)
                if not pending:
                    self._terminate_started_at = GLib.get_monotonic_time() // 1000
                    GLib.timeout_add(200, self._poll_termination)

            return killed

        for name in sessions:
            self.terminals.kill_session(name, make_killed(name))

    def _poll_termination(self) -> bool:
        """Poll pane disappearance until empty or the two-second deadline."""

        self.terminals.query_panes(
            self._on_termination_poll,
            include_duration=False,
        )
        return GLib.SOURCE_REMOVE

    def _on_termination_poll(self, panes: list[PaneInfo]) -> None:
        """Continue bounded polling or kill the dedicated server remnants."""

        elapsed = GLib.get_monotonic_time() // 1000 - self._terminate_started_at
        if panes and elapsed < 2000:
            GLib.timeout_add(200, self._poll_termination)
        else:
            self.terminals.kill_server(self._after_server_kill)

    def _after_server_kill(self, _result: CommandResult) -> None:
        """Finish application shutdown even when tmux was already absent."""

        self._final_destroy()

    def _save_window_state(self) -> None:
        """Persist geometry and paned positions immediately before clean exit."""

        width, height = self.get_size()
        maximized = bool(self.get_window() and self.get_window().get_state() & Gdk.WindowState.MAXIMIZED)
        self.config.data["window"] = {
            "width": width,
            "height": height,
            "maximized": maximized,
        }
        self.config.data["pane_positions"] = [
            self.outer_paned.get_position(),
            self.inner_paned.get_position(),
        ]
        self.config.save()

    def _final_destroy(self) -> None:
        """Release monitors and timers, then destroy the sole window."""

        availability = getattr(self, "project_availability", None)
        if availability is not None:
            availability.close()
        if self.tray_icon is not None:
            self.tray_icon.set_visible(False)
            self.tray_icon = None
        if self.tray_menu is not None:
            self.tray_menu.destroy()
            self.tray_menu = None
        self._close_preview()
        self._close_project_search()
        if self.definition_search is not None:
            self.definition_search.cancel()
            self.definition_search = None
        self._stop_unattended_verification()
        for source_id in self.inactive_watcher_eviction_ids.values():
            GLib.source_remove(source_id)
        self.inactive_watcher_eviction_ids.clear()
        self.evicted_watcher_projects.clear()
        if self.browser_bell_timeout_id is not None:
            GLib.source_remove(self.browser_bell_timeout_id)
            self.browser_bell_timeout_id = None
        self.browser_bell_project_name = None
        self.browser_manager.shutdown()
        self.editor_workspace.shutdown()
        for discovery in self.discovery_by_project.values():
            discovery.cancel()
        for watcher in self.watchers.values():
            watcher.close()
        self.terminals.shutdown()
        self.destroy()

    def _selected_project(self) -> dict | None:
        """Return the project represented by the current tree selection."""

        model, tree_iter = self.project_tree.get_selection().get_selected()
        if tree_iter is None:
            return self.config.find_project(self.active_project_name or "")
        return self.config.find_project(model.get_value(tree_iter, self.COL_PROJECT))

    def _selected_terminal(self) -> tuple[dict, str] | None:
        """Return selected project and terminal only for a terminal row."""

        model, tree_iter = self.project_tree.get_selection().get_selected()
        if tree_iter is None or model.get_value(tree_iter, self.COL_KIND) != "terminal":
            return None
        project = self.config.find_project(model.get_value(tree_iter, self.COL_PROJECT))
        return (
            (project, model.get_value(tree_iter, self.COL_ITEM))
            if project
            else None
        )

    def _repository_scm(self, repository: RepositoryRef) -> SCM | None:
        """Return the typed adapter identified inside the active project."""

        return self.scm_by_repository.get(
            (self.active_project_name or "", repository)
        )

    def _repository_watcher(self, repository: RepositoryRef) -> RepoWatcher | None:
        """Return the typed watcher identified inside the active project."""

        return self.watchers.get((self.active_project_name or "", repository))

    def _refresh_project_watchers(self, project_name: str) -> None:
        """Queue a full status after repository ownership boundaries change."""

        for (name, _repository), watcher in self.watchers.items():
            if name == project_name:
                watcher.request_full()

    def _queue_project_status_paths(
        self, project_name: str, workspace_paths: Sequence[str]
    ) -> None:
        """Route workspace-relative paths to their most specific repository."""

        repositories = self.repositories_by_project.get(project_name, set())
        for workspace_path in workspace_paths:
            owners = [
                repository
                for repository in repositories
                if repository.path == "."
                or workspace_path == repository.path
                or workspace_path.startswith(f"{repository.path}/")
            ]
            if not owners:
                continue
            owner = max(owners, key=SlateWindow._repository_path_length)
            relative = (
                workspace_path
                if owner.path == "."
                else workspace_path[len(owner.path):].strip("/")
            )
            watcher = self.watchers.get((project_name, owner))
            if watcher is not None:
                watcher.request_paths(
                    (relative or ".",),
                )

    @staticmethod
    def _group_statuses_by_repository(
        statuses: Sequence[FileStatus],
    ) -> list[tuple[RepositoryRef, list[FileStatus]]]:
        """Group file targets by repository while retaining visible order."""

        grouped: dict[RepositoryRef, list[FileStatus]] = {}
        for status in statuses:
            repository = RepositoryRef(status.repository, status.scm_type)
            grouped.setdefault(repository, []).append(status)
        return list(grouped.items())

    @staticmethod
    def _repository_path_length(repository: RepositoryRef) -> int:
        """Rank repository ownership candidates by path specificity."""

        return len(repository.path)

    def _update_activity(self, activity: dict[str, bool]) -> None:
        """Update only terminal activity cells whose foreground state changed."""

        parent = self.project_store.get_iter_first()
        while parent:
            child = self.project_store.iter_children(parent)
            while child:
                if self.project_store.get_value(child, self.COL_KIND) != "terminal":
                    child = self.project_store.iter_next(child)
                    continue
                project_name = self.project_store.get_value(child, self.COL_PROJECT)
                terminal_name_value = self.project_store.get_value(child, self.COL_ITEM)
                active = activity.get(session_name(project_name, terminal_name_value), False)
                if self.project_store.get_value(child, self.COL_ACTIVITY) != active:
                    self.project_store.set_value(child, self.COL_ACTIVITY, active)
                    terminal_name_value = self.project_store.get_value(
                        child, self.COL_ITEM
                    )
                    tooltip = (
                        f"{terminal_name_value} — process running"
                        if active
                        else terminal_name_value
                    )
                    self.project_store.set_value(
                        child,
                        self.COL_TOOLTIP,
                        GLib.markup_escape_text(tooltip),
                    )
                child = self.project_store.iter_next(child)
            parent = self.project_store.iter_next(parent)

    def _validate_project_name(self, name: str) -> str | None:
        """Reject ambiguous names and tmux slug collisions before config writes."""

        if not name or any(character in name for character in "/|\n\r"):
            return "The project name is empty or contains reserved characters."
        candidate = slug(name, 30)
        if not candidate:
            return "The project name must contain at least one ASCII letter or digit."
        for project in self.config.data["projects"]:
            if project["name"] == name or slug(project["name"], 30) == candidate:
                return "The project name or tmux slug is already in use."
        return None

    def _validate_terminal_name(
        self, project: dict | None, name: str, old_name: str = ""
    ) -> str | None:
        """Reject terminal names that cannot map uniquely to a tmux session."""

        if project is None:
            return "Project not found."
        if not name or any(character in name for character in "/|\n\r"):
            return "The terminal name is empty or contains reserved characters."
        candidate = slug(name, 20)
        if not candidate:
            return "The terminal name must contain at least one ASCII letter or digit."
        for existing in project["terminals"]:
            if existing != old_name and (
                existing == name or slug(existing, 20) == candidate
            ):
                return "The terminal name or tmux slug is already in use in this project."
        return None

    def _show_error(self, message: str) -> bool:
        """Display operational errors in the persistent third-column area."""

        self.panel.show_error(message)
        return GLib.SOURCE_REMOVE

    def _info(self, title: str, message: str) -> None:
        """Show a short informational modal for an explicit user request."""

        dialog = Gtk.MessageDialog(
            transient_for=self,
            modal=True,
            message_type=Gtk.MessageType.INFO,
            buttons=Gtk.ButtonsType.OK,
            text=title,
        )
        dialog.format_secondary_text(message)
        dialog.run()
        dialog.destroy()

    @staticmethod
    def _format_duration(seconds: int | None) -> str:
        """Format process elapsed seconds for the shutdown warning."""

        if seconds is None:
            return "for an unknown duration"
        if seconds < 60:
            return f"for {seconds}s"
        return f"for {seconds // 60}m"
