# Auto context compression now works over remote connections (LAN connector)

Fixes: *"Unsloth Auto Context compression does not work on remote connected clients"* — reproduced in LAN connector mode, where a local Studio chat runs against a peer Studio over the LAN.

**Files:** 2 changed, +68/−2 · **Scope:** backend-only (pure Python, nothing to compile)

## Problem

On a chat served through a remote peer Studio connection:

- No context-usage meter in the UI (the `context_usage` frame never fired).
- No auto-compaction: long chats truncated or were refused past the window instead of compacting.
- `served_context_window()` always returned `None` for the peer, so the compaction threshold was never set and `plan.auto` never turned on.

The reported setup: a connection typed `llama_cpp` pointing at a peer Studio's OpenAI-compatible endpoint, with a saved model id that does not exactly match any entry in the peer's listing (a dropped repo prefix), while the peer lists two models — the resident one (publishing `owned_by: "unsloth-studio"` and `context_length`) and a second one with no window.

## Root cause (two gaps)

1. **`unsloth_studio` was missing from `_SERVED_WINDOW_PROVIDERS`** (`core/inference/external_provider.py`). The served-window read — and the meter frame gated on it — only ran for `vllm`, `llama_cpp`, `custom`, `ollama`. A peer Studio connection never resolved its window, even when the peer published one.

2. **The saved model id did not match the peer's listing, under a connection type the old code did not associate with Studio.** Neither the id match nor the single-model fallback applied, so the old code bailed out with `None` at the "a gateway listing one other model" branch before ever seeing the peer's `context_length`. Gap 1 alone was not sufficient for this setup.

## Fix

`studio/backend/core/inference/external_provider.py`:

1. Added `unsloth_studio` to `_SERVED_WINDOW_PROVIDERS` — any Remote-Unsloth-typed connection now reads its peer's served window.

2. New module constant `_STUDIO_OWNED_BY = "unsloth-studio"` — the marker every `/v1/models` entry of a peer Studio carries (stamped unconditionally by the peer's listing builder for every model and backend). The **entry**, not the connection type, identifies whose window it is, so a `llama_cpp`- or `custom`-typed connection to a peer Studio benefits identically.

3. Two keyed branches in `ExternalProviderClient._read_served_window`:
   - when no listing entry matched and the single-model fallback did not apply, fall back to the first Studio-owned entry that carries a window — a peer Studio resolves an id its listing does not carry (a dropped or stale repo prefix) to its resident model, so the resident window is the window its chat fits;
   - when the matched entry is Studio-owned (or the connection is typed `unsloth_studio`), return its listed `context_length` as the served window instead of bailing out.

Both branches are gated on the `owned_by` marker, so vLLM / llama-server / Ollama / custom gateways / hosted providers keep their existing behaviour untouched.

### Generality

The fix is protocol-driven, not setup-driven: it keys on the peer's listing markers and reads only generic window fields (`context_length` / `context_window` / `max_context_length`), for any model, past and future. It tolerates id mismatches of that shape for any Studio-to-Studio connection, and multiple clients on one peer (or many peers) resolve independently — the marker is per-listing, and the window cache is keyed on `(provider_type, base_url, credential, model)`.

Known limits: the peer must publish `context_length` (an older peer degrades to the pre-fix `None`, never worse); a peer hosting several Studio models with different windows where the requested id matches none falls back to the first windowed Studio entry (best effort, deterministic for all clients).

## Tests

`studio/backend/tests/test_external_auto_compaction.py` (+52), three new cases:

- `test_an_unsloth_studio_connection_compacts_to_the_peers_served_window` — `unsloth_studio`-typed connection, peer publishes a window.
- `test_an_unsloth_studio_peer_under_a_llama_cpp_connection_compacts_to_its_window` — the reported setup exactly: `llama_cpp` connection, `owned_by: "unsloth-studio"` entries, un-prefixed requested id absent from the listing.
- `test_an_unsloth_studio_peer_without_a_listed_window_keeps_the_whole_chat` — graceful degradation when the peer publishes no window.

Results: new tests + neighbouring served-window tests **7 passed**; full related suites (auto-compaction, remote-unsloth connections/peer, served-window route, provider-listing window, connection-catalog window) **97 passed, 1 failed** — the single failure (`test_a_llama_server_template_default_is_sent_along_with_the_date`) is pre-existing on a clean checkout (a missing-dependency artifact of the minimal test venv, unrelated to this change). `ruff check` clean on both files.

## Real-world verification (live LAN)

Drove a running Studio backend through `/v1/chat/completions` against a real peer Studio over the LAN: a fresh thread, two small turns, then an ~883,000-character (~220,700-token) report as the final message asking for its findings.

- `context_usage` frame fired with `{"context_window": 256000}` — previously dead entirely for this connection type.
- `generation_progress` frame `{"phase": "compacting"}` — auto-compaction ran (`plan.auto` on).
- `context_truncated` frame: 4 older turns dropped and summarised (`prompt_tokens_before: 222072 → after: 222271`); the peer accepted the 220K-token prompt within its real 256K window and answered coherently, citing specifics from the report.
- The compaction summary persisted to `chat_thread_summaries` and correctly captured the facts from the dropped turns; live UI threads on the same connection gained auto-summaries (`manual: 0`).
- `served_context_window()` returns **256000** for both id spellings through the installed runtime (was `None` before the fix).
