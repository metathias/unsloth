// SPDX-License-Identifier: AGPL-3.0-only
// Copyright 2026-present the Unsloth AI Inc. team. All rights reserved. See /studio/LICENSE.AGPL-3.0

/** Audible alert when a tool call waits on the user's approval.
 *
 * The approval card is easy to miss when the window is not focused (or
 * the user is looking elsewhere), and a parked tool call eventually
 * times out. A short two-tone chime makes the request noticeable.
 * Synthesized with the Web Audio API, so no audio asset ships.
 *
 * Browsers gate AudioContext behind a user gesture; by the time a tool
 * call parks, the user has sent a message, so the context is normally
 * unlocked. If it is still suspended, resume() is attempted and any
 * failure is swallowed: the card still appears either way.
 */

let sharedContext: AudioContext | null = null;
let lastPlayedAt = 0;

/** Minimum gap between chimes, so a batch of tool calls does not stack. */
const MIN_GAP_MS = 1000;

function getContext(): AudioContext | null {
  if (typeof window === "undefined") return null;
  if (!sharedContext) {
    const Ctor =
      window.AudioContext ??
      (window as unknown as { webkitAudioContext?: typeof AudioContext }).webkitAudioContext;
    if (!Ctor) return null;
    try {
      sharedContext = new Ctor();
    } catch {
      return null;
    }
  }
  return sharedContext;
}

function tone(ctx: AudioContext, frequency: number, startAt: number, duration: number) {
  const oscillator = ctx.createOscillator();
  const gain = ctx.createGain();
  oscillator.type = "triangle";
  oscillator.frequency.value = frequency;
  // Gentle attack and release so the chime does not click.
  gain.gain.setValueAtTime(0, startAt);
  gain.gain.linearRampToValueAtTime(0.4, startAt + 0.015);
  gain.gain.linearRampToValueAtTime(0, startAt + duration);
  oscillator.connect(gain).connect(ctx.destination);
  oscillator.start(startAt);
  oscillator.stop(startAt + duration + 0.02);
}

/** Play the approval chime once per new approval (throttled). */
export function playApprovalChime(): void {
  const now = Date.now();
  if (now - lastPlayedAt < MIN_GAP_MS) return;
  lastPlayedAt = now;
  try {
    const ctx = getContext();
    if (!ctx) return;
    const play = () => {
      const startAt = ctx.currentTime + 0.01;
      tone(ctx, 880, startAt, 0.14);
      tone(ctx, 659.25, startAt + 0.15, 0.2);
    };
    if (ctx.state === "suspended") {
      // Play once the context unlocks instead of dropping the chime.
      void ctx.resume().then(play).catch(() => undefined);
      return;
    }
    play();
  } catch {
    // Audio is best-effort; the approval card is the real signal.
  }
}
