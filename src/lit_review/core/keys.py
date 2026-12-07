"""The AI key of this computer's user, given in the Review settings: kept in
~/.config/litreview/keys.env (readable by the user only), never in a project folder, which may be
shared. A key already in the environment wins; this one wins over a .env file."""
from __future__ import annotations

import contextlib
import os
from pathlib import Path

KEY = "OPENROUTER_API_KEY"


def path() -> Path:
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "litreview" / "keys.env"


def _read() -> dict[str, str]:
    try:
        lines = path().read_text().splitlines()
    except OSError:
        return {}
    return {k.strip(): v.strip() for k, _, v in (x.partition("=") for x in lines) if k.strip() and v.strip()}


def load() -> None:
    """Puts the saved key in the environment, unless one is there already."""
    for k, v in _read().items():
        os.environ.setdefault(k, v)


def save(value: str) -> None:
    """Saves the key (empty: removes it) and uses it from now on."""
    value = value.strip()
    p = path()
    p.parent.mkdir(parents=True, exist_ok=True)
    keys = _read() | {KEY: value}
    p.write_text("".join(f"{k}={v}\n" for k, v in keys.items() if v))
    with contextlib.suppress(OSError):
        p.chmod(0o600)
    if value:
        os.environ[KEY] = value
    else:
        os.environ.pop(KEY, None)
    from litkit import llm  # its clients keep the key they were made with
    llm._CLIENTS.clear()


def hint() -> str:
    """The key in use, as shown: where it comes from and its last four characters ("" if none)."""
    saved, env = _read().get(KEY), os.environ.get(KEY)
    if env:
        return f"{'saved in the settings' if env == saved else 'from the environment'} (…{env[-4:]})"
    if saved:
        return f"saved in the settings (…{saved[-4:]})"
    from dotenv import dotenv_values, find_dotenv
    if (f := find_dotenv(usecwd=True)) and (v := dotenv_values(f).get(KEY)):
        return f"from {f} (…{v[-4:]})"
    return ""
