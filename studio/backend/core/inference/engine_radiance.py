# SPDX-License-Identifier: AGPL-3.0-only
# Copyright 2026-present the Unsloth AI Inc. team. All rights reserved.

"""Radiance (served by Brilliance on Windows): recognised only; Studio never installs or launches it.

The user runs the Brilliance server on their own machine (typically a separate host) and adds it
under Connections as a custom server. Recognition matters because `served_engine` fingerprints a
custom connection with the registered engines' probe paths: matching /version here unlocks the
streaming options (usage chunks, prompt-progress chunks) a bare custom endpoint never gets.
"""

from __future__ import annotations

from .engine_specs import ServerEngine, register


class Radiance(ServerEngine):
    id = "radiance"
    name = "Radiance (Brilliance)"
    version = "2.13"
    # The user runs Brilliance themselves; Studio neither installs nor loads it.
    managed = False
    # Brilliance serves .rad containers; nothing here installs or converts them.
    formats = ("rad",)
    systems = ("Linux", "Windows")
    gpu_platforms = ("rocm",)
    # POST /tokenize answers {"count": N} without loading the model (tokenizer-only counting).
    exact_token_count = True
    # /version carries "engine": "radiance" (and, on Windows builds, a "brilliance" block);
    # no other registered server's /version or /health answer carries that key.
    fingerprint = ("/version", lambda body: body.get("engine") == "radiance")
    # Brilliance parses `return_progress` on chat and completion bodies and emits prompt-progress
    # chunks while a long prefill runs (core/server/oai.cpp, Sink::set_prompt_progress).
    prompt_progress = True

    def support_reason(self, gpu_platform):
        return (
            "Radiance is served by Brilliance, which Studio does not install. Start Brilliance "
            "on your server machine, then add it under Connections as a custom server pointing "
            "at its port."
        )

    def ready(self, health, get) -> bool:
        # /health answers {"status": "ok"} while serving, 503 while stopping or wedged.
        return isinstance(health, dict) and health.get("status") == "ok"

    def count_tokens(self, post, model, body) -> int:
        return int(post("/tokenize", body)["count"])


register(Radiance())
