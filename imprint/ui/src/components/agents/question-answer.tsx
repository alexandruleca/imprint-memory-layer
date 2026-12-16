"use client";

import { useState } from "react";
import { Check } from "lucide-react";
import { toast } from "sonner";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Timestamp } from "@/components/timestamp";
import { answerQuestion, type TaskQuestion } from "@/lib/api";
import { cn } from "@/lib/utils";

/** What each category means for the wait (ADR 0256). A decision gets a
 * deadline (`until`) only while a device whose Dispatcher has Work on would
 * assume its recommendation; without one it waits for you too. */
const WAITS: Record<string, string> = {
  decision: "No device assumes its recommendation, so it waits for your answer.",
  security: "Security: it waits for your answer.",
  "data-loss": "Data loss: it waits for your answer.",
  spending: "Spending: it waits for your answer.",
  access: "Only you have this: it waits for your answer.",
};

/** "in 3 h", "in 20 min" or "any moment now": when a decision's wait ends. */
function untilText(until: number, now: Date): string {
  const left = until - now.getTime() / 1000;
  if (left < 60) return "any moment now";
  if (left < 3600) return `in ${Math.floor(left / 60)} min`;
  if (left < 2 * 86400) return `in ${Math.floor(left / 3600)} h`;
  return `in ${Math.floor(left / 86400)} d`;
}

/**
 * Answer a Question an agent asked on a Task (ADR 0256): tap one of its
 * options, the recommended one marked, or write your own. The answer
 * unblocks the Task and reaches its next holder as your comment. A
 * Question Imprint already answered by its recommendation can still be
 * answered: a different answer sends work done on the assumption back.
 */
export function QuestionAnswer({ task, workspace, question, now, onAnswered, className }: {
  task: string; workspace?: string; question: TaskQuestion; now: Date;
  onAnswered?: () => void; className?: string;
}) {
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState(false);
  const [typed, setTyped] = useState("");

  async function send(answer: { option?: number; text?: string }, said: string) {
    setBusy(true);
    try {
      const { reopened, follow_up } = await answerQuestion(task, { ...answer, question: question.id, workspace });
      setDone(true);
      toast.success(said, {
        description: follow_up ? `${follow_up} changes what was done on the assumption.`
          : reopened ? "The work followed a different assumption, so it goes back to Ready."
          : "Its next holder gets your answer.",
      });
      onAnswered?.();
    } catch (e) {
      toast.error("Not answered", { description: e instanceof Error ? e.message : String(e) });
    } finally {
      setBusy(false);
    }
  }

  if (done) return <p className={cn("text-xs text-muted-foreground", className)} data-testid="question-answered">Answered.</p>;

  return (
    <form className={cn("grid gap-1.5", className)} data-testid="question-answer" aria-label={`Answer: ${question.text}`}
      onSubmit={(e) => {
        e.preventDefault();
        if (typed.trim()) void send({ text: typed.trim() }, "Answered");
      }}>
      <p className="text-sm break-words">{question.text}</p>
      {question.assumed !== null ? (
        <p className="text-xs text-muted-foreground">
          {question.why != null ? "Mend settled it with" : "Nobody answered in time, so Istaryo assumed"}{" "}
          <span className="font-medium text-foreground">{question.assumed}</span>
          {question.assumed_at !== null && <> (<Timestamp seconds={question.assumed_at} now={now} />)</>}
          {question.why ? <>: {question.why.replace(/\.$/, "")}</> : null}. Answer to change it.
        </p>
      ) : question.until !== null ? (
        <p className="text-xs text-muted-foreground">
          Without your answer, the recommendation is assumed{" "}
          <Timestamp seconds={question.until} now={now} text={untilText(question.until, now)} />.
        </p>
      ) : WAITS[question.category] ? (
        <p className="text-xs text-muted-foreground">
          <Badge variant="outline" className="mr-1 h-4 px-1.5 text-[10px] font-normal">{question.category}</Badge>
          {WAITS[question.category]}
        </p>
      ) : null}
      <div className="flex flex-wrap gap-1" role="group" aria-label="Its options">
        {question.options.map((option, i) => {
          const recommended = i === question.recommendation;
          return (
            <Button key={option} type="button" size="xs" variant={recommended ? "default" : "outline"} disabled={busy}
              aria-label={recommended ? `${option} (recommended)` : option}
              onClick={() => void send({ option: i + 1 }, `Answered: ${option}`)}>
              {recommended && <Check aria-hidden />}{option}
              {recommended && <span className="text-[10px] opacity-80">recommended</span>}
            </Button>
          );
        })}
      </div>
      <div className="flex gap-1.5">
        <Input value={typed} onChange={(e) => setTyped(e.target.value)} placeholder="Or write your own answer" maxLength={2000}
          aria-label={`Your own answer to: ${question.text}`} className="h-7 text-xs" />
        <Button type="submit" size="xs" variant="outline" disabled={busy || !typed.trim()}>Answer</Button>
      </div>
    </form>
  );
}
