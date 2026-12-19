"use client";

import { useId, useState } from "react";
import { Check, CheckCheck, SquareTerminal, X } from "lucide-react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { answerAgentPrompt, type AgentPrompt, type PromptAnswer as Answer } from "@/lib/api";
import { cn } from "@/lib/utils";
import { clientName } from "./format";

/**
 * Answer a permission prompt or question Claude Code shows in its terminal,
 * from the dashboard (ADR 0249): Allow, Allow always (Claude Code's own
 * suggestion), Deny with an optional reason; a question's options, several
 * where it allows, or a typed answer. The terminal's dialog stays up: the
 * first answer, there or here, settles it.
 *
 * A Cursor CLI call (ADR 0277) waits a few seconds before Cursor asks in its
 * terminal: Deny refuses it here, with the reason the agent sees; Allow is
 * given in the terminal, whose prompt "Ask in the terminal now" brings up at once.
 *
 * A Codex request (ADR 0515) waits a few seconds before Codex asks in its
 * terminal, which cannot answer meanwhile: Allow or Deny here, nothing else;
 * once it closes, the terminal asks and Allow always stays there.
 *
 * A session Istaryo hosts (ADRs 0281, 0477) has no terminal: its request offers
 * its client's own choices, once, always and not. Cursor's always is labelled
 * with the allowlist entry it adds for every session; Grok's and OpenCode's
 * ends with the session. Its question takes only its options, or Skip.
 */
export function PromptAnswer({ prompt, onAnswered, className, quiet = false, remote, refusal }: {
  prompt: AgentPrompt; onAnswered?: () => void; className?: string;
  remote?: { fingerprint: string; agent: string };
  refusal?: string;
  /** No toast on success: where the answer shows in the conversation, above a message box a toast would cover on a phone. */
  quiet?: boolean;
}) {
  const [sending, setSending] = useState(false);
  const busy = sending || !!refusal;
  const [done, setDone] = useState(prompt.answered ?? false);
  const [denying, setDenying] = useState(false);
  const [reason, setReason] = useState("");
  const [chosen, setChosen] = useState<number[][]>(() => prompt.questions.map(() => []));
  const [typed, setTyped] = useState<string[]>(() => prompt.questions.map(() => ""));
  const reasonId = useId();
  const client = prompt.client ? clientName(prompt.client) : "Claude Code";
  const hosted = !!prompt.hosted;

  async function send(answer: Answer, said: string) {
    if (busy) return;
    setSending(true);
    try {
      const { state } = await answerAgentPrompt(prompt.id, answer, remote);
      setDone(true);
      if (!quiet) toast.success(said, { description: state === "delivered" ? `${client} has it.` : `${client} takes it within a moment.` });
      onAnswered?.();
    } catch (e) {
      toast.error("Not answered", { description: e instanceof Error ? e.message : String(e) });
    } finally {
      setSending(false);
    }
  }

  if (done || prompt.answered) return <p className={cn("text-xs text-muted-foreground", className)} data-testid="prompt-answered">
    Answered{prompt.answered_from && ` from ${prompt.answered_from}`} · waiting for {client} to go on.
  </p>;

  const deny = denying ? (
    <form className="flex gap-2" onSubmit={(e) => {
      e.preventDefault();
      void send({ decision: "deny", message: reason.trim() || undefined }, prompt.kind === "question" ? "Declined" : "Denied");
    }}>
      <label htmlFor={reasonId} className="sr-only">Why (optional)</label>
      <Input id={reasonId} value={reason} onChange={(e) => setReason(e.target.value)} placeholder="Why, or what to do instead (optional)"
        maxLength={2000} className="h-8 text-xs" autoFocus onKeyDown={(e) => { if (e.key === "Escape") { e.preventDefault(); setDenying(false); } }} />
      <Button type="submit" size="sm" variant="destructive" disabled={busy}>{prompt.kind === "question" ? "Decline" : "Deny"}</Button>
    </form>
  ) : null;

  if (prompt.kind === "question") {
    // A hosted session's client takes only the options it offered (ADR 0281).
    const ready = prompt.questions.every((q, i) => chosen[i].length > 0 || (!hosted && typed[i].trim()) || (hosted && q.options.length === 0));
    return (
      <form className={cn("grid gap-2.5", className)} data-testid="prompt-answer" aria-label="Answer its question" onSubmit={(e) => {
        e.preventDefault();
        void send({ decision: "answer", answers: prompt.questions.map((_, i) => ({ options: chosen[i], text: typed[i].trim() || undefined })) }, "Answered");
      }}>
        {hosted && prompt.description && <p className="text-xs font-medium text-muted-foreground">{prompt.description}</p>}
        {prompt.questions.map((question, i) => (
          <fieldset key={i} className="grid gap-1.5">
            <legend className="mb-1 text-sm">
              {question.header && <span className="mr-1.5 text-xs font-medium text-muted-foreground">{question.header}</span>}
              {question.question}
              {question.multi && <span className="ml-1 text-xs text-muted-foreground">(choose any)</span>}
            </legend>
            <div className="flex flex-wrap gap-1" role="group" aria-label={question.question}>
              {question.options.map((option, o) => {
                const on = chosen[i].includes(o);
                return (
                  <Button key={o} type="button" size="xs" variant={on ? "default" : "outline"} aria-pressed={on} title={option.description || undefined}
                    disabled={!!refusal}
                    onClick={() => {
                      setChosen((all) => all.map((picked, q) => q !== i ? picked
                        : question.multi ? (on ? picked.filter((x) => x !== o) : [...picked, o]) : (on ? [] : [o])));
                      if (!question.multi) setTyped((all) => all.map((t, q) => (q === i ? "" : t)));
                    }}>
                    {on && <Check aria-hidden />}{option.label}
                  </Button>
                );
              })}
            </div>
            {!hosted && (
              <Input value={typed[i]} aria-label={`Your own answer to: ${question.question}`} placeholder="Or type your own answer" maxLength={2000}
                className="h-8 text-xs" onChange={(e) => {
                  const value = e.target.value;
                  setTyped((all) => all.map((t, q) => (q === i ? value : t)));
                  if (!question.multi && value) setChosen((all) => all.map((picked, q) => (q === i ? [] : picked)));
                }} />
            )}
          </fieldset>
        ))}
        <div className="flex flex-wrap items-center gap-1.5">
          <Button type="submit" size="sm" disabled={busy || !ready}><Check aria-hidden /> Answer</Button>
          {hosted ? (
            <>
              <Button type="button" size="sm" variant="ghost" disabled={busy} onClick={() => void send({ decision: "skip" }, "Skipped")}>Skip</Button>
              {!refusal && <span className="text-[11px] text-muted-foreground">Skip leaves them unanswered; {client} goes on without them.</span>}
            </>
          ) : (
            <>
              {!denying && <Button type="button" size="sm" variant="ghost" disabled={busy} onClick={() => setDenying(true)}>Decline</Button>}
              <span className="text-[11px] text-muted-foreground">Or answer it in its terminal.</span>
            </>
          )}
        </div>
        {refusal && <p className="text-xs text-muted-foreground">{refusal}</p>}
        {deny}
      </form>
    );
  }

  if (hosted) {
    // Its client's own choices; always says what it changes and for how long.
    const offers = (kind: string) => (prompt.options ?? []).find((o) => o.kind === kind);
    const once = offers("allow_once");
    const always = offers("allow_always");
    const reject = offers("reject_once") ?? offers("reject_always");
    const entries = prompt.allowlist ?? [];
    return (
      <div className={cn("grid gap-2", className)} data-testid="prompt-answer" data-hosted={prompt.hosted}>
        <div className="grid gap-1">
          <p className="text-sm break-words"><span className="font-medium">{prompt.tool}</span>{prompt.description ? `: ${prompt.description}` : ""}</p>
          {prompt.preview && (
            <pre className="max-h-40 overflow-auto rounded-md bg-muted/70 px-2 py-1.5 font-mono text-xs break-words whitespace-pre-wrap">{prompt.preview}</pre>
          )}
        </div>
        <div className="flex flex-wrap items-center gap-1.5">
          {once && <Button size="sm" disabled={busy} onClick={() => void send({ decision: "allow" }, "Allowed once")}><Check aria-hidden /> {once.name}</Button>}
          {always && prompt.always && (
            <Button size="sm" variant="outline" disabled={busy} className="h-auto min-h-8 max-w-full py-1 text-left whitespace-normal"
              onClick={() => void send({ decision: "allow_always" }, "Allowed for this session")}>
              <CheckCheck aria-hidden /> <span className="min-w-0 break-words">{prompt.always}</span>
            </Button>
          )}
          {always && entries.length > 0 && (
            <Button size="sm" variant="outline" disabled={busy} className="h-auto min-h-8 max-w-full py-1 text-left whitespace-normal"
              onClick={() => void send({ decision: "allow_always" }, "Allowed always")}>
              <CheckCheck aria-hidden />
              <span className="min-w-0 break-words">
                Always allow{entries.map((entry, i) => (
                  <span key={entry}>{i > 0 ? "," : ""} <code className="font-mono text-xs">{entry}</code></span>
                ))}{" "}
                <span className="font-normal text-muted-foreground">
                  ({entries.length > 1 ? "adds them" : "adds it"} to Cursor&apos;s allowlist for every session)
                </span>
              </span>
            </Button>
          )}
          {reject && (
            <Button size="sm" variant="ghost" className="text-destructive hover:text-destructive" disabled={busy}
              onClick={() => void send({ decision: "deny" }, "Rejected")}><X aria-hidden /> {reject.name}</Button>
          )}
        </div>
        {refusal && <p className="text-xs text-muted-foreground">{refusal}</p>}
        {always && !prompt.always && entries.length === 0 && (
          <p className="text-[11px] text-muted-foreground">
            Always allow is unavailable because the exact Cursor allowlist entries could not be shown.
          </p>
        )}
      </div>
    );
  }

  if (prompt.terminal_allow) {
    return (
      <div className={cn("grid gap-2", className)} data-testid="prompt-answer" data-client="cursor">
        <div className="grid gap-1">
          <p className="text-sm"><span className="font-medium">{prompt.tool}</span></p>
          {prompt.preview && (
            <pre className="max-h-40 overflow-auto rounded-md bg-muted/70 px-2 py-1.5 font-mono text-xs break-words whitespace-pre-wrap">{prompt.preview}</pre>
          )}
        </div>
        <div className="flex flex-wrap items-center gap-1.5">
          {!denying && (
            <Button size="sm" variant="destructive" disabled={busy} onClick={() => setDenying(true)}><X aria-hidden /> Deny</Button>
          )}
          <Button size="sm" variant="outline" disabled={busy} onClick={() => void send({ decision: "terminal" }, "Asked in the terminal")}>
            <SquareTerminal aria-hidden /> Ask in the terminal now
          </Button>
        </div>
        {deny}
        <p className="text-[11px] text-muted-foreground">
          Allow it in its terminal: Cursor asks there once this closes, within seconds. Only Deny can be given from here.
        </p>
      </div>
    );
  }

  return (
    <div className={cn("grid gap-2", className)} data-testid="prompt-answer">
      <div className="grid gap-1">
        <p className="text-sm"><span className="font-medium">{prompt.tool}</span>{prompt.description ? `: ${prompt.description}` : ""}</p>
        {prompt.preview && (
          <pre className="max-h-40 overflow-auto rounded-md bg-muted/70 px-2 py-1.5 font-mono text-xs break-words whitespace-pre-wrap">{prompt.preview}</pre>
        )}
      </div>
      <div className="flex flex-wrap items-center gap-1.5">
        <Button size="sm" disabled={busy} onClick={() => void send({ decision: "allow" }, "Allowed")}><Check aria-hidden /> Allow</Button>
        {prompt.suggestions.length > 0 && (
          <Button size="sm" variant="outline" disabled={busy} title={prompt.suggestions.join("\n")}
            onClick={() => void send({ decision: "allow_always" }, "Allowed always")}>
            <CheckCheck aria-hidden /> Allow always
          </Button>
        )}
        {!denying && (
          <Button size="sm" variant="ghost" className="text-destructive hover:text-destructive" disabled={busy} onClick={() => setDenying(true)}>
            <X aria-hidden /> Deny
          </Button>
        )}
      </div>
      {prompt.suggestions.length > 0 && (
        <p className="text-[11px] text-muted-foreground">Allow always: {prompt.suggestions.join("; ")}.</p>
      )}
      {deny}
      {prompt.client === "codex" ? (
        <p className="text-[11px] text-muted-foreground">
          Codex asks in its terminal if nobody answers here
          {prompt.expires_at ? ` within ${Math.max(1, Math.round(prompt.expires_at - prompt.created_at))} seconds of asking` : ""}.
        </p>
      ) : (
        <p className="text-[11px] text-muted-foreground">Or answer it in its terminal; the first answer counts.</p>
      )}
    </div>
  );
}
