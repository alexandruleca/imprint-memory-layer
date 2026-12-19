import type { Metadata } from "next";
import localFont from "next/font/local";
import "./globals.css";
import { DashboardShell } from "@/components/dashboard-shell";
import { Heartbeat } from "@/components/heartbeat";
import { JobToasts } from "@/components/job-toasts";
import { ReminderAlerts } from "@/components/reminder-alerts";
import { BoardAlerts } from "@/components/board-alerts";
import { SearchFirstAlerts } from "@/components/agents/search-first";
import { RecorderBridge } from "@/components/recorder-bridge";
import { RootApprovalDialog } from "@/components/root-approval-dialog";
import { HostedStartRequests } from "@/components/agents/hosted-start-requests";
import { Toaster } from "@/components/ui/sonner";
import { TooltipProvider } from "@/components/ui/tooltip";
import { Tours } from "@/components/tour/tours";

const inter = localFont({
  src: "./fonts/Inter-Variable.ttf",
  variable: "--font-inter",
  weight: "100 900",
  display: "swap",
});

// Applies the stored theme (lib/theme.ts) while the HTML is parsed, before
// the first paint, so a dark dashboard never flashes light. It applies again
// when another window changes the choice or the system's setting changes, so
// pages without the theme menu (the orb, its ring, Echo) follow as well.
const THEME_SCRIPT = `(function(){function a(){try{var c=localStorage.getItem("imprint.theme");if(c!=="light"&&c!=="dark")c="system";var d=c==="dark"||(c==="system"&&matchMedia("(prefers-color-scheme: dark)").matches);var r=document.documentElement;r.classList.toggle("dark",d);r.style.colorScheme=d?"dark":"light";r.dataset.themeChoice=c}catch(e){}}a();try{addEventListener("storage",function(e){if(e.key==="imprint.theme")a()});matchMedia("(prefers-color-scheme: dark)").addEventListener("change",a)}catch(e){}})()`;

// Moves the person-acting secret (ADR 0320) out of the address's fragment
// while the HTML is parsed, before Next.js reads the address: a replaceState
// made after that is undone when the router hydrates. lib/api.ts takes the
// value from `window.__imprintDashboard`. Every other part of the fragment,
// such as a tab (#board), stays exactly as written.
const DASHBOARD_SCRIPT = `(function(){try{var h=location.hash.slice(1).split("&"),f=h.filter(function(p){return p.indexOf("dashboard=")===0})[0];if(f===undefined)return;window.__imprintDashboard=new URLSearchParams(f).get("dashboard")||"";var r=h.filter(function(p){return p!==f}).join("&");history.replaceState(history.state,"",location.pathname+location.search+(r?"#"+r:""))}catch(e){}})()`;

// Marks the desktop app's Agents window (ADR 0232) while the HTML is parsed:
// the prerendered page has the dashboard's navigation, which globals.css then
// hides until React has left it out. The window's session storage keeps the
// mark for a reload on a page whose address no longer says it; a browser tab
// goes by its address alone.
const WINDOW_SCRIPT = `(function(){var k="imprint.window",a=new URLSearchParams(location.search).get("window")==="agents";try{if(a)sessionStorage.setItem(k,"agents");else a=!!window.electronAPI&&sessionStorage.getItem(k)==="agents"}catch(e){}if(a)document.documentElement.dataset.window="agents"})()`;

export const metadata: Metadata = {
  title: "Istaryo",
  description: "AI memory dashboard",
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="en" className={`${inter.variable} h-full`} suppressHydrationWarning>
      <head>
        <script dangerouslySetInnerHTML={{ __html: THEME_SCRIPT }} />
        <script dangerouslySetInnerHTML={{ __html: DASHBOARD_SCRIPT }} />
        <script dangerouslySetInnerHTML={{ __html: WINDOW_SCRIPT }} />
      </head>
      <body className="h-full bg-background text-foreground flex">
        <TooltipProvider>
          <DashboardShell overlays={<><Heartbeat /><RootApprovalDialog /><HostedStartRequests /><JobToasts /><ReminderAlerts /><BoardAlerts /><SearchFirstAlerts /><RecorderBridge /><Tours /><Toaster /></>}>{children}</DashboardShell>
        </TooltipProvider>
      </body>
    </html>
  );
}
