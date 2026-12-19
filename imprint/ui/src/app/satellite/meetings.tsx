import { useEffect, useState } from "react";
import Markdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { Mic, Square } from "lucide-react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Back, change, hint, panel, Row, Save, useLocal } from "./local";

type Recording = {
  id: string; title: string; status: string; started_at: number; duration: number; error: string;
  audio_bytes: number; transcript: boolean; speakers: string[]; transcriber: string; takes_recordings: boolean;
};
type Device = { fingerprint: string; name: string };
type Detail = Recording & { parts: { speaker: string; start: number; text: string }[]; text: string };

function clock(seconds: number) {
  const s = Math.max(0, Math.floor(seconds || 0));
  const h = Math.floor(s / 3600), m = Math.floor(s % 3600 / 60), rest = String(s % 60).padStart(2, "0");
  return h ? `${h}:${String(m).padStart(2, "0")}:${rest}` : `${m}:${rest}`;
}

/** Where a recording stands; a laptop that does not take recordings never answers (ADR 0512). */
function standing(r: Recording) {
  if (r.status === "recording") return "Recording";
  if (r.status === "ready") return r.speakers.length ? `Transcribed · ${r.speakers.join(", ")}` : "Transcribed";
  if (r.status === "failed") return "Transcription failed" + (r.error ? `: ${r.error}` : "");
  if (!r.transcriber) return "Waiting for a paired laptop that syncs recordings";
  return r.takes_recordings ? `Waiting for ${r.transcriber} to transcribe it`
    : `${r.transcriber} does not sync recordings: turn it on there in Devices and sync`;
}

/** The host answers "" when it acted, or what stopped it. */
function native(message: string, payload = "") {
  const reply = window.prompt(message, payload);
  if (reply === null) throw Error("Canceled.");
  if (reply) throw Error(reply);
}

function Recorder({ active, refresh }: { active?: Recording; refresh: () => void }) {
  const [now, setNow] = useState(() => Date.now() / 1000);
  useEffect(() => {
    if (!active) return;
    const timer = setInterval(() => setNow(Date.now() / 1000), 1000);
    return () => clearInterval(timer);
  }, [active]);
  const ask = (message: string, payload?: string) => {
    try { native(message, payload); setTimeout(refresh, 1500); return true; }
    catch (error) { toast.error((error as Error).message); return false; }
  };
  if (active) return <section className={panel}>
    <strong>{active.title}</strong>
    <p role="status">Recording · {clock(now - active.started_at)}</p>
    <p className={hint}>It keeps recording with the screen off. Stop it here or in the notification.</p>
    <Button className="h-12" variant="destructive" onClick={() => ask("stop-recording")}><Square />Stop recording</Button>
  </section>;
  return <section className={panel}>
    <form className="grid gap-3" onSubmit={e => {
      e.preventDefault();
      const form = e.currentTarget, fields = new FormData(form);
      if (ask("record", JSON.stringify({ title: String(fields.get("title") || ""), consent: fields.get("consent") === "on" })))
        form.reset();
    }}>
      <Input name="title" aria-label="Meeting title" placeholder="Meeting title" autoComplete="off" />
      <label className="flex items-start gap-2">
        <input type="checkbox" name="consent" required className="mt-0.5 size-4 shrink-0" />
        Everyone in the room knows this meeting is being recorded.
      </label>
      <Button className="h-12" type="submit"><Mic />Record</Button>
    </form>
    <p className={hint}>The phone records the room with its microphone, also with the screen off.
      A paired laptop transcribes it and tells the voices apart.</p>
    <p className={hint}>Android does not let apps record calls held in other apps, such as the phone, Meet, Zoom or
      Teams. Record those calls on your laptop.</p>
  </section>;
}

function Transcript({ id, devices, close }: { id: string; devices: Device[]; close: () => void }) {
  const { data, notice, reload } = useLocal<Detail>("recording", { id }, "sync");
  const waiting = data && data.status === "stopped" && !data.transcript;
  return <>
    <Back close={close} />
    {notice}
    {data && <>
      <h2 className="font-semibold">{data.title}</h2>
      <p className={hint}>{new Date(data.started_at * 1000).toLocaleString()} · {clock(data.duration)}</p>
      <p role="status">{standing(data)}</p>
      {waiting && devices.length > 0 && <Save label="Transcribe there" done={reload}
        submit={fields => change("transcriber", { id, fingerprint: fields.fingerprint })}>
        <select name="fingerprint" aria-label="Transcribe on" className="h-11 min-w-0 rounded-lg border bg-card px-2">
          {devices.map(device => <option key={device.fingerprint} value={device.fingerprint}>{device.name}</option>)}
        </select>
      </Save>}
      {data.parts.length > 0 && <div className={panel}>
        {data.parts.map((part, i) => <p key={i}>
          <span className={hint}>{clock(part.start)} </span><strong>{part.speaker}:</strong> {part.text}
        </p>)}
      </div>}
      {!data.parts.length && data.text && <div className={panel}><Markdown remarkPlugins={[remarkGfm]}>{data.text}</Markdown></div>}
    </>}
  </>;
}

export function Recordings() {
  const [id, setId] = useState("");
  const { data, notice, reload } = useLocal<{ recordings: Recording[]; devices: Device[] }>("recordings", {}, 2000);
  if (id) return <Transcript id={id} devices={data?.devices || []} close={() => setId("")} />;
  const active = data?.recordings.find(r => r.status === "recording");
  return <>
    {data && <Recorder active={active} refresh={reload} />}
    {notice}
    {data?.recordings.filter(r => r !== active).map(r => <Row key={r.id} title={r.title} detail={standing(r)}
      meta={new Date(r.started_at * 1000).toLocaleString() + " · " + clock(r.duration)} open={() => setId(r.id)} />)}
  </>;
}

type Alert = { entry: string; kind: string; title: string; message: string; when: string; late: boolean };
type Upcoming = { id: string; kind: string; title: string; message: string; when: string; repeat: string };

export function Reminders() {
  const { data, notice, reload } = useLocal<{ alerts: Alert[]; upcoming: Upcoming[] }>("reminders", {}, 5000);
  const act = async (id: string, action: string) => {
    try { await change("reminder", { id, action }); reload(); }
    catch (error) { toast.error((error as Error).message); }
  };
  return <>
    <p className={hint}>Reminders and timers from your paired devices ring here at their time, also offline.
      Done or snoozed here reaches them at the next exchange.</p>
    {notice}
    {data?.alerts.map(alert => <article key={alert.entry} className={panel}>
      <span className={hint}>{alert.late ? "Was due " : "Due "}{alert.when}</span>
      <strong>{alert.title}</strong>
      {alert.message && <p>{alert.message}</p>}
      <div className="flex gap-2">
        <Button className="h-11 flex-1" onClick={() => act(alert.entry, "done")}>Done</Button>
        {(alert.kind === "reminder" || alert.kind === "timer") &&
          <Button className="h-11 flex-1" variant="outline" onClick={() => act(alert.entry, "snooze")}>Snooze 10 min</Button>}
      </div>
    </article>)}
    {data && <h2 className="font-semibold">Coming up</h2>}
    {data?.upcoming.length === 0 && <p>No reminders coming up.</p>}
    {data?.upcoming.map(entry => <article key={entry.id} className={panel + " gap-1"}>
      <span className={hint}>{entry.when}{entry.repeat ? " · " + entry.repeat : ""}</span>
      <strong>{entry.title}</strong>
      {entry.message && <span className="text-muted-foreground">{entry.message}</span>}
    </article>)}
  </>;
}
