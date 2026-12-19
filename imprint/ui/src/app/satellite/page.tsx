"use client";

import { useState } from "react";
import { Ellipsis, Inbox, Layers, ListTodo, NotebookPen, Radio, RefreshCw, ScanQrCode, Smartphone } from "lucide-react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Toaster } from "@/components/ui/sonner";
import { Board, Live, Needs } from "./work";
import { Artifacts, Core, Notes, Skills } from "./library";
import { Recordings, Reminders } from "./meetings";
import { change, hint, LastExchange, panel, Row, Save, useLocal } from "./local";

type Pair = { name: string; workspace: string; last: number | null; error: string; active: boolean };
type Pairing = { stage?: string; session?: string; name?: string; fingerprint?: string; error?: string };
type Status = { pairs: Pair[]; pairing: Pairing };

function Connect({ pairs, refresh }: { pairs: Pair[]; refresh: () => void }) {
  return <>
    {pairs.map(pair => <article key={pair.name + pair.workspace} className={panel}>
      <strong>{pair.name} · {pair.workspace}</strong>
      <p>{pair.last ? "Last synced " + new Date(pair.last * 1000).toLocaleString() : "Waiting for first sync"}</p>
      {pair.error && <p role="alert">{pair.error}</p>}
    </article>)}
    <article className={panel}>
      <ScanQrCode className="size-9" />
      <h2 className="text-xl font-semibold tracking-tight">Pair with a laptop</h2>
      <p>Open Devices and sync on the laptop. Select both directions, enable automatic sync and show a code.</p>
      <Button className="h-12" onClick={() => window.prompt("scan", "")}>Scan QR code</Button>
      <details>
        <summary className="mb-3 cursor-pointer text-center">Enter a code instead</summary>
        <Save label="Connect" submit={fields => change("pair", fields)} done={refresh}>
          <Input name="code" type="password" autoComplete="off" placeholder="Share code" required aria-label="Share code" />
        </Save>
      </details>
    </article>
    <p className={hint}>You can keep working offline. Changes sync when both devices reconnect.</p>
  </>;
}

function PairProgress({ pairing, refresh }: { pairing: Pairing; refresh: () => void }) {
  if (pairing.error) return <p role="alert" className="text-sm text-destructive">{pairing.error}</p>;
  if (!pairing.stage || pairing.stage === "paired" || pairing.stage === "cancelled") return null;
  return <section className={panel}>
    {pairing.stage === "confirm" ? <>
      <h2 className="font-semibold">Pair with {pairing.name}?</h2>
      <code className="text-xs">{pairing.fingerprint}</code>
      <p>Check that this is your laptop. Both devices will share this phone’s Board, Notes, Artifacts, core memories, skills and personas.</p>
      <Save label="Pair and sync both ways" submit={() => change("confirm", { session: pairing.session })} done={refresh} />
    </> : <p role="status">{pairing.stage === "waiting" ? "Approve this phone on your laptop." : "Connecting…"}</p>}
    <Save label="Cancel pairing" submit={() => change("cancel")} done={refresh} />
  </section>;
}

const tabs = [
  ["Board", ListTodo], ["Needs you", Inbox], ["Live", Radio], ["Notes", NotebookPen], ["More", Ellipsis],
] as const;
const library = ["Recordings", "Reminders", "Artifacts", "Core memories", "Skills and personas", "Devices"] as const;
type Page = typeof tabs[number][0] | typeof library[number];

export default function Satellite() {
  const [selected, select] = useState<Page>();
  const { data, notice, reload } = useLocal<Status>("status", {}, 2000);
  const pairs = data?.pairs || [];
  const page = selected || (pairs.length ? "Board" : "Devices");
  const spinning = pairs.some(p => p.active);
  const status = !pairs.length ? "Pair a device" : spinning ? "Syncing" :
    pairs.some(p => p.error) ? "Check sync" : pairs[0].name;
  return <div className="mx-auto flex h-full max-w-xl flex-col bg-background wrap-anywhere">
    <header className="flex items-center justify-between gap-3 border-b bg-card px-4 py-2">
      <div className="flex items-center gap-2 font-semibold tracking-tight"><Layers className="size-5" />Istaryo</div>
      <button className="ml-auto flex min-w-0 items-center gap-1 text-xs" onClick={() => select("Devices")}>
        <Smartphone className="size-4 shrink-0" /><span className="truncate">{status}</span>
      </button>
      <Button variant="ghost" aria-label="Sync now" className="size-11" onClick={async () => {
        try { await change("sync"); reload(); toast.success("Sync requested"); }
        catch (e) { toast.error(String(e)); }
      }}><RefreshCw className={spinning ? "animate-spin" : ""} /></Button>
    </header>
    <div key={page} className="min-h-0 flex-1 overflow-y-auto">
      <div className="grid min-w-0 grid-cols-1 gap-3 p-4 pb-8">
        <h1 className="mb-1 text-2xl font-semibold tracking-tight">{page}</h1>
        {notice}
        {data && <PairProgress pairing={data.pairing} refresh={reload} />}
        {page === "Devices" && data && <Connect pairs={pairs} refresh={reload} />}
        <LastExchange.Provider value={pairs.map(pair => pair.last).join(",")}>
          {page === "Board" && <Board />}
          {page === "Needs you" && <Needs />}
          {page === "Live" && <Live />}
          {page === "Notes" && <Notes />}
          {page === "More" && library.map(name => <Row key={name} title={name} open={() => select(name)} />)}
          {page === "Recordings" && <Recordings />}
          {page === "Reminders" && <Reminders />}
          {page === "Artifacts" && <Artifacts />}
          {page === "Core memories" && <Core />}
          {page === "Skills and personas" && <Skills />}
        </LastExchange.Provider>
      </div>
    </div>
    <nav aria-label="Satellite" className="grid grid-cols-5 border-t bg-card py-1">
      {tabs.map(([name, Icon]) => <button key={name} onClick={() => select(name)}
        aria-current={page === name || (name === "More" && library.some(p => p === page)) ? "page" : undefined}
        className="flex min-h-14 flex-col items-center justify-center gap-1 rounded-xl text-[11px] font-medium text-muted-foreground aria-current:bg-muted aria-current:text-foreground">
        <Icon className="size-5" />{name}
      </button>)}
    </nav>
    <Toaster />
  </div>;
}
