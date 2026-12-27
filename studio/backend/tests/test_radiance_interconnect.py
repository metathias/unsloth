# SPDX-License-Identifier: AGPL-3.0-only
# Copyright 2026-present the Unsloth AI Inc. team. All rights reserved. See /studio/LICENSE.AGPL-3.0

"""Brilliance/Radiance interconnect: fleet state, error mapping, cache telemetry, sampling defaults."""

from __future__ import annotations

import asyncio
import json

import httpx
import pytest

from core.inference import external_provider as ep_mod
from core.inference.external_provider import (
    ExternalProviderClient,
    _friendly_provider_error_text,
    _friendly_radiance_error_text,
)

_OK_SSE = 'data: {"choices":[{"index":0,"delta":{"content":"ok"}}]}\n\n' "data: [DONE]\n\n"


def _run_stream(handler, *, provider_type="custom", model="m", **kwargs):
    """Run one stream_chat_completion against a MockTransport handler; return (lines, bodies)."""
    bodies: list[dict] = []

    def wrapped(request: httpx.Request) -> httpx.Response:
        if request.method == "POST" and request.url.path.endswith("/chat/completions"):
            bodies.append(json.loads(request.content.decode()))
        return handler(request)

    mock_client = httpx.AsyncClient(transport=httpx.MockTransport(wrapped))
    client = ExternalProviderClient(
        provider_type=provider_type,
        base_url="http://127.0.0.1:1234/v1",
        api_key="",
    )
    lines: list[str] = []

    async def run():
        try:
            async for line in client.stream_chat_completion(
                messages=[{"role": "user", "content": "hi"}],
                model=model,
                **kwargs,
            ):
                lines.append(line)
        finally:
            await mock_client.aclose()

    loop = asyncio.new_event_loop()
    prev = ep_mod._http_client
    ep_mod._http_client = mock_client
    try:
        loop.run_until_complete(run())
    finally:
        ep_mod._http_client = prev
        loop.close()
    return lines, bodies


# -- Fleet state --

def test_radiance_fleet_states_parsed():
    """GET /admin/fleet -> {id: state} map, cached."""
    fleet_body = {
        "models": [
            {"id": "qwen4", "state": "resident"},
            {"id": "lfm3", "state": "cold"},
            {"id": "bad", "no_state": True},
        ]
    }

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/admin/fleet":
            return httpx.Response(200, json=fleet_body)
        if request.url.path.endswith("/models"):
            return httpx.Response(200, json={"data": [
                {"id": "qwen4", "owned_by": "radiance", "max_model_len": 200000},
                {"id": "lfm3", "owned_by": "radiance"},
            ]})
        return httpx.Response(404)

    mock_client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    client = ExternalProviderClient(
        provider_type="custom", base_url="http://127.0.0.1:1234/v1", api_key="",
    )

    async def run():
        states = await client._radiance_fleet_states()
        assert states == {"qwen4": "resident", "lfm3": "cold"}
        states2 = await client._radiance_fleet_states()
        assert states2 is states

    loop = asyncio.new_event_loop()
    prev = ep_mod._http_client
    ep_mod._http_client = mock_client
    try:
        loop.run_until_complete(run())
    finally:
        ep_mod._http_client = prev
        ep_mod._radiance_fleet_states.clear()
        loop.close()


def test_radiance_fleet_states_fail_soft():
    """A refused or unreachable /admin/fleet returns {} and never raises."""
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(403, json={"error": "forbidden"})

    mock_client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    client = ExternalProviderClient(
        provider_type="custom", base_url="http://127.0.0.1:1234/v1", api_key="",
    )

    async def run():
        states = await client._radiance_fleet_states()
        assert states == {}

    loop = asyncio.new_event_loop()
    prev = ep_mod._http_client
    ep_mod._http_client = mock_client
    try:
        loop.run_until_complete(run())
    finally:
        ep_mod._http_client = prev
        ep_mod._radiance_fleet_states.clear()
        loop.close()


# -- Fleet commands --

def test_radiance_fleet_command_posts_admin_route():
    """radiance_fleet_command -> POST /admin/models/:name/load?wait=0; 202 -> {"ok": True}."""
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.path == "/admin/models/qwen4/load":
            return httpx.Response(202, json={"id": "qwen4", "state": "loading"})
        return httpx.Response(404)

    mock_client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    client = ExternalProviderClient(
        provider_type="custom", base_url="http://127.0.0.1:1234/v1", api_key="",
    )

    async def run():
        result = await client.radiance_fleet_command("qwen4", "load")
        assert result == {"ok": True, "state": "loading"}

    loop = asyncio.new_event_loop()
    prev = ep_mod._http_client
    ep_mod._http_client = mock_client
    try:
        loop.run_until_complete(run())
    finally:
        ep_mod._http_client = prev
        loop.close()

    assert len(seen) == 1
    request = seen[0]
    assert request.method == "POST"
    assert request.url.path == "/admin/models/qwen4/load"
    assert request.url.query == b"wait=0"


def test_radiance_fleet_command_unload_quotes_id_and_drops_cache():
    """An id with a slash is quoted into one path segment; success drops the cached state."""
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"id": "pool/qwen4", "state": "cold"})

    mock_client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    client = ExternalProviderClient(
        provider_type="custom", base_url="http://127.0.0.1:1234/v1", api_key="",
    )
    key = (client.base_url, client._credential_digest())
    ep_mod._radiance_fleet_states[key] = (float("inf"), {"pool/qwen4": "resident"})

    async def run():
        result = await client.radiance_fleet_command("pool/qwen4", "unload")
        assert result == {"ok": True, "state": "cold"}

    loop = asyncio.new_event_loop()
    prev = ep_mod._http_client
    ep_mod._http_client = mock_client
    try:
        loop.run_until_complete(run())
    finally:
        ep_mod._http_client = prev
        ep_mod._radiance_fleet_states.clear()
        loop.close()

    # httpx re-normalizes the path and decodes %2F back to /, so the raw request line is what
    # proves the id was quoted into one segment; the server decodes it back to the fleet id.
    assert seen[0].url.raw_path.startswith(b"/admin/models/pool%2Fqwen4/unload")
    assert key not in ep_mod._radiance_fleet_states


def test_radiance_fleet_command_fail_soft():
    """A 403 (no admin rights) answers {"ok": False} with the server's reason; never raises."""
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(403, json={"error": "forbidden"})

    mock_client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    client = ExternalProviderClient(
        provider_type="custom", base_url="http://127.0.0.1:1234/v1", api_key="",
    )

    async def run():
        result = await client.radiance_fleet_command("qwen4", "unload")
        assert result["ok"] is False
        assert result["status"] == 403
        assert result["error"] == "forbidden"
        unknown = await client.radiance_fleet_command("qwen4", "delete")
        assert unknown["ok"] is False

    loop = asyncio.new_event_loop()
    prev = ep_mod._http_client
    ep_mod._http_client = mock_client
    try:
        loop.run_until_complete(run())
    finally:
        ep_mod._http_client = prev
        loop.close()


# -- Error mapping --

def test_radiance_501_capability_refusal_gets_prefix():
    raw = "/v1/audio/speech requires an audio generation model; this one generates text"
    result = _friendly_radiance_error_text(501, raw)
    assert result.startswith(raw)
    assert "Brilliance model-capability refusal" in result


def test_radiance_501_non_capability_passes_through():
    raw = "some unrelated 501 message"
    assert _friendly_radiance_error_text(501, raw) == raw


def test_radiance_400_passes_through():
    raw = '{"error":{"message":"bad field","type":"invalid_request_error"}}'
    assert _friendly_radiance_error_text(400, raw) == raw


def test_friendly_provider_error_routes_radiance():
    raw = "/v1/chat/completions requires a chat template"
    result = _friendly_provider_error_text("custom", 501, raw, engine_id="radiance")
    assert "Brilliance model-capability refusal" in result


def test_friendly_provider_error_non_radiance_unchanged():
    raw = "some error"
    assert _friendly_provider_error_text("custom", 501, raw, engine_id=None) == raw
    assert _friendly_provider_error_text("ollama", 501, raw) == raw


# -- Cache-hit telemetry --

def test_cached_tokens_flows_through_usage():
    """Brilliance's prompt_tokens_details.cached_tokens reaches the usage chunk."""
    usage_chunk = {
        "choices": [],
        "usage": {
            "prompt_tokens": 100,
            "completion_tokens": 50,
            "total_tokens": 150,
            "prompt_tokens_details": {"cached_tokens": 80},
        },
    }
    sse = (
        'data: {"choices":[{"index":0,"delta":{"content":"hello"}}]}\n\n'
        + "data: " + json.dumps(usage_chunk) + "\n\n"
        + "data: [DONE]\n\n"
    )

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=sse, headers={"content-type": "text/event-stream"})

    lines, _ = _run_stream(handler)
    usage_lines = [l for l in lines if '"usage"' in l]
    assert usage_lines, "no usage chunk in stream"
    parsed = json.loads(usage_lines[0][len("data: "):])
    assert parsed["usage"]["prompt_tokens_details"]["cached_tokens"] == 80


# -- Sampling defaults --

def test_radiance_omits_temperature_when_not_set():
    """A radiance engine with no user-set temperature gets no temperature field."""
    version_body = {"engine": "radiance", "version": "2.13"}

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/version":
            return httpx.Response(200, json=version_body)
        if path.endswith("/chat/completions"):
            return httpx.Response(200, content=_OK_SSE,
                                  headers={"content-type": "text/event-stream"})
        if path == "/props":
            return httpx.Response(200, json={
                "default_generation_settings": {"n_ctx": 200000, "params": {
                    "temperature": 1.0, "top_k": 20, "top_p": 0.95,
                }}
            })
        if path.endswith("/models"):
            return httpx.Response(200, json={"data": [
                {"id": "m", "owned_by": "radiance", "max_model_len": 200000}
            ]})
        return httpx.Response(404)

    lines, bodies = _run_stream(handler, temperature=None, top_p=None)
    assert bodies, "no request body captured"
    body = bodies[0]
    assert "temperature" not in body, "temperature should be omitted, got %s" % body.get("temperature")
    assert "top_p" not in body, "top_p should be omitted, got %s" % body.get("top_p")


def test_non_radiance_sends_temperature():
    """A non-radiance custom server still gets the explicit temperature."""
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/chat/completions"):
            return httpx.Response(200, content=_OK_SSE,
                                  headers={"content-type": "text/event-stream"})
        return httpx.Response(404)

    lines, bodies = _run_stream(handler, temperature=0.7, top_p=0.9)
    assert bodies
    body = bodies[0]
    assert body.get("temperature") == 0.7
    assert body.get("top_p") == 0.9
