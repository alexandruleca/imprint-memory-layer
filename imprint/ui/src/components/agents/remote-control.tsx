"use client";

import { useEffect, useId, useRef, useState, type ReactNode } from "react";
import { toast } from "sonner";
import { Switch } from "@/components/ui/switch";
import { setRemoteControl, type LiveReport, type RemoteControl } from "@/lib/api";
import type { Cached } from "@/lib/use-cached";
import { ago } from "./board/format";

const TURNED_ON_BY = { person: "you", agent: "the agent", setting: "a setting" };

function RemoteControlSwitch({ control, now, busy, onChange }: {
  control: RemoteControl; now: Date; busy: boolean; onChange?: (on: boolean) => void;
}) {
  const description = useId();
  const { on, by, at } = control;
  const described = (on && !!by) || !onChange;
  return (
    <div className="grid gap-1 text-xs">
      <label className="flex w-fit items-center gap-2 font-medium">
        <Switch checked={on} disabled={busy || !onChange} onCheckedChange={onChange}
          aria-describedby={described ? description : undefined} />
        Remote control
      </label>
      {described && (
        <div id={description} className="text-muted-foreground tabular-nums">
          {on && by && <p>Turned on by {TURNED_ON_BY[by]}{at != null && `, ${ago(at, now)}`}</p>}
          {!onChange && <p>Istaryo needs the session&apos;s folder to change remote control.</p>}
        </div>
      )}
    </div>
  );
}

/** The card and either kind of conversation panel share the pending write and the answer from Live. */
export function useRemoteControls(live: Cached<LiveReport>, now: Date) {
  const [pending, setPending] = useState<string[]>([]);
  const latest = useRef(live);
  useEffect(() => { latest.current = live; });

  async function change(folder: string, id: string, on: boolean) {
    setPending((ids) => [...ids, id]);
    try {
      const { session } = await setRemoteControl(folder, id, on);
      // A poll can move an OpenCode conversation to another card while the request is in flight.
      const { data, mutate, refresh, refreshing } = latest.current;
      if (data?.agents) {
        const agents = data.agents.map((agent) => agent.remote_control?.id === session.id ? { ...agent, remote_control: session } : agent);
        mutate({ ...data, agents });
      }
      // Supersede a poll that started before the write so it cannot put the old state back.
      if (refreshing) void refresh();
    } catch (error) {
      toast.error("Could not change remote control", { description: error instanceof Error ? error.message : String(error) });
    } finally {
      setPending((ids) => ids.filter((other) => other !== id));
    }
  }

  const controls = new Map<string, ReactNode>();
  for (const { id, directory, remote_control: control } of live.data?.agents ?? []) {
    if (!control) continue;
    controls.set(id, <RemoteControlSwitch control={control} now={now} busy={pending.includes(control.id)}
      onChange={directory ? (on) => void change(directory, control.id, on) : undefined} />);
  }
  return controls;
}
