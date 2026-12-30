# SLATE — Simple Linux Agent Terminal Environment

English | [Italiano](README.it.md)

SLATE brings projects, persistent terminals, Git/Mercurial changes, files,
an editor, and web pages together in a single GTK 3 application for Linux.

It is designed for people who work on multiple projects at the same time and
want to find their terminals and tools in one place, without creating state
files inside working directories.

## Features

- an ordered list of projects and their terminals;
- persistent terminals through a dedicated tmux server;
- quick launch of Codex, Claude Code, or any shell command;
- status and essential operations for Git and Mercurial repositories;
- file browsing with previews and context actions;
- one GtkSourceView editor with editable compact, unified, and side-by-side diffs,
  plus Markdown and HTML rendering;
- GUI restart without interrupting tmux sessions;
- a WebKitGTK browser with regular, incognito, and responsive preview modes;
- on-demand loading: no terminals, editors, or web pages are opened at startup
  until they are selected.

## Quick installation

### Requirements

SLATE requires:

- Linux with a desktop environment and graphical session;
- Python 3.11 or later with PyGObject;
- GTK 3, GtkSourceView 4, Vte 2.91, and WebKitGTK 4.1;
- tmux 3.x;
- Git to clone SLATE and manage Git repositories.

#### Debian, Ubuntu, and Linux Mint

On Debian 12 or later, Ubuntu 24.04 or later, and Linux Mint 22 or later,
install the required components with:

```console
sudo apt update
sudo apt install git gir1.2-gtk-3.0 gir1.2-gtksource-4 \
    gir1.2-vte-2.91 gir1.2-webkit2-4.1 python3 python3-cmarkgfm python3-gi tmux
```

#### Fedora

Install the required components with:

```console
sudo dnf install git gtk3 gtksourceview4 python3 python3-gobject \
    tmux vte291 webkit2gtk4.1
```

#### Arch Linux

Upgrade the system and install the required components from the official
repositories with:

```console
sudo pacman -Syu --needed git gtk3 gtksourceview4 python python-gobject \
    tmux vte3 webkit2gtk-4.1
```

### Optional tools

These tools enable additional features but are not required to launch SLATE.
On Debian, Ubuntu, and Linux Mint, install them with:

```console
sudo apt install meld mercurial ripgrep tortoisehg xdg-utils
```

On Fedora, install them with:

```console
sudo dnf install meld mercurial ripgrep tortoisehg xdg-utils
```

On Arch Linux, install the tools available from the official repositories
with:

```console
sudo pacman -S --needed meld mercurial ripgrep xdg-utils
```

TortoiseHg is available separately from the Arch User Repository (AUR).

| Tool           | Feature                                     |
| -------------- | ------------------------------------------- |
| Meld           | Graphical comparisons                       |
| Mercurial      | Mercurial repositories                      |
| TortoiseHg     | TortoiseHg interface for Mercurial repos    |
| ripgrep        | Project file-content search                 |
| `xdg-open`     | Open with the default desktop application   |

The **Codex** button requires the
[Codex CLI](https://learn.chatgpt.com/docs/codex/cli), already installed and
authenticated.

The **Claude Code** button requires [Claude Code](https://code.claude.com/docs/en/overview), already installed and authenticated.

Both integrations are optional; other SLATE features remain available without them.

### Clone and launch

```console
git clone https://github.com/badpenguin/slate.git
cd slate
./run-slate
```

There is no need to run `pip install`: the checkout contains the application's
Python code, while the GTK libraries are provided by system packages.

## First use

1. Click **New Project** and choose an existing directory.
2. Select the project in the left column.
3. Click **New Terminal** to create the project's first terminal.
4. Use **Codex** to open `codex resume`, or **Execute** to start and remember a
   custom command.

SLATE associates each terminal with the selected project. Switching to another
project does not interrupt any processes, and returning to it reuses the same
terminal.

## Interface

The window is divided into three columns:

1. **Projects**: open projects, terminals, editors, and web pages.
2. **Workspace**: the selected terminal, editor, or browser.
3. **Revisions/Files**: repository changes or the file tree.

```text
New Project | New Terminal | Execute ▾ | Codex | Claude Code | Open URL | Incognito
┌────────────────────────┬──────────────────────────────────────────┬────────────────────────────┐
│ PROJECTS               │ WORKSPACE                                │ CHANGES | FILES            │
├────────────────────────┼──────────────────────────────────────────┼────────────────────────────┤
│ ▾ demo-project         │ $ npm run dev                            │ Git · main                 │
│   terminal-1           │ Starting the development server...       │                            │
│   codex-1              │                                          │ Modified                   │
│   src/app.py           │ The selected terminal, editor, or        │   [×] src/app.py           │
│   Web Page             │ browser occupies this column.            │                            │
│                        │                                          │ New                        │
│ ▸ second-project       │ Switching items does not interrupt       │   [ ] tests/test_app.py    │
│                        │ processes in other terminals.            │                            │
│                        │                                          │ Commit message             │
│                        │                                          │ [Select all] [Commit]      │
└────────────────────────┴──────────────────────────────────────────┴────────────────────────────┘
```

The active project keeps its terminals, open files, and web pages separate.
The text sizes for Revisions, Files, and Editor can be adjusted in **Settings**.

In **Settings → Terminal**, you can show the tmux status bar and choose a **Background color**.

The color applies immediately to all open terminals and is saved for future terminals.

**Reset** restores the original VTE background without changing the text color or ANSI palette.

With the project sidebar focused, press `Ctrl+W` to close the selected file or web page.

**Settings → Editor** lets you choose an installed monospaced font and its
size, alongside syntax themes, a plain-text color, and backgrounds for added
and removed diff lines. The font list excludes proportional families; an
unavailable font falls back to system monospace. Font and size apply to all
code views and the preview.

The preview contains 15 lines of highlighted code, including added and removed
lines, and updates as you make choices. The text override leaves syntax colors
unchanged; those follow the selected theme. **Reset colors and theme** restores
automatic colors and theme while keeping your font and size. These preferences
apply globally and are remembered for existing and future documents.

**IntelliJ Light (PhpStorm)** is bundled with SLATE and needs no separate
installation. Additional GtkSourceView 4 XML themes can be copied to
`~/.local/share/gtksourceview-4/styles/`; restart SLATE to find them in the theme
selector.

The **More actions** menu includes **Restart** immediately before **Quit**.
Restart saves the window state and restarts only the GUI, retaining every tmux
session, including idle shells. Unsaved editor files still require a save or
discard decision; cancelling keeps SLATE open. Restart does not ask whether to
keep tmux running.

### Separate profiles

Run a persistent, initially empty profile for screenshots or manual checks:

```console
slate --profile screenshots
```

The default configuration is `~/.config/slate/profiles/screenshots/config.json`.

The profile has its own application identity, runtime lock, tmux server, browser cookies and cache, so it can run alongside your
personal instance without displaying its projects.

It keeps its settings across launches and Restart; no personal configuration is copied.

Browser data is under `~/.local/share/slate/profiles/screenshots/webkit` and cache under
`~/.cache/slate/profiles/screenshots/webkit`, respecting the corresponding XDG directory overrides.

Profile names accept 1–64 ASCII letters, digits, underscores and hyphens, starting with a letter or digit.

Use `slate --profile screenshots --debug` for foreground diagnostics.

`--agent-debug` remains a separate temporary mode and cannot be combined with `--profile`.


## Terminals

### Creation and persistence

**New Terminal** creates a persistent shell. **Execute** accepts a command line and
automatically assigns a name such as `ssh-1` or `npm-1`. **Codex** creates a
`codex-N` terminal and starts `codex resume`.

**Claude Code** creates a `claude-N` terminal and opens the project session picker with `claude --resume`.

Both launchers enable terminal bell notifications for that invocation, using SLATE's existing attention bell without changing
user-wide agent settings.

The **Commands** section in **Settings** defines reusable global launchers. Each
launcher has a label, a shell command, and an icon selected from the icons
available in the current GTK theme. When at least one launcher exists, the small
arrow beside **Execute** opens them as buttons in the configured order. Choosing
one creates a new persistent terminal in the active project; with no configured
launchers, the arrow is not shown. Existing terminals retain their chosen icon
if a launcher is later edited or removed.

SLATE also remembers the command associated with each terminal. If the tmux
session is still active, it simply reconnects to it; if the session no longer
exists, SLATE recreates it when it is first selected. Running `exit` removes
the finished terminal from the list.

Plain shell terminals have separate history files for each terminal and project,
kept outside the working directory. Their history identity survives renaming.
Codex, Claude Code, and custom-command terminals use their existing shell history settings.

A terminal can be renamed with **Rename** or `F2`. When Codex or Claude Code is running in that
terminal, SLATE also submits `/rename NAME` to rename its conversation.

File references such as `public/file.php:171` open in the internal editor at that line with a plain left click.

Right-clicking a reference also offers **Open file**.

Links are resolved inside the terminal's project; references outside it, including external symbolic links, are blocked.


### Shortcuts

| Action                  | Shortcuts                         |
| ----------------------- | --------------------------------- |
| Copy                    | `Ctrl+Shift+C` or `Ctrl+Insert`   |
| Paste                   | `Ctrl+Shift+V` or `Shift+Insert`  |
| Interrupt the process   | `Ctrl+C`                          |
| Rename the terminal     | `F2`                              |

`Ctrl+C` without Shift always reaches the process running in the terminal.

## Git and Mercurial changes

The **Revisions** tab detects Git and Mercurial repositories in the
project directory and its subdirectories. Status is updated automatically when
files or repository metadata change.

Selecting a modified text file opens the unified editor in **Compact** mode,
initially read-only. The same opening behavior applies in **Files**. Supported
images retain their dedicated preview, fitted to the available area. New files
show their current contents; removed files show immutable repository history;
recognized moves appear as `source → destination`.

Automatic status updates are limited to 1,000 entries per project. Reaching
the limit blocks the Revisions panel for that project and displays a diagnostic.
Resolve the excess manually, for example by ignoring generated files, then use
**Scan** to retry. Scan diagnostics can be selected and copied.

### Commit and revert

- tracked files are included in a commit using the checkboxes;
- new files must be added explicitly with **Add**;
- **Select all** selects all tracked files;
- the commit becomes available after entering a message;
- `Ctrl+Enter` performs the commit;
- reverting and deleting require confirmation.

The Git view is intentionally similar to the Mercurial view: it does not split
staged and unstaged changes, and it never runs `git add` automatically before a
commit.

### Repository operations

The repository root context menu provides:

- **Verify**;
- **Update**;
- **Publish**;
- **New branch**;
- **Switch branch**;
- **Merge branch**;
- **Merge heads…** (Mercurial);
- **Assign tag**;
- opening in Meld and, for Mercurial, in TortoiseHg.

If **Update** reports multiple heads on the same Mercurial branch, open **Merge heads…** and select the head to merge.

Start with a clean working copy and no pending merge.

Review the result and commit the merge manually.

SLATE only uses remotes and upstreams that are already configured. It does not
configure destinations automatically, perform force pushes or rebases, or
create commits automatically during merges. Conflicts, divergences, and
ambiguous situations are reported and left for the user to handle explicitly.

Remote status is verified without a dialog once when the project is first
activated and again after every manual **Scan**. The checks remain lazy to the
active project, run one repository at a time, and never request credentials;
they can only reuse credentials already available in Git's memory cache or an
SSH agent. **Verify** remains available for an explicit retry.

During **Publish**, Git automatically requests any credentials
required by an HTTPS remote. SLATE displays a username and password or token
dialog and keeps the values in Git's memory-only credential cache for up to 60
minutes. Credentials are never written to SLATE's configuration, the repository,
or a persistent credential manager. GitHub requires a personal access token
instead of the account password.

Git worktrees and submodules where `.git` is a file are not supported.

### Quick file actions

| Action                                   | Shortcut   |
| ---------------------------------------- | ---------- |
| View with the default application        | `V`        |
| Edit in the built-in editor              | `E`        |
| Add a new file                           | `A`        |
| Delete with confirmation                 | `Delete`   |
| Match checkboxes for highlighted files   | `Space`    |

## Files and editor

The **Files** tab displays the project tree. Directories are loaded on demand
and retain their expansion and position when switching between projects.

- **+ File** creates a file;
- the context menu can create directories, rename and delete items, and open a
  terminal at the selected location;
- **Hidden** shows hidden files;
- **Excluded** shows files ignored by the repository;
- **Expand** recursively opens the tree while stopping at large
  excluded directories;
- the refresh icon or `F5` rescans the file tree manually.

The `.git`, `.hg`, and `.svn` metadata directories are never displayed.
Files can browse directory symlinks outside the project and show their files
in a read-only preview. Editing, terminals, context actions, and mutations are
blocked on those external branches. Internal aliases of the same physical file
reuse the same editor document.

UTF-8 text files can be edited regardless of their extension, including
`.hgignore`, `.gitignore`, `.env`, and extensionless files. Binary files and
files larger than 5 MiB are rejected by the asynchronous loader.

### One editor, five views

Selecting a text file in Files or Revisions shows a temporary read-only document
in the workspace. Selection alone does not add an editor row to **Projects**.
Use **Edit**, **Edit in SLATE**, or `E` to enable editing and keep the document in
Projects. All views share the same source buffer, undo history, and save operation.

The icon-and-text buttons appear in this order:

| View               | Content                                                              |
| ------------------ | -------------------------------------------------------------------- |
| **Compact**        | Editable unified diff with three context lines around each change.   |
| **Unified**        | Editable diff with the full file and removed lines.                  |
| **Side by side**   | Repository version on the left, editable current file on the right.  |
| **Editor**         | Current source with syntax highlighting and line numbers.            |
| **Renderer**       | Rendered Markdown or HTML; available only for those file types.      |

Diff views enable **Ignore whitespace** by default.

Turn it off to see spacing and indentation changes without editing the file.

Syntax highlighting is available in **Unified** and both **Side by side**
columns. Each version is parsed separately so removed comments or strings do
not affect the current code. **Compact** keeps its plain diff colors.

Syntax updates run incrementally and pause while the document is hidden. All
three diff views use vivid red and green change backgrounds; Unified and Side
by side adapt them to the light or dark theme without overriding syntax colors.

**Compact** is the default for changed files. Files without changes open in
Renderer for Markdown/HTML, or Editor otherwise. Untracked files open in Editor.
Mode choices belong to the open document and are not saved between restarts.
Changing to a diff mode positions it at the first difference; ordinary refreshes
preserve navigation. Previous/next-change buttons move between changed blocks.

Double-click an omitted block in Compact to expand unchanged lines. Current
lines can be edited directly in any diff mode; removed lines and repository
history are read-only. Saving writes only the current source, including any
unchanged lines hidden by Compact. Rendering uses a separate local-document
context with scripts and remote resources blocked.

The editor provides search, undo/redo, and atomic saving. If the file also changes
on disk, SLATE asks which version to keep instead of overwriting it automatically.
After a PHP file is saved, an asynchronous `php -l` check reports syntax failures
in an error dialog; the file remains saved.

`Ctrl+B` or **Go to Definition** in the editor and quick-preview context menus
searches declaration-shaped matches with ripgrep. A unique result opens at its
source line; ambiguous definitions reuse the project-search result chooser.
This lookup is intentionally heuristic and does not require an LSP server.

The editor supports UTF-8 text files and does not retain drafts of unsaved
content.

### Project search

The **Project Search** button or `Ctrl+Shift+F` searches file contents in the active
project. Search starts automatically from four characters, uses literal
smart-case matching, and respects ignored files, excluded directories, and the
5 MiB text limit.

Results show the matching source line on the left and its relative path and
line number on the right. Moving the selection centers that line in a read-only contextual preview. At most 100
results are shown. The context menu and `V`, `E`, and `D` respectively
open the file with its desktop application, edit it in SLATE,
or open an available patch in Meld. `Esc` closes search.

When `rg` is unavailable, SLATE still starts normally and disables only this
feature.

## Browser

**Open URL** adds a web page to the project. Regular pages retain
their URL, title, and position and are loaded only when first selected.

**Incognito** creates a separate ephemeral context for each page. SLATE
remembers the tab and its last URL, but discards anonymous cookies and storage;
after a restart, it creates a new incognito context.

The **Responsive** menu centers the page within predefined dimensions and
scales it down when it does not fit the available space. It does not emulate
touch, DPR, or the user agent. `F12` or `Ctrl+Shift+I` opens the WebKit developer
tools.

| Action                     | Shortcut                 |
| -------------------------- | ------------------------ |
| Focus the URL bar          | `Ctrl+L`                 |
| Back/Forward               | `Alt+←` / `Alt+→`        |
| Reload                     | `Ctrl+R` or `F5`         |
| Stop                       | `Esc`                    |
| Close the page             | `Ctrl+W`                 |
| Open the developer tools   | `F12` or `Ctrl+Shift+I`  |

## Data and tmux sessions

The configuration is stored in:

```text
~/.config/slate/config.json
```

SLATE does not write configuration, cache, or state files inside project
directories.

Regular web pages share the profile stored in:

```text
$XDG_DATA_HOME/slate/webkit
$XDG_CACHE_HOME/slate/webkit
```

Terminals exclusively use the separate `tmux -L slate` server, isolated from
the user's personal tmux server. Sessions survive a GUI crash, but not a reboot
or logout that terminates user processes.

Active sessions can be listed and reached manually:

```console
tmux -L slate list-sessions
tmux -L slate attach-session -t SESSION_NAME
```

To detach from tmux without ending the session, press `Ctrl+B`, then `D`.

On systems configured with `KillUserProcesses=yes`, persistence beyond logout
may require:

```console
loginctl enable-linger "$USER"
```

Consider this setting carefully because it affects the entire user session,
not only SLATE.

## Diagnostics

Run `slate -h` or `slate --help` to list startup options without opening a window.

If SLATE exits with `EGL_NOT_INITIALIZED` when opening Markdown, HTML or the browser, restart it with `slate --disable-gpu`.

This disables WebKit DMA-BUF rendering and accelerated compositing for that run.

From a source checkout, use `./run-slate --debug --disable-gpu` to keep diagnostics visible in the terminal.

To keep SLATE attached to the terminal and display errors and tracebacks:

```console
./run-slate --debug
```

Debug mode uses the production configuration and sessions. It may also print
complete URLs: review the output before sharing it because query strings and
fragments can contain tokens or other sensitive data.

To start an isolated instance with temporary configuration, application ID,
and tmux socket:

```console
./run-slate --agent-debug
```

A second normal launch does not create another window: it presents the already
running instance.

## Tests

The automated suite does not open GTK windows:

```console
./tests/run-final-checks.sh
```

Manual interface verification remains separate because the window manager may
briefly give focus to a test window.

## Issues and contributions

Bug reports and proposals can be opened in the
[GitHub issue tracker](https://github.com/badpenguin/slate/issues). Include the
Linux distribution, SLATE version, reproduction steps, and any diagnostic
messages after removing sensitive data.

## License

- **SLATE** is free software distributed under the terms of the GNU General
  Public License, version 2 or, at your option, any later version. The complete
  text is available in [`LICENSE`](LICENSE).
- The **Git logomark** was created by Jason Long and is distributed under the
  [CC BY 3.0](https://creativecommons.org/licenses/by/3.0/) license.
- The Mercurial **“droplets” logo** was created by Cali Mastny and Matt Mackall
  and is distributed under the GPLv2+ license.
- The **Incognito** icon is an original SLATE design distributed under the
  GPLv2+ license.
- The **Codex** button uses the grayscale Blossom to identify the OpenAI service
  it launches; OpenAI and its related graphics are trademarks of OpenAI.
- **Git and the Git logo** are either registered trademarks or trademarks of
  Software Freedom Conservancy, Inc., the corporate host of the Git project.
