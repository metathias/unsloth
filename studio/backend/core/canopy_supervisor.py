# SPDX-License-Identifier: AGPL-3.0-only
# Copyright 2026-present the Unsloth AI Inc. team. All rights reserved. See /studio/LICENSE.AGPL-3.0

"""Canopy (tablet companion) supervisor.

Canopy's laptop servers live outside Unsloth:

* ``chat_server.py`` -- chat mirror / send / dictation server (port 4731)
* ``receiver.py`` -- tablet mic receiver feeding VB-Cable (port 4730)

Both need to be up whenever Unsloth is, so this module owns them from
the backend lifespan instead of a separate watchdog process. When
enabled it launches any missing server as a detached child and polls
the ports every 15 s, relaunching anything that died.

Configuration (first match wins):

* ``UNSLOTH_CANOPY_AUTOSTART`` env var ("0"/"1") -- operator override.
* The ``canopy_autostart`` app setting in studio.db -- the in-app
  option, toggled via ``POST /api/canopy/settings``.
* Default: enabled, receiver directory from ``UNSLOTH_CANOPY_DIR`` or
  the default Canopy checkout path.

Children are started detached (``CREATE_NO_WINDOW`` on Windows) and
left running across backend restarts; the port probe prevents
duplicates. Nothing here may block or fail lifespan startup.
"""

from __future__ import annotations

import json
import logging
import os
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

AUTOSTART_SETTING_KEY = "canopy_autostart"
DIR_SETTING_KEY = "canopy_dir"
DEFAULT_DIR = r"D:\MetaRepo\SunAndMoon\tabletmic\receiver"
POLL_INTERVAL_S = 15.0

# (name, port, argv suffix) -- receiver plays into VB-Cable "CABLE Input"
# so Unsloth dictation picks up the tablet mic as "CABLE Output".
_SERVICES = (
    ("chat_server", 4731, ["chat_server.py"]),
    ("receiver", 4730, ["receiver.py", "--play", "CABLE Input"]),
)

_lock = threading.Lock()
_thread: threading.Thread | None = None
_stop = threading.Event()
_children: dict[str, subprocess.Popen] = {}


def _truthy(value: Any) -> bool | None:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "on")
    return None


def autostart_enabled() -> bool:
    env = _truthy(os.environ.get("UNSLOTH_CANOPY_AUTOSTART"))
    if env is not None:
        return env
    try:
        from storage.studio_db import get_app_setting

        stored = _truthy(get_app_setting(AUTOSTART_SETTING_KEY, None))
        if stored is not None:
            return stored
    except Exception:  # noqa: BLE001 -- settings unreadable: default on
        pass
    return True


def receiver_dir() -> Path:
    env = os.environ.get("UNSLOTH_CANOPY_DIR")
    if env:
        return Path(env)
    try:
        from storage.studio_db import get_app_setting

        stored = get_app_setting(DIR_SETTING_KEY, None)
        if isinstance(stored, str) and stored.strip():
            return Path(stored)
    except Exception:  # noqa: BLE001 -- settings unreadable: default path
        pass
    return Path(DEFAULT_DIR)


def set_enabled(enabled: bool) -> None:
    from storage.studio_db import upsert_app_settings

    upsert_app_settings({AUTOSTART_SETTING_KEY: bool(enabled)})


def set_dir(directory: str) -> None:
    from storage.studio_db import upsert_app_settings

    upsert_app_settings({DIR_SETTING_KEY: str(directory)})


def _port_open(port: int) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=2):
            return True
    except OSError:
        return False


def _launch(name: str, argv: list[str], cwd: Path) -> None:
    try:
        out = open(cwd / f"{name}.log", "ab")
        kwargs: dict[str, Any] = {}
        if sys.platform == "win32":
            kwargs["creationflags"] = (
                subprocess.CREATE_NO_WINDOW | subprocess.DETACHED_PROCESS
            )
            kwargs["startupinfo"] = subprocess.STARTUPINFO()
            kwargs["startupinfo"].dwFlags |= subprocess.STARTF_USESHOWWINDOW
        proc = subprocess.Popen(
            argv, cwd=str(cwd), stdout=out, stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL, **kwargs,
        )
        with _lock:
            _children[name] = proc
        log.info("canopy: launched %s (pid %s): %s", name, proc.pid, " ".join(argv))
    except Exception as exc:  # noqa: BLE001 -- never break the poll loop
        log.warning("canopy: FAILED to launch %s: %r", name, exc)


def _poll_once() -> None:
    here = receiver_dir()
    if not here.is_dir():
        log.debug("canopy: receiver dir missing: %s", here)
        return
    for name, port, suffix in _SERVICES:
        if _port_open(port):
            continue
        log.info("canopy: %s down on :%d; relaunching", name, port)
        _launch(name, [sys.executable, "-u", *suffix], here)
        time.sleep(2)  # let the port bind before re-checking others


def _supervise() -> None:
    log.info("canopy supervisor started (dir=%s)", receiver_dir())
    while not _stop.wait(POLL_INTERVAL_S):
        try:
            _poll_once()
        except Exception as exc:  # noqa: BLE001 -- a bad tick must not kill supervision
            log.warning("canopy: poll failed: %r", exc)


def start() -> None:
    """Start supervision if enabled. Safe to call more than once."""
    global _thread
    if not autostart_enabled():
        log.info("canopy supervisor disabled by setting/env")
        return
    with _lock:
        if _thread is not None and _thread.is_alive():
            return
        _stop.clear()
        _thread = threading.Thread(
            target=_supervise, name="canopy-supervisor", daemon=True
        )
        _thread.start()
    # First pass immediately so servers are up without waiting a poll.
    try:
        _poll_once()
    except Exception as exc:  # noqa: BLE001
        log.warning("canopy: initial launch failed: %r", exc)


def stop() -> None:
    """Stop supervision. Children are left running (they outlive restarts)."""
    _stop.set()


def status() -> dict[str, Any]:
    here = receiver_dir()
    services = []
    for name, port, _suffix in _SERVICES:
        running = _port_open(port)
        pid = None
        with _lock:
            proc = _children.get(name)
            if proc is not None and proc.poll() is None:
                pid = proc.pid
        services.append({"name": name, "port": port, "running": running, "pid": pid})
    return {
        "enabled": autostart_enabled(),
        "dir": str(here),
        "dir_exists": here.is_dir(),
        "supervising": _thread is not None and _thread.is_alive(),
        "services": services,
    }
