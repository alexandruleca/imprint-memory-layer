"use client";

import { useEffect, useId, useRef, useState, type ReactNode } from "react";
import { Bot, ChevronRight, CircleAlert, Send, User } from "lucide-react";
import { toast } from "sonner";
import { Markdown } from "@/components/markdown";
import { Spinner } from "@/components/loaders";
import { Timestamp } from "@/components/timestamp";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { SheetDescription, SheetHeader, SheetTitle } from "@/components/ui/sheet";
import { Textarea } from "@/components/ui/textarea";
import {
  ApiError, getConversation, getRemoteConversation, sendAgentMessage,
  type AgentMessage, type ConversationEntry, type LiveAgent,
} from "@/lib/api";
import { cn } from "@/lib/utils";
import { clientName, isHosted, messageState } from "./format";
import { PromptAnswer } from "./prompt-answer";
import { StopDialog } from "./stop-dialog";

/** How often an open panel asks for what was written since. */
const POLL_MS = 2500;

/** A linked device whose agent's trail this panel reads over the live link (ADR 0251). */
export type RemoteDevice = { fingerprint: string; name: string; refusal?: string };

export type Row =
  | { type: "entry"; at: number; entry: ConversationEntry; result?: ConversationEntry }
  | { type: "message"; at: number; message: AgentMessage };

/** The conversation's entries and the person's messages, in time order; each
 * tool call carries its result, and results are not shown on their own. An
 * entry without a time (most of Cursor's, ADR 0276) takes the one before it,
 * and no entry sorts before an earlier one: Cursor's prompt times are only
 * to the minute. */
export function rows(entries: ConversationEntry[], messages: AgentMessage[], answers: ConversationEntry[] = []): Row[] {
  const results = new Map(entries.filter((e) => e.kind === "result" && e.call).map((e) => [e.call!, e]));
  const shown: Row[] = [];
  let last = 0;
  for (const entry of entries) {
    if (entry.kind === "result") continue;
    last = Math.max(last, entry.at ?? 0);
    shown.push({ type: "entry", at: last, entry, result: entry.kind === "tool" && entry.call ? results.get(entry.call) : undefined });
  }
  for (const message of messages) shown.push({ type: "message", at: message.sent_at, message });
  for (const entry of answers) shown.push({ type: "entry", at: entry.at ?? 0, entry });
  // Stable: entries keep their order; a message goes after what was written before it was sent.
  return shown.map((row, i) => ({ row, i })).sort((a, b) => a.row.at - b.row.at || a.i - b.i).map(({ row }) => row);
}

/** A poll's entries merged into those the panel shows. One it already has is
 * replaced where it stands: a hosted record rewrites a reply while it is
 * written, and a tool call when it ends, under the same id (ADR 0278). Hosted
 * entries carry their order `n` and stay in it, since a page split by version
 * can bring an earlier entry after a later one; a transcript's polls only add
 * lines after those already read. */
export function merged(current: ConversationEntry[], found: ConversationEntry[]): ConversationEntry[] {
  if (!found.length) return current;
  const where = new Map(current.map((e, i) => [e.id, i]));
  const shown = [...current];
  for (const entry of found) {
    const i = where.get(entry.id);
    if (i === undefined) {
      where.set(entry.id, shown.length);
      shown.push(entry);
    } else {
      shown[i] = entry;
    }
  }
  return shown.every((e) => typeof e.n === "number") ? shown.sort((a, b) => a.n! - b.n!) : shown;
}

/** One agent's whole conversation, read from its transcript while this panel
 * is open, with the person's messages and how far each got (ADR 0244). A remote
 * agent's trail is read on its own device over the live link (ADR 0251). */
export function ConversationPanel({ agent, now, remote, remoteControl, onChanged }: {
  agent: LiveAgent; now: Date; remote?: RemoteDevice; remoteControl?: ReactNode; onChanged?: () => void;
}) {
  const [entries, setEntries] = useState<ConversationEntry[]>([]);
  const [messages, setMessages] = useState<AgentMessage[]>(agent.messages ?? []);
  const [answers, setAnswers] = useState<ConversationEntry[]>([]);
  const [stopping, setStopping] = useState(false);
  const [messagesLeftOut, setMessagesLeftOut] = useState(0);
  const [loaded, setLoaded] = useState(false);
  const [transcript, setTranscript] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [offline, setOffline] = useState(false);
  const [earlier, setEarlier] = useState<{ start: number; more: boolean }>({ start: 0, more: false });
  const [loadingEarlier, setLoadingEarlier] = useState(false);
  const next = useRef<number | null>(null);
  const conversation = useRef<string | undefined>(undefined);
  const scroller = useRef<HTMLDivElement>(null);
  const pinned = useRef(true);
  const fingerprint = remote?.fingerprint;
  const refusal = remote && (offline ? `${remote.name} is offline` : remote.refusal);
  // A message goes to a session's Imprint server, which here serves other open conversations as well.
  const notAddressed = agent.served_by
    ? `${clientName(agent.client)} has one connection to Istaryo for every conversation in this folder, and more than one is open, so a message could reach another one.`
    : undefined;
  const name = agent.name || clientName(agent.client);

  useEffect(() => {
    let alive = true;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const add = (found: ConversationEntry[]) => setEntries((current) => merged(current, found));
    const read = (at: { after?: number }) => fingerprint
      ? getRemoteConversation(fingerprint, agent.id, at) : getConversation(agent.id, at);
    async function poll() {
      try {
        let part = await read(next.current === null ? {} : { after: next.current });
        if (!alive) return;
        if (next.current !== null && part.conversation !== conversation.current) {
          // The session went on with another conversation (Grok's /new): the panel starts over with it.
          next.current = null;
          setEntries([]);
          part = await read({});
          if (!alive) return;
        }
        conversation.current = part.conversation;
        if (next.current === null) setEarlier({ start: part.start, more: part.more_before });
        next.current = part.next;
        setTranscript(part.transcript);
        setMessages(part.messages);
        setAnswers((current) => merged(current, part.remote_actions ?? []));
        setMessagesLeftOut(part.messages_left_out ?? 0);
        add(part.entries);
        setLoaded(true);
        setOffline(false);
        setError(null);
      } catch (e) {
        if (!alive) return;
        if (e instanceof ApiError && e.body.offline) {
          setOffline(true);
          setError(null);
        } else {
          setError(e instanceof Error ? e.message : String(e));
        }
      }
      if (alive) timer = setTimeout(poll, POLL_MS);
    }
    void poll();
    return () => { alive = false; if (timer) clearTimeout(timer); };
  }, [agent.id, fingerprint]);

  // Stay at the bottom while the reader is there; leave them where they scrolled to otherwise.
  useEffect(() => {
    const box = scroller.current;
    if (box && pinned.current) box.scrollTop = box.scrollHeight;
  }, [entries, messages]);

  async function loadEarlier() {
    setLoadingEarlier(true);
    try {
      const part = remote
        ? await getRemoteConversation(remote.fingerprint, agent.id, { before: earlier.start })
        : await getConversation(agent.id, { before: earlier.start });
      if (part.conversation !== conversation.current) return; // the next poll starts over
      setEntries((current) => {
        const known = new Set(current.map((e) => e.id));
        return [...part.entries.filter((e) => !known.has(e.id)), ...current];
      });
      setEarlier({ start: part.start, more: part.more_before });
      setOffline(false);
    } catch (e) {
      if (e instanceof ApiError && e.body.offline) {
        setOffline(true);
      } else {
        toast.error("Could not load earlier", { description: e instanceof Error ? e.message : String(e) });
      }
    } finally {
      setLoadingEarlier(false);
    }
  }

  return (
    <>
      <SheetHeader className="gap-1 border-b border-border pr-12">
        <SheetTitle>{name}</SheetTitle>
        <SheetDescription className="text-xs">
          {clientName(agent.client)}{agent.task ? ` · ${agent.task.id} ${agent.task.title}` : ""}.
          {remote
            ? ` Read from ${isHosted(agent) ? "Istaryo's session record" : "its transcript"} on ${remote.name} while this is open; thinking is left out and secrets are redacted there.`
            : " Read from its transcript on this device while this is open; thinking is left out and secrets are redacted."}
        </SheetDescription>
        {remoteControl}
        {remote && agent.dispatched && (
          <Button size="xs" variant="outline" className="self-start" disabled={!!refusal}
            focusableWhenDisabled title={refusal} onClick={() => setStopping(true)}>Stop</Button>
        )}
      </SheetHeader>
      <div ref={scroller} className="flex min-h-0 flex-1 flex-col gap-3 overflow-y-auto p-4" aria-label={`Conversation with ${name}`}
        role="log" onScroll={(e) => {
          const box = e.currentTarget;
          pinned.current = box.scrollHeight - box.scrollTop - box.clientHeight < 80;
        }}>
        {offline && remote && (
          <Alert><AlertDescription>{remote.name} is offline. What was already loaded stays.</AlertDescription></Alert>
        )}
        {error && <Alert variant="destructive"><AlertDescription>{error}</AlertDescription></Alert>}
        {!loaded && !error && !offline && <div className="flex justify-center py-8"><Spinner /></div>}
        {loaded && !transcript && (
          <p className="text-sm text-muted-foreground">Its transcript is not found yet, so only your messages show.</p>
        )}
        {earlier.more && (
          <Button variant="ghost" size="sm" className="self-center text-muted-foreground" disabled={loadingEarlier} onClick={() => void loadEarlier()}>
            Load earlier
          </Button>
        )}
        {remote && messagesLeftOut > 0 && (
          <p className="self-center text-center text-xs text-muted-foreground">
            {messagesLeftOut === 1 ? "Your oldest message to it is" : `Your ${messagesLeftOut} oldest messages to it are`} not
            shown: too much to send over the live link. {remote.name} shows them all.
          </p>
        )}
        {rows(entries, messages, answers).map((row) => row.type === "message"
          ? <MessageRow key={`m-${row.message.id}`} message={row.message} now={now} />
          : <EntryRow key={row.entry.id} entry={row.entry} result={row.result} client={clientName(agent.client)} now={now} />)}
      </div>
      {agent.prompts && agent.prompts.length > 0 && (
        <section className="grid gap-2 border-t border-rose-500/40 bg-rose-500/5 p-3" aria-label="It asks you">
          <p className="text-xs font-medium text-rose-800 dark:text-rose-200">
            {agent.prompts[0].kind === "question" ? "It asks you to choose" : "It asks your permission"}
          </p>
          {refusal && !agent.prompts.some((p) => p.hosted)
            ? <Button size="xs" variant="outline" disabled focusableWhenDisabled title={refusal}>Answer</Button>
            : agent.prompts.map((p) => <PromptAnswer key={p.id} prompt={p} onAnswered={onChanged} refusal={refusal}
              remote={fingerprint ? { fingerprint, agent: agent.id } : undefined} />)}
        </section>
      )}
      <Composer agent={agent} name={name} fingerprint={fingerprint} refusal={refusal ?? notAddressed}
        onSent={(message) => { pinned.current = true; setMessages((m) => [...m, message]); onChanged?.(); }} />
      {remote && agent.dispatched && !refusal && <StopDialog agent={agent} remote={remote} name={name}
        open={stopping} onOpenChange={setStopping} onChanged={() => onChanged?.()} />}
    </>
  );
}

function When({ at, now }: { at: number | null; now: Date }) {
  return at ? <Timestamp seconds={at} now={now} className="text-[11px] text-muted-foreground" /> : null;
}

export function EntryRow({ entry, result, client, now }: { entry: ConversationEntry; result?: ConversationEntry; client: string; now: Date }) {
  if (entry.kind === "permission") {
    // The person's answer to a hosted session's permission request (ADR 0278).
    return (
      <p className={cn("flex min-w-0 items-center gap-1.5 text-[11px] text-muted-foreground",
        entry.decision === "rejected" && "text-amber-700 dark:text-amber-300")}>
        <span className="shrink-0">{entry.text}</span>
        {entry.detail && <span className="min-w-0 truncate font-mono">{entry.detail}</span>}
        <span className="ml-auto shrink-0"><When at={entry.at} now={now} /></span>
      </p>
    );
  }
  if (entry.kind === "notice") {
    return (
      <p role={entry.error ? "alert" : undefined} className={cn("flex items-start gap-1.5 rounded-lg bg-muted/60 px-2.5 py-1.5 text-xs",
        entry.error && "bg-destructive/10 text-destructive")}>
        {entry.error && <CircleAlert className="mt-0.5 size-3 shrink-0" aria-hidden />}
        <span className="min-w-0 break-words whitespace-pre-wrap">{entry.text}</span>
      </p>
    );
  }
  if (entry.kind === "turn") {
    // The end of a turn, between one prompt's work and the next (ADRs 0276, 0278).
    const said = entry.status === "cancelled" ? "Turn stopped" : entry.error ? `Turn ended: ${entry.status}` : "Turn ended";
    return (
      <div role="separator" aria-label={said}
        className={cn("flex items-center gap-2 text-[11px] text-muted-foreground", entry.error && "text-destructive")}>
        <span className="h-px flex-1 bg-border" aria-hidden />
        <span className="flex shrink-0 items-center gap-1">
          {entry.error && <CircleAlert className="size-3" aria-hidden />}{said} <When at={entry.at} now={now} />
        </span>
        <span className="h-px flex-1 bg-border" aria-hidden />
      </div>
    );
  }
  if (entry.kind === "prompt") {
    return (
      <article className="ml-6 grid gap-1 self-end rounded-xl bg-primary/10 px-3 py-2 sm:ml-16" aria-label="Prompt">
        <p className="flex items-center gap-1.5 text-[11px] font-medium text-muted-foreground"><User className="size-3" aria-hidden /> Prompt <When at={entry.at} now={now} /></p>
        <p className="text-sm break-words whitespace-pre-wrap">{entry.text}</p>
      </article>
    );
  }
  if (entry.kind === "reply") {
    return (
      <article className="mr-6 grid gap-1 sm:mr-16" aria-label="Reply">
        <p className="flex items-center gap-1.5 text-[11px] font-medium text-muted-foreground">
          <Bot className="size-3" aria-hidden /> Reply <When at={entry.at} now={now} />
          {entry.open && <span className="animate-pulse text-emerald-700 dark:text-emerald-300">writing</span>}
        </p>
        <Markdown text={entry.text ?? ""} className="text-sm break-words" />
      </article>
    );
  }
  if (entry.kind === "context") {
    return (
      <Folded label={entry.origin === "peer" ? "A message delivered to its inbox" : "Context its client added"} now={now} at={entry.at}>
        <pre className="text-xs break-words whitespace-pre-wrap">{entry.text}</pre>
      </Folded>
    );
  }
  return (
    <Folded label={entry.label ?? entry.tool ?? "Tool"} detail={entry.detail} now={now} at={entry.at}
      state={entry.no_result ? undefined : result ? (result.error ? "error" : "done") : "running"}>
      {entry.input && <><p className="text-[11px] font-medium text-muted-foreground">{entry.tool}</p>
        <pre className="text-xs break-words whitespace-pre-wrap">{entry.input}</pre></>}
      {result?.text && <><p className="mt-2 text-[11px] font-medium text-muted-foreground">Result</p>
        <pre className="text-xs break-words whitespace-pre-wrap">{result.text}</pre></>}
      {entry.no_result && <p className="mt-2 text-[11px] text-muted-foreground">{client} records no tool results.</p>}
    </Folded>
  );
}

/** A tool call or added context, one line until opened. */
function Folded({ label, detail, state, now, at, children }: {
  label: string; detail?: string; state?: "running" | "done" | "error"; now: Date; at: number | null; children: React.ReactNode;
}) {
  const [open, setOpen] = useState(false);
  const id = useId();
  return (
    <div className="rounded-lg border border-border bg-muted/40 text-xs">
      <button type="button" aria-expanded={open} aria-controls={id} onClick={() => setOpen(!open)}
        className="flex w-full min-w-0 items-center gap-1.5 px-2.5 py-1.5 text-left outline-none focus-visible:ring-2 focus-visible:ring-ring/50">
        <ChevronRight className={cn("size-3 shrink-0 transition-transform", open && "rotate-90")} aria-hidden />
        <span className="shrink-0 font-medium">{label}</span>
        {detail && <span className="min-w-0 truncate font-mono text-muted-foreground">{detail}</span>}
        <span className="ml-auto flex shrink-0 items-center gap-1.5 pl-2">
          {state === "error" && <CircleAlert className="size-3 text-destructive" aria-label="Failed" />}
          {state === "running" && <span className="text-amber-700 dark:text-amber-300">running</span>}
          <When at={at} now={now} />
        </span>
      </button>
      {open && <div id={id} className="max-h-80 overflow-y-auto border-t border-border px-2.5 py-2">{children}</div>}
    </div>
  );
}

function MessageRow({ message, now }: { message: AgentMessage; now: Date }) {
  const warn = message.state === "held" || message.state === "refused" || message.state === "failed";
  return (
    <article className="ml-6 grid gap-1 self-end rounded-xl border border-primary/30 bg-card px-3 py-2 sm:ml-16" aria-label="Your message">
      <p className="flex items-center gap-1.5 text-[11px] font-medium text-muted-foreground">
        <Send className="size-3" aria-hidden /> You, from the dashboard <When at={message.sent_at} now={now} />
      </p>
      <p className="text-sm break-words whitespace-pre-wrap">{message.text}</p>
      <p className={cn("text-[11px] text-muted-foreground", warn && "text-amber-700 dark:text-amber-300")} data-testid="message-state">
        {messageState(message)}{message.seen_at ? " · seen" : ""}{message.task ? ` · also on ${message.task}` : ""}
      </p>
    </article>
  );
}

function Composer({ agent, name, fingerprint, refusal, onSent }: {
  agent: LiveAgent; name: string; fingerprint?: string; refusal?: string; onSent: (message: AgentMessage) => void;
}) {
  const id = useId();
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  async function send() {
    if (refusal || !text.trim() || busy) return;
    setBusy(true);
    try {
      const { message } = await sendAgentMessage(agent.id, text, fingerprint);
      onSent(message);
      setText("");
    } catch (e) {
      toast.error("Not sent", { description: e instanceof Error ? e.message : String(e) });
    } finally {
      setBusy(false);
    }
  }
  return (
    <form className="grid gap-2 border-t border-border p-3" onSubmit={(e) => { e.preventDefault(); void send(); }}>
      <label htmlFor={id} className="sr-only">Message to {name}</label>
      <Textarea id={id} value={text} onChange={(e) => setText(e.target.value)} rows={2} maxLength={4000}
        placeholder={`Message ${name}`} disabled={!!refusal}
        onKeyDown={(e) => { if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) { e.preventDefault(); void send(); } }} />
      <div className="flex items-center gap-2">
        <p className="text-[11px] text-muted-foreground">
          {refusal ?? (agent.hosted ? "It receives the message after its current turn. Ctrl+Enter sends."
            : "It hears it after its next tool call. Ctrl+Enter sends.")}
        </p>
        <Button type="submit" size="sm" className="ml-auto" disabled={!!refusal || busy || !text.trim()}>
          <Send aria-hidden /> Send
        </Button>
      </div>
    </form>
  );
}
