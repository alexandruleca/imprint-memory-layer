"use client";

import { useRouter } from "next/navigation";
import { useState } from "react";
import { ArrowUp, ChevronDown, MessageSquare } from "lucide-react";
import { Button } from "@/components/ui/button";
import { InputGroup, InputGroupAddon, InputGroupButton, InputGroupInput } from "@/components/ui/input-group";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { askEcho } from "@/lib/ask-echo";
import { areaEntries } from "@/lib/pages";
import { cn } from "@/lib/utils";
import { NavLink } from "./nav-link";
import { useNav } from "./use-nav";

/** What each page is for, in the words of both dashboards. */
const ABOUT: Record<string, string> = {
  "/chat": "Ask about anything in your memory",
  "/voice": "Talk to Echo out loud",
  "/reminders": "What to remind you of, and when",
  "/recordings": "Record a call and read what was said",
};

/** The top row's Echo button: a question for the assistant, or one of its
 * pages. A panel rather than a menu, because it holds a text box. */
export function EchoMenu() {
  const router = useRouter();
  const { area, simple, known, isCurrent } = useNav();
  const [open, setOpen] = useState(false);
  const [question, setQuestion] = useState("");
  const active = area === "Echo";

  function ask() {
    const text = question.trim();
    if (!text) return;
    setQuestion("");
    setOpen(false);
    askEcho(text);
    router.push("/chat/");
  }

  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger
        render={<Button variant="outline" size="sm"
          className={cn("app-no-drag h-8 shrink-0 gap-1.5 rounded-full px-1 lg:pr-2.5", active && "border-primary/60 bg-accent")} />}
        aria-label="Echo"
        aria-current={active ? "true" : undefined}
        data-tour="echo-menu"
      >
        <span className="flex size-6 items-center justify-center rounded-full bg-linear-to-br from-violet-500 to-sky-500 text-white">
          <MessageSquare className="size-3.5" aria-hidden />
        </span>
        <span className="hidden lg:inline">Echo</span>
        <ChevronDown className="hidden size-3.5 text-muted-foreground lg:block" aria-hidden />
      </PopoverTrigger>
      <PopoverContent align="end" aria-label="Echo" className="w-80 max-w-[calc(100vw-1rem)] gap-2">
        <form onSubmit={(event) => { event.preventDefault(); ask(); }}>
          <InputGroup>
            <InputGroupInput value={question} onChange={(event) => setQuestion(event.target.value)} placeholder="Ask Echo…" aria-label="Ask Echo" autoComplete="off" />
            <InputGroupAddon align="inline-end">
              <InputGroupButton type="submit" size="icon-xs" aria-label="Ask" disabled={!question.trim()}><ArrowUp aria-hidden /></InputGroupButton>
            </InputGroupAddon>
          </InputGroup>
        </form>
        <nav aria-label="Echo menu" className="grid gap-0.5">
          {known && areaEntries("Echo", simple).map((entry) => (
            <NavLink key={entry.href} entry={entry} aria-current={isCurrent(entry) ? "page" : undefined} onClick={() => setOpen(false)}
              className="flex items-start gap-3 rounded-md px-2 py-1.5 outline-none hover:bg-accent focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-inset aria-[current=page]:bg-accent">
              <entry.icon className="mt-0.5 size-4 shrink-0 text-muted-foreground" aria-hidden />
              <span className="min-w-0">
                <span className="block text-sm font-medium">{entry.name}</span>
                {ABOUT[entry.href] && <span className="block text-xs text-muted-foreground">{ABOUT[entry.href]}</span>}
              </span>
            </NavLink>
          ))}
        </nav>
      </PopoverContent>
    </Popover>
  );
}
