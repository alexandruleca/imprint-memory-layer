"use client";

import { useSyncExternalStore } from "react";
import type { HaloLayout, LauncherRecorder, LauncherState } from "@/lib/launcher";
import type { WakeView } from "@/lib/wake";
import type { WakeReport } from "@/lib/wake-listener";

/** What the desktop app's preload script (ui-electron/preload.js) gives its windows; absent in a browser. */
declare global {
  interface Window {
    electronAPI?: {
      isElectron: boolean;
      platform: string;
      /** It asks "Leave without saving?" for a page that holds itself open; a shell without this only stays. */
      asksBeforeLeaving?: boolean;
      requestMicrophoneAccess?: () => Promise<{ status: string }>;
      openMicrophoneSettings?: () => Promise<boolean>;
      close: () => void;
      quit: () => void;
      minimize: () => void;
      maximize: () => void;
      /** Person-acting secret from the launcher after a reload stripped the fragment (ADR 0368). */
      personActingSecret?: () => string | null;
      /** The desktop app follows the dashboard's theme choice (ADR 0154). */
      setTheme?: (choice: "light" | "dark" | "system") => void;
      openCompanion: () => void;
      closeCompanion: () => void;
      pinCompanion: (pinned: boolean) => void;
      recoverCompanion?: () => void;
      beginCompanionDrag?: (point: { x: number; y: number }) => void;
      moveCompanionDrag?: (point: { x: number; y: number }) => void;
      endCompanionDrag?: () => void;
      openDashboard?: () => void;
      /** Open the Agents window (ADR 0232), on a Task's drawer when one is given. */
      openAgents?: (task?: string) => void;
      launcherMenu?: () => void;
      beginLauncherDrag?: (point: { x: number; y: number }) => void;
      moveLauncherDrag?: (point: { x: number; y: number }) => void;
      endLauncherDrag?: () => void;
      reportRecorder?: (state: LauncherRecorder) => void;
      reportRecorderLevels?: (levels: [number, number]) => void;
      onRecorderCommand?: (callback: (command: { type: "start"; title: string; project: string; others: boolean } | { type: "stop" }) => void) => () => void;
      onDashboardGoto?: (callback: (page: string) => void) => () => void;
      getRecorder?: () => Promise<LauncherRecorder | null>;
      startRecording?: (options: { title: string; project: string; others: boolean; consent: true }) => void;
      stopRecording?: () => void;
      onRecorder?: (callback: (update: { state?: LauncherRecorder; levels?: [number, number] }) => void) => () => void;
      collapseCompanion?: () => void;
      toggleLauncherRing?: (focus?: "first" | "last" | null) => void;
      nudgeLauncher?: (delta: { x: number; y: number }) => void;
      getLauncherState?: () => Promise<LauncherState | null>;
      onLauncherState?: (callback: (state: LauncherState) => void) => () => void;
      getHaloLayout?: () => Promise<HaloLayout | null>;
      onHaloLayout?: (callback: (layout: HaloLayout | null) => void) => () => void;
      haloReady?: (seq: number) => void;
      haloAction?: (action: "dashboard" | "echo" | "record" | "agents" | "details" | "stop" | "close" | "microphone-settings") => void;
      haloSize?: (height: number) => void;
      getCompanionState?: () => Promise<{ open: boolean; docked?: boolean; pinned: boolean; shortcutAvailable?: boolean } | null>;
      setCompanionVisible?: (visible: boolean) => Promise<{ open: boolean; pinned: boolean; shortcutAvailable?: boolean } | null>;
      onCompanionState?: (callback: (state: { open: boolean; docked?: boolean; pinned: boolean }) => void) => () => void;
      watchCursor?: (callback: (point: { x: number; y: number }) => void) => () => void;
      /** "Hey Echo" (ADR 0137). */
      getWakeState?: () => Promise<WakeView | null>;
      onWakeState?: (callback: (state: WakeView) => void) => () => void;
      setWake?: (choice: { enabled: boolean; battery?: "listen" | "pause" }) => Promise<WakeView | null>;
      controlWake?: (action: "pause" | "resume" | "off") => void;
      reportMicrophone?: (on: boolean) => void;
      getWakeSession?: () => Promise<{ id: number; text: string | null } | null>;
      onWake?: (callback: (event: { type: "start"; id: number } | { type: "question"; id: number; text: string }) => void) => () => void;
      wakeDone?: (id: number, restore: boolean) => void;
      wakeListenerConfig?: () => Promise<{ battery: boolean } | null>;
      onWakeListenerConfig?: (callback: (config: { battery: boolean }) => void) => () => void;
      reportWakeListener?: (report: WakeReport) => void;
      /** The running job's progress record, which the app reads directly. */
      activity?: () => Promise<{ command: string; phase?: string; processed?: number; total?: number; unit?: string } | null>;
      /** A reminder rang (ADR 0158): a native notification while the dashboard is not in front. */
      notifyReminder?: (alert: { id: string; title: string; body: string }) => void;
      /** The user clicked a reminder's notification: open it on the Reminders page. */
      onReminderOpen?: (callback: (id: string) => void) => () => void;
    };
  }
}

/** Whether this page runs in the desktop app: false on the prerendered page. */
export function useIsElectron(): boolean {
  return useSyncExternalStore(() => () => {}, () => !!window.electronAPI?.isElectron, () => false);
}
