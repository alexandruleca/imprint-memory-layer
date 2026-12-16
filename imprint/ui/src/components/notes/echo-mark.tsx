import { AudioLines } from "lucide-react";

/** Echo took the note, by voice or in Chat. It stays, whatever the person changes in it. */
export function EchoMark({ short = false }: { short?: boolean }) {
  return (
    <span className="inline-flex shrink-0 items-center gap-1.5">
      <AudioLines className="size-3.5 shrink-0" aria-hidden />
      <span>{short ? <><span className="sr-only">Taken by </span>Echo</> : "Taken by Echo"}</span>
    </span>
  );
}
