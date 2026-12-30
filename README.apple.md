# Adapting SLATE to macOS

> **Experimental and untested:** SLATE is designed to take advantage of Linux
> desktop and userspace features. The author does not have access to a macOS
> system and cannot test or support this port directly. Corrections and
> reproducible test reports are welcome.

SLATE does not currently run on macOS without source changes. Homebrew provides
GTK 3, GtkSourceView 4, PyGObject, VTE, tmux, and Git for macOS, but its
`webkitgtk` formula requires Linux. The current SLATE preflight intentionally
requires WebKitGTK 4.1, so installing the other dependencies is not sufficient.

For a working installation today, follow the [Linux installation guide](README.md).

The steps below are for contributors developing a macOS port.


## Porting and compatibility guide for contributors


### Current compatibility

These findings come from source inspection. No macOS build has been validated.

| Area                      | Status               | First check                                                      |
|---------------------------|----------------------|------------------------------------------------------------------|
| GTK 3, VTE, editor        | Unverified           | Import all three typelibs from the same Python environment.      |
| Browser and previews      | Startup blocker      | Both dependency checks require WebKitGTK 4.1.                    |
| Editor saves              | Linux dependency     | Atomic replacement uses Linux `/proc/self/fd`.                   |
| tmux and process checks   | Unverified           | Compare BSD `ps` fields with those requested by SLATE.           |
| Files, Git, Mercurial     | Unverified           | Exercise Gio monitors, manual scans and repository actions.      |


### Platform-specific dependencies

Use Python 3.11 or newer with PyGObject and the Python `cmarkgfm` module in the same environment.

After installing Homebrew, try the following candidate dependencies.

The command does not install the Python module `cmarkgfm`. Verify it separately in the selected Python environment.

```console
brew install git gtk+3 gtksourceview4 pygobject3 python@3.13 tmux vte3
```

These package names are taken from the current Homebrew formulae but the complete
combination has not been tested with SLATE. In particular, confirm that the same
Homebrew Python can import the required typelibs:

```console
python3.13 -c 'import cmarkgfm'
python3.13 -c 'import gi; gi.require_version("Gtk", "3.0")'
python3.13 -c 'import gi; gi.require_version("GtkSource", "4")'
python3.13 -c 'import gi; gi.require_version("Vte", "2.91")'
```

Do not attempt `brew install webkitgtk` on macOS: Homebrew currently builds that
formula only for Linux.


### Required source changes

Check both `_missing_gi_dependencies()` in [launcher.py](slate/launcher.py) and
`validate_dependencies()` in [main.py](slate/main.py).

A change to the launcher alone still leaves the application unable to start.

The existing tolerant import in `slate/browser.py` already records a missing
WebKitGTK dependency. The port must complete that separation without weakening
Linux validation:

1. Keep WebKitGTK 4.1 mandatory on Linux.
2. Exclude WebKitGTK from the mandatory preflight only when the detected platform
   is macOS.
3. Disable browser actions without changing the layout when WebKitGTK is absent.
4. Preserve existing browser rows in the configuration, but show a clear
   unavailable message instead of deleting them.
5. Keep browser profile data and URLs out of project working copies.
6. Guard [preview.py](slate/preview.py), [editor_render.py](slate/editor_render.py) and
   [experimental_editor.py](slate/experimental_editor.py) so Markdown and HTML remain editable as source without WebKit.

The `--disable-gpu` option changes WebKit rendering settings. It cannot supply a missing WebKit typelib.

Do not silently substitute Safari for an embedded browser. Opening an external
browser is a different operation and must remain explicit.


### Hardcoded paths and external commands

[terminals.py](slate/terminals.py) asks `ps` for fields including `etimes`, `pgid` and `tpgid`.

Verify elapsed time in seconds and foreground process group detection before relying on close or rename checks.

Check that a Finder launch can locate tmux, Git and optional Mercurial without a shell startup script.

Keep existing profile paths readable if adopting macOS application directories.


On Linux the normal launcher forks twice. The macOS path should run the GTK
application directly while developing, with application bundling handled as a
later packaging step. Linux startup behavior must remain unchanged.

SLATE currently delegates external file opening to `xdg-open`. Introduce a
platform adapter that selects:

```text
Linux:  xdg-open PATH
macOS:  open PATH
```

Commands must continue to use argument arrays through the existing asynchronous
process helpers. Do not invoke a shell to build these commands.


### Security requirements

[anchored_save.py](slate/anchored_save.py) keeps the verified parent directory open and saves through
`/proc/self/fd/<fd>/<name>`.

A macOS implementation must keep the write tied to that directory even if a parent is renamed or replaced by a symlink.

Preserve atomic replacement, permissions and external-change detection. Test a replaced parent in a disposable project.

Check descriptor-relative reads and deletion in `bounded_read_worker.py` and `flat_delete_worker.py` as well.

The dedicated tmux socket invariant also applies on macOS: every tmux invocation
must keep using SLATE's configured socket and must never reach the user's personal
tmux server.


### Packaging considerations

Test from a source checkout first, then repeat the same operations from the installed package in an unrelated working directory.

Keep CSS, SVG icons and the `styles/` directory beside the Python modules as declared in [pyproject.toml](pyproject.toml).

Include the GTK resources, schemas and GI typelibs needed by the selected runtime.

SLATE uses `sys.executable` as a Python interpreter in several places.

| Entry point                       | What to exercise in the package                        |
|-----------------------------------|--------------------------------------------------------|
| `slate/bounded_read.py`           | Open a file through the bounded read worker.           |
| `slate/experimental_editor.py`    | Compute a diff with the editor worker.                 |
| `slate/project_files.py`          | Delete a disposable flat directory after confirmation. |
| `slate/git_credentials.py`        | Invoke the Git credential helper in isolation.         |
| `slate/main.py`                   | Restart SLATE with the same profile.                   |

In a [PyInstaller bundle](https://pyinstaller.org/en/stable/runtime-information.html#using-sys-executable-and-sys-argv-0),
`sys.executable` points to the application launcher.

Passing Python's `-m` or `-c` arguments to it can reopen SLATE or fail to start a worker.

A package could retain a private Python interpreter or dispatch each supported worker explicitly.

For a macOS application bundle, test startup from Finder and verify that reconnecting uses the same dedicated tmux server.


### Migration checklist

After implementing the platform changes, run from a checkout with a separate persistent profile.

```console
git clone https://github.com/badpenguin/slate.git
cd slate
python3.13 run-slate --profile mac-port --debug
```

- [ ] Verify imports and both startup checks on each CPU architecture you can test.
- [ ] Check activation, profile locking, restart, light and dark themes, and clean shutdown.
- [ ] Test Ctrl+C, clipboard shortcuts, links, terminal reconnection and process detection.
- [ ] Check file creation, atomic saves, external edits, symlink rejection and external opening.
- [ ] Exercise Git and Mercurial watches, commits, reverts, branches and tags in disposable repositories.
- [ ] Reopen Markdown and HTML as source and verify that unavailable browser rows survive restart.
- [ ] Repeat the worker checks above from the application bundle.


### How to contribute

[Report a macOS result](https://github.com/badpenguin/slate/issues) with the commit, macOS version, CPU architecture,
Python and Homebrew package versions, launch method, reproduction steps and expected and actual behavior.

Identify the first failed check and redact private paths, URLs and credentials from logs.

Keep GTK 3 and Linux behavior intact. Propose a native WKWebView backend separately.


### Relevant upstream packages

- [GTK 3 for Homebrew](https://formulae.brew.sh/formula/gtk%2B3)
- [GtkSourceView 4 for Homebrew](https://formulae.brew.sh/formula/gtksourceview4)
- [PyGObject for Homebrew](https://formulae.brew.sh/formula/pygobject3)
- [VTE for Homebrew](https://formulae.brew.sh/formula/vte3)
- [tmux for Homebrew](https://formulae.brew.sh/formula/tmux)
- [WebKitGTK for Homebrew, Linux only](https://formulae.brew.sh/formula/webkitgtk)
