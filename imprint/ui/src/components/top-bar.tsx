"use client";

import { useSyncExternalStore } from "react";
import { UpdateButton } from "@/components/update-button";
import { WorkspaceSwitcher } from "@/components/workspace-switcher";
import { CompanionToggle } from "@/components/companion-toggle";
import { VoiceSetupIndicator } from "@/components/voice-setup";
import { ActivityIndicator } from "@/components/activity-indicator";
import { RecordingIndicator } from "@/components/recording-indicator";
import { WakeIndicator } from "@/components/wake-indicator";
import { ThemeToggle } from "@/components/theme-toggle";
import { ModeSwitch } from "@/components/mode-switch";
import { HelpMenu } from "@/components/help-menu";
import { PersonActingNotice } from "@/components/person-acting-notice";
import { TrafficLights } from "@/components/sidebar";
import { useAgentsWindow } from "@/lib/agents-window";

/** App-wide controls above every page. In the frameless desktop window the
 * bar's empty space is a drag handle (globals.css). The handle is an empty
 * element, not the bar itself: app-region is inherited, so a draggable bar
 * would also make its controls draggable. */
export function TopBar() {
  const isElectron = useSyncExternalStore(() => () => {}, () => !!window.electronAPI?.isElectron, () => false);
  // The Agents window has no sidebar, where the window's buttons live, so it shows them here (ADR 0232).
  const agentsWindow = useAgentsWindow();
  return (
    <header className="flex h-12 shrink-0 items-center gap-2 px-4 sm:px-6">
      {isElectron && agentsWindow && <TrafficLights closeTitle="Close the Agents window" className="mr-2" />}
      {/* The first header div must stay the drag handle in Electron (desktop.spec). */}
      {isElectron ? <div className="app-drag h-full min-w-0 flex-1" /> : <div className="min-w-0 flex-1" />}
      <PersonActingNotice />
      <RecordingIndicator />
      <WakeIndicator />
      <ActivityIndicator />
      <CompanionToggle />
      <VoiceSetupIndicator />
      <UpdateButton />
      <ModeSwitch />
      <HelpMenu />
      <ThemeToggle />
      <WorkspaceSwitcher />
    </header>
  );
}
