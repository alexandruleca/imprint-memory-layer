"use client";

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
import { EchoMenu } from "@/components/nav/echo-menu";
import { GearMenu } from "@/components/nav/gear-menu";
import { MainNav } from "@/components/nav/main-nav";
import { TrafficLights } from "@/components/nav/traffic-lights";
import { useRememberPage } from "@/components/nav/use-nav";
import { useAgentsWindow } from "@/lib/agents-window";
import { useIsElectron } from "@/lib/electron";

/** The top row, above every page (ADR 0441): Home and the tabs, then Echo, the
 * app-wide controls and the gear. In the frameless desktop window its empty
 * space is a drag handle (globals.css). The handle is an empty element, not
 * the bar itself: app-region is inherited, so a draggable bar would also make
 * its controls draggable. It keeps a width to grab however full the row is:
 * Artifacts has no second row to move the window by. The Agents window shows one page, so it has the
 * controls without the navigation (ADR 0232). A phone has the controls as
 * icons; should a recording still not fit beside them, the row scrolls. */
export function TopBar() {
  const isElectron = useIsElectron();
  const agentsWindow = useAgentsWindow();
  useRememberPage();
  return (
    <header className="flex h-12 shrink-0 items-center gap-0.5 border-b border-border bg-card px-1 max-sm:overflow-x-auto max-sm:[scrollbar-width:none] sm:px-2 md:px-3 lg:gap-1 xl:gap-2">
      {isElectron && <TrafficLights closeTitle={agentsWindow ? "Close the Agents window" : "Hide window (keep Istaryo running)"} />}
      {!agentsWindow && <div data-nav="main" className="contents"><MainNav /></div>}
      {isElectron ? <div data-drag-handle className="app-drag h-full min-w-11 flex-1" /> : <div className="min-w-0 flex-1" />}
      <PersonActingNotice />
      <RecordingIndicator />
      <WakeIndicator />
      <ActivityIndicator />
      <VoiceSetupIndicator />
      <UpdateButton />
      {!agentsWindow && <div data-nav="echo" className="contents"><EchoMenu /></div>}
      <CompanionToggle />
      <ModeSwitch />
      <HelpMenu />
      <ThemeToggle />
      <WorkspaceSwitcher />
      {!agentsWindow && <div data-nav="gear" className="contents"><GearMenu /></div>}
    </header>
  );
}
