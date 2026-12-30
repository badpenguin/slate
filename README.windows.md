# Running SLATE on Windows through WSLg

> **Experimental and untested:** SLATE is designed to take advantage of Linux
> desktop and userspace features. The author does not have access to a Windows
> system and cannot test or support this procedure directly. Corrections and
> reproducible test reports are welcome.

SLATE does not currently support native Windows. The practical adaptation is to
run the unchanged Linux application inside WSL 2 and display it on the Windows
desktop through WSLg. Microsoft documents WSLg support for Linux GUI applications
on Windows 10 build 19044 or later and Windows 11.

## 1. Install WSL 2 and a minimal Ubuntu environment

Open PowerShell as Administrator and run:

```powershell
wsl --install -d Ubuntu
wsl --update
```

This installs the Ubuntu command-line userspace, not Ubuntu Desktop or a complete
desktop environment. WSLg supplies the display integration needed by GTK.

If a compatible WSL 2 distribution is already installed, it can be reused
instead of installing Ubuntu. Restart Windows if requested, complete the Ubuntu
first-run setup, and confirm that the distribution uses WSL 2:

```powershell
wsl --list --verbose
```

If the Ubuntu entry reports version 1, convert it with:

```powershell
wsl --set-version Ubuntu 2
```

See Microsoft's current
[WSLg installation guide](https://learn.microsoft.com/windows/wsl/tutorials/gui-apps)
if GUI applications cannot open a display.

## 2. Install the Linux dependencies

Run the following commands inside the Ubuntu terminal, not in PowerShell:

```console
sudo apt update
sudo apt install git gir1.2-gtk-3.0 gir1.2-gtksource-4 \
    gir1.2-vte-2.91 gir1.2-webkit2-4.1 python3 python3-cmarkgfm python3-gi tmux
```

Optional integrations can be installed with:

```console
sudo apt install meld mercurial tortoisehg vim-gtk3 xdg-utils
```

Install Codex or any other CLI agent inside Ubuntu as well. A Windows-side agent
installation is not automatically shared with the Linux environment.

## 3. Clone and launch SLATE

Keep SLATE and its projects in the WSL Linux filesystem:

```console
mkdir -p ~/src
cd ~/src
git clone https://github.com/badpenguin/slate.git
cd slate
./run-slate
```

Do not run `pip install`. SLATE uses the Python code from the checkout and the
GTK libraries installed by `apt`.

Microsoft recommends keeping files used by Linux tools in the Linux filesystem
for the best performance. Prefer paths such as `~/projects/example` over
`/mnt/c/projects/example`. Windows can access them through `\\wsl$\Ubuntu\home`.
See the
[WSL filesystem guidance](https://learn.microsoft.com/windows/wsl/filesystems).

Closing SLATE leaves tmux sessions running inside WSL.

A full Windows shutdown or an explicit `wsl --shutdown` ends those sessions.


## Porting and compatibility guide for contributors


### Current compatibility

WSLg displays the Linux application on the Windows desktop. A native Windows build would run under Windows Python.

The table describes source requirements. Neither route has been validated by the author.

| Area                   | WSL 2 with WSLg                           | Native Windows                                           |
|------------------------|-------------------------------------------|----------------------------------------------------------|
| Startup and locking    | Test the Linux launcher and lock.         | Blocked by Unix process and lock APIs.                   |
| Terminal sessions      | Test VTE and tmux inside Ubuntu.          | Requires a compatible terminal and session backend.      |
| Browser and previews   | Test Linux WebKitGTK and graphics.        | WebKitGTK 4.1 is required and unverified.                |
| Editor and files       | Test Linux paths and mounted drives.      | Linux descriptor paths block the current save routine.   |
| Git and Mercurial      | Test Linux tools in each filesystem.      | Check path handling, credentials and process execution.  |


### Platform-specific dependencies

For WSL, install the packages above in the same distribution that runs SLATE.

Check Python 3.11 or newer, `cmarkgfm`, PyGObject, GTK 3, GtkSourceView 4, VTE 2.91, WebKitGTK 4.1 and tmux.

For native development, first establish which typelibs can load in one Windows Python environment.

Check [launcher.py](slate/launcher.py) and [main.py](slate/main.py) for separate startup checks.

WebKit also powers HTML and Markdown rendering in [preview.py](slate/preview.py) and [editor_render.py](slate/editor_render.py).


### Hardcoded paths and external commands

The Linux behavior should remain the default. Any optional WSL-specific changes
should be isolated behind explicit platform detection and preserve SLATE's
existing security and tmux invariants.

- Keep the dedicated SLATE tmux socket inside WSL; never target a Windows or
  unrelated tmux server.
- Continue using Linux paths internally. Convert paths with `wslpath` only when
  passing an explicit path to a Windows process.
- Keep `xdg-open` as the Linux default. A future WSL adapter may use `wslview` or
  `explorer.exe` when the user explicitly requests a Windows application.
- Do not place SLATE configuration or state in a project or on a mounted Windows
  working copy.
- Treat `/mnt/*` file monitoring as a compatibility case: manual **Scan** must
  remain available when cross-filesystem events are delayed or lost.

For native Windows, review `/bin/false` in [repository_verify.py](slate/repository_verify.py) before enabling remote checks.

Preserve non-interactive operation even when no credential helper is available.


### Required source changes for native Windows

- [launcher.py](slate/launcher.py) uses `os.fork()` twice. Define foreground and detached launch behavior separately.
- [instance.py](slate/instance.py) uses `fcntl.flock`, Unix ownership and `os.getuid()`.
  Provide a per-user, per-profile lock that releases on process exit.
- [terminals.py](slate/terminals.py) expects VTE, dedicated tmux sessions, `/dev/` TTY names and Unix `ps` fields.
  Document how a proposed backend preserves reconnection, foreground process checks and Ctrl+C before changing it.
- [watcher.py](slate/watcher.py) uses Gio monitors. Test rename events, drive letters and case handling before replacing any code.


### Security requirements

[anchored_save.py](slate/anchored_save.py) saves through `/proc/self/fd/<fd>/<name>` after opening the parent directory.

A native implementation must keep file operations bound to the verified directory across renames and junction changes.

Preserve atomic saves, external-change checks and confirmation before destructive actions.

Review descriptor-relative operations in `bounded_read_worker.py` and `flat_delete_worker.py` together with saving.

Use a disposable project to verify that symlinks and junctions cannot redirect writes or deletions outside the root.

Keep the existing read-only Files preview exception separate from editor and terminal access.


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

A Windows shortcut that starts SLATE via WSL must select the correct distribution and Linux working directory.

Label any such package as requiring WSL 2 and WSLg.


### Migration checklist

- [ ] Start from Ubuntu and PowerShell via `wsl`, recording the distribution and launch directory.
- [ ] Verify GTK clipboard behavior, Ctrl+C, terminal creation, rename, reconnection and removal.
- [ ] Check regular and incognito pages, Markdown and HTML rendering.
- [ ] Compare Git and Mercurial refreshes under `~/projects` and `/mnt/c`, including manual **Scan**.
- [ ] Test safe saves, link rejection and explicit opening in Linux and Windows applications.
- [ ] Compare closing the GUI, suspending Windows and restarting WSL using disposable sessions.
- [ ] For a native prototype, validate instance isolation and all worker entry points independently of WSL.


### How to contribute

[Report a Windows result](https://github.com/badpenguin/slate/issues) with the SLATE commit, Windows build and execution route.

For WSL include the distribution, WSL version and whether the project lives on a Linux filesystem or a Windows mount.

For a native prototype include the Python architecture, GTK runtime and terminal backend.

Give reproduction steps, expected and actual behavior, and the first failing check.

Redact private paths, URLs and credentials from logs.
