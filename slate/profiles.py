"""Parse named profiles and isolate persistent SLATE resources without importing GTK."""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
import re
import tempfile


def parse_profile(argv: list[str]) -> tuple[list[str], str | None]:
    """Extract one bounded profile name while leaving other launcher options intact."""

    clean = argv[:1]
    profile = None
    index = 1
    while index < len(argv):
        argument = argv[index]
        if argument == "--profile" or argument.startswith("--profile="):
            if profile is not None:
                raise ValueError("Specify --profile only once.")
            if argument == "--profile":
                index += 1
                if index == len(argv):
                    raise ValueError("--profile requires a name.")
                name = argv[index]
            else:
                name = argument.partition("=")[2]
            if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", name):
                raise ValueError("Profile names must contain 1–64 letters, numbers, underscores or hyphens, starting with a letter or number.")
            profile = name
        else:
            clean.append(argument)
        index += 1
    if profile is not None and "--agent-debug" in clean:
        raise ValueError("The --profile and --agent-debug options are incompatible; use --debug with a profile instead.")
    return clean, profile


def _xdg_root(variable: str, fallback: Path) -> Path:
    """Use an absolute XDG override, falling back for empty or relative values."""

    # 2026-11-16: XDG considera vuoti e percorsi relativi come override assenti;
    # Path("") produrrebbe invece un percorso relativo alla working directory.
    configured = Path(os.environ.get(variable) or "")
    return configured if configured.is_absolute() else fallback


def prepare_profile(name: str) -> None:
    """Select stable config, tmux, application, lock and browser namespaces for a profile."""

    # 2026-11-16: un profilo persistente parte vuoto e non eredita gli override
    # della sessione personale. Non cambiare XDG per i processi lanciati nei
    # terminali: soltanto le directory WebKit di SLATE devono essere isolate.
    digest = hashlib.sha256(name.encode("utf-8")).hexdigest()[:24]
    home = Path.home()
    config_home = _xdg_root("XDG_CONFIG_HOME", home / ".config")
    data_home = _xdg_root("XDG_DATA_HOME", home / ".local" / "share")
    cache_home = _xdg_root("XDG_CACHE_HOME", home / ".cache")
    runtime = _xdg_root("XDG_RUNTIME_DIR", Path(tempfile.gettempdir()))
    os.environ.update({
        "SLATE_PROFILE": name,
        "SLATE_CONFIG": str(config_home / "slate" / "profiles" / name / "config.json"),
        "SLATE_APPLICATION_ID": f"it.slate.SLATE.Profile.p{digest}",
        "SLATE_TMUX_SOCKET": f"slate-profile-{digest}",
        "SLATE_INSTANCE_LOCK": str(runtime / f"slate-{os.getuid()}-profile-{digest}.lock"),
        "SLATE_BROWSER_DATA": str(data_home / "slate" / "profiles" / name / "webkit"),
        "SLATE_BROWSER_CACHE": str(cache_home / "slate" / "profiles" / name / "webkit"),
    })
