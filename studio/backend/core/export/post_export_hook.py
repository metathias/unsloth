# SPDX-License-Identifier: AGPL-3.0-only
# Copyright 2026-present the Unsloth AI Inc. team. All rights reserved. See /studio/LICENSE.AGPL-3.0

"""Post-export hook runner.

An export request may carry ``rad_export_command``: a conversion command to run once the export
itself has succeeded, e.g. Brilliance's ``rad-export``, which turns the exported checkpoint into a
``.rad`` container for the Radiance server. The command runs with the export's save directory
appended as its source argument (and an optional ``--recipe``), with ``UNSLOTH_POST_EXPORT=1`` in
its environment; a hook that prints ``UNSLOTH_HOOK_OUTPUT=<path>`` on its last line has that
artifact listed with the export details.

The hook runs after the export operation has released the orchestrator lock and the export
subprocess is idle, so it may run for as long as a conversion takes without holding up the next
export. Failures never fail the export: they are returned as a message and logged.
"""

from __future__ import annotations

import os
import subprocess
from typing import List, Optional, Tuple

from loggers import get_logger

logger = get_logger(__name__)

_HOOK_MARKER = "UNSLOTH_HOOK_OUTPUT="
# A conversion of a large checkpoint can far outlast a normal export; keep a generous ceiling.
_HOOK_TIMEOUT_SECONDS = 6 * 60 * 60


def run_post_export_hook(
    command: List[str],
    save_directory: str,
    recipe: Optional[str] = None,
) -> Tuple[bool, Optional[str], Optional[str]]:
    """Run the post-export hook; return ``(ok, message, hook_output)``.

    ``command`` is the executable plus its arguments; the save directory is appended as the source
    argument and ``--recipe`` when a recipe is given. The hook's ``UNSLOTH_HOOK_OUTPUT=<path>``
    line (if any) is returned as ``hook_output``.
    """
    argv = [str(part) for part in command if part]
    if not argv:
        return False, "Post-export hook command is empty.", None
    argv.append(str(save_directory))
    if recipe:
        argv += ["--recipe", str(recipe)]
    env = {**os.environ, "UNSLOTH_POST_EXPORT": "1"}
    logger.info("Running post-export hook: %s", " ".join(argv))
    try:
        proc = subprocess.run(
            argv,
            capture_output = True,
            text = True,
            env = env,
            timeout = _HOOK_TIMEOUT_SECONDS,
        )
    except FileNotFoundError:
        return False, f"Post-export hook not found: {argv[0]}", None
    except subprocess.TimeoutExpired:
        return False, f"Post-export hook timed out after {_HOOK_TIMEOUT_SECONDS // 3600} h.", None
    except Exception as exc:
        return False, f"Post-export hook failed to start: {exc}", None
    tail = (proc.stdout or "").strip().splitlines()
    hook_output = next(
        (line[len(_HOOK_MARKER):].strip() for line in reversed(tail) if line.startswith(_HOOK_MARKER)),
        None,
    )
    if proc.returncode != 0:
        stderr_tail = (proc.stderr or "").strip()[-500:]
        return (
            False,
            f"Post-export hook exited {proc.returncode}. {stderr_tail}".strip(),
            hook_output,
        )
    if hook_output and not os.path.exists(hook_output):
        logger.warning("Post-export hook reported %s but the file does not exist", hook_output)
        hook_output = None
    return True, None, hook_output
