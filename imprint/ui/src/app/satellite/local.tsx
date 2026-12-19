import { createContext, useContext, useEffect, useState, type ReactNode } from "react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { personHeaders } from "@/lib/api";

async function request(path: string, body: string) {
  const response = await fetch("/api/satellite/" + path, {
    method: "POST", headers: { ...personHeaders(), "Content-Type": "application/json" }, body,
  });
  if (response.status === 403) throw Error("Lock and reopen Istaryo to continue.");
  const data = await response.json();
  if (!response.ok) throw Error(data.error || "Could not read this device.");
  return data;
}

export function change(action: string, fields: object = {}) {
  return request("change/" + action, JSON.stringify(fields));
}

// Only status and live reports have timers. Refresh the visible list after
// a completed exchange, leaving any editor and its original revision intact.
export const LastExchange = createContext("");

/** Polls never overlap and a late response from a previous view is ignored. */
export function useLocal<T>(view: string, fields: object = {}, refresh: number | "sync" = 0) {
  const last = useContext(LastExchange);
  const exchange = refresh === "sync" ? last : "";
  const every = refresh === "sync" ? 0 : refresh;
  const body = JSON.stringify(fields);
  const [revision, setRevision] = useState(0);
  const [result, setResult] = useState<{ body: string; data?: T; error?: string }>();
  useEffect(() => {
    let closed = false, timer: ReturnType<typeof setTimeout>;
    async function read() {
      try {
        const data = await request("read/" + view, body);
        if (!closed) setResult({ body, data });
      } catch (e) {
        if (!closed) setResult({ body, error: String(e) });
      }
      if (!closed && every) timer = setTimeout(read, every);
    }
    void read();
    return () => { closed = true; clearTimeout(timer); };
  }, [body, view, every, revision, exchange]);
  const reload = () => setRevision(n => n + 1);
  const data = result?.body === body ? result.data : undefined;
  const notice = result?.error
    ? <div role="alert">{result.error} <Button variant="outline" onClick={reload}>Retry</Button></div>
    : data === undefined ? <p role="status">Loading…</p> : null;
  return { data, notice, reload };
}

export const panel = "grid min-w-0 gap-3 rounded-2xl border bg-card p-4 text-sm";
export const hint = "text-xs leading-relaxed text-muted-foreground";

export function Save({ children, submit, label, done, success }: {
  children?: ReactNode; label: string; submit: (values: Record<string, string>) => Promise<unknown>;
  done?: () => void; success?: string;
}) {
  const [busy, setBusy] = useState(false);
  return <form className="grid min-w-0 gap-3" onSubmit={async e => {
    e.preventDefault();
    if (busy) return;
    const form = e.currentTarget;
    setBusy(true);
    try {
      await submit(Object.fromEntries(new FormData(form)) as Record<string, string>);
      form.reset();
      if (success) toast.success(success);
      done?.();
    } catch (error) {
      toast.error(error instanceof Error ? error.message : String(error));
    } finally { setBusy(false); }
  }}>
    {children}
    <Button className="min-h-11 whitespace-normal" disabled={busy} type="submit">{busy ? "Working…" : label}</Button>
  </form>;
}

export function Row({ title, meta, detail, open }: {
  title: string; meta?: string; detail?: string; open: () => void;
}) {
  return <button type="button" className={panel + " w-full gap-1 text-left active:bg-muted"} onClick={open}>
    {meta && <span className={hint}>{meta}</span>}
    <strong className="font-semibold">{title}</strong>
    {detail && <span className="line-clamp-3 text-muted-foreground">{detail}</span>}
  </button>;
}

export function Back({ close }: { close: () => void }) {
  return <Button className="min-h-10 justify-self-start" variant="outline" onClick={close}>← Back</Button>;
}
