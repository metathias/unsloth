# SPDX-License-Identifier: AGPL-3.0-only
# Copyright 2026-present the Unsloth AI Inc. team. All rights reserved. See /studio/LICENSE.AGPL-3.0

"""Canopy (tablet companion) endpoints.

The supervisor in ``core/canopy_supervisor.py`` starts Canopy's laptop
servers (chat_server :4731, receiver :4730) when the backend loads.
These endpoints expose that as an in-app option: read live status and
toggle autostart without a separate watchdog process.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from auth.authentication import get_current_subject
from core import canopy_supervisor

router = APIRouter()


class CanopySettings(BaseModel):
    enabled: bool | None = None
    dir: str | None = None


@router.get("/status")
def canopy_status(current_subject: str = Depends(get_current_subject)):
    return canopy_supervisor.status()


@router.post("/settings")
def canopy_settings(
    payload: CanopySettings, current_subject: str = Depends(get_current_subject)
):
    if payload.enabled is not None:
        canopy_supervisor.set_enabled(payload.enabled)
        if payload.enabled:
            canopy_supervisor.start()
        else:
            canopy_supervisor.stop()
    if payload.dir:
        canopy_supervisor.set_dir(payload.dir)
    return canopy_supervisor.status()
