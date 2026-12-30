// SPDX-License-Identifier: AGPL-3.0-only
// Copyright 2026-present the Unsloth AI Inc. team. All rights reserved. See /studio/LICENSE.AGPL-3.0

import { create } from "zustand";
import { persist } from "zustand/middleware";

// Skills switch: off hides the pill and skill tools; unset follows whether a skill is ticked.
interface SkillsSwitchState {
  on: boolean | null;
  setOn: (on: boolean | null) => void;
}

// True while the remote sync apply drives this store: a mirrored write must
// not bounce back into the thread snapshot as a local edit.
let applyingRemoteSkillsSwitch = false;

export function setApplyingRemoteSkillsSwitch(applying: boolean): void {
  applyingRemoteSkillsSwitch = applying;
}

// Set by the chat runtime store once its module has loaded, so a user toggle
// here also lands on the open thread's snapshot (Canopy sync).
let captureThreadEdit: ((field: string, value: unknown) => void) | null = null;

export function registerSkillsSwitchThreadCapture(
  capture: (field: string, value: unknown) => void,
): void {
  captureThreadEdit = capture;
}

export const useSkillsSwitchStore = create<SkillsSwitchState>()(
  persist(
    (set) => ({
      on: null,
      setOn: (on) => {
        set({ on });
        if (!applyingRemoteSkillsSwitch && typeof on === "boolean") {
          captureThreadEdit?.("skillsOn", on);
        }
      },
    }),
    {
      name: "unsloth_chat_skills_on",
    },
  ),
);

export function skillsSwitchedOn(
  on: boolean | null,
  enabledCount: number,
): boolean {
  return on ?? enabledCount > 0;
}
