"use client";

import { useId, useState } from "react";
import { toast } from "sonner";
import { CircleAlert, CircleCheck, KeyRound, Pencil, Plus, Server, Trash2 } from "lucide-react";
import {
  AlertDialog, AlertDialogCancel, AlertDialogContent, AlertDialogDescription, AlertDialogFooter, AlertDialogHeader, AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Field, FieldDescription, FieldGroup, FieldLabel } from "@/components/ui/field";
import { Input } from "@/components/ui/input";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import { Spinner } from "@/components/loaders";
import {
  getConnections, removeConnection, saveConnection, testConnection,
  type ModelConnection, type ModelConnectionFields, type ModelConnections as Listing, type ModelConnectionTest,
} from "@/lib/api";
import { useCached } from "@/lib/use-cached";

const message = (error: unknown) => (error instanceof Error ? error.message : String(error));
const USES: Record<string, string> = { chat: "Chat and Echo", recaps: "Session recaps" };
/** Above this a conversation is slow to read again on most servers, so a larger model starts here. */
const STARTING_CONTEXT = 131072;

/** The model servers and company APIs the person added, each with its own
 * address, key and model. `onChanged` runs after a change, so the page can
 * offer the new connection where a job's model is chosen. */
export function ModelConnections({ onChanged }: { onChanged?: () => void }) {
  const listing = useCached("model-connections", getConnections, { global: true, persist: false, revalidateOnFocus: false, revalidateOnJobs: false });
  const [editing, setEditing] = useState<ModelConnection | "new" | null>(null);
  const [removing, setRemoving] = useState<ModelConnection | null>(null);

  function changed(next: Listing) {
    listing.mutate({ connections: next.connections, kinds: next.kinds, defaults: next.defaults });
    onChanged?.();
  }

  if (listing.error && !listing.data) return <p role="alert" className="text-sm text-destructive">Connections could not load: {listing.error.message}</p>;
  if (!listing.data) return <Skeleton className="h-16 w-full rounded-lg" />;
  const { connections } = listing.data;
  return (
    <div className="space-y-3">
      {connections.length > 0 && (
        <ul aria-label="Model connections" className="divide-y divide-border rounded-lg border border-border">
          {connections.map((connection) => (
            <li key={connection.id} className="flex flex-wrap items-center gap-x-3 gap-y-2 px-3 py-2.5">
              <Server className="size-4 shrink-0 text-muted-foreground" aria-hidden />
              <div className="min-w-0 flex-1 basis-48">
                <p className="flex flex-wrap items-center gap-1.5 text-sm font-medium">
                  <span className="wrap-anywhere">{connection.name}</span>
                  {connection.used_by.map((use) => <Badge key={use} variant="secondary">{USES[use] ?? use}</Badge>)}
                </p>
                <p className="text-xs wrap-anywhere text-muted-foreground">{connection.model} · {connection.kind === "server" ? connection.url : connection.kind_title}</p>
                <KeyState connection={connection} />
              </div>
              <div className="flex gap-1">
                <Button variant="ghost" size="icon-sm" aria-label={`Edit ${connection.name}`} onClick={() => setEditing(connection)}><Pencil /></Button>
                <Button variant="ghost" size="icon-sm" aria-label={`Remove ${connection.name}`} onClick={() => setRemoving(connection)}><Trash2 /></Button>
              </div>
            </li>
          ))}
        </ul>
      )}
      <Button variant="outline" size="sm" onClick={() => setEditing("new")}><Plus />Add a connection</Button>
      {editing && (
        <ConnectionDialog key={editing === "new" ? "new" : editing.id} listing={listing.data} connection={editing === "new" ? null : editing}
          onClose={() => setEditing(null)} onSaved={(next) => { setEditing(null); changed(next); }} />
      )}
      {removing && <RemoveDialog connection={removing} onClose={() => setRemoving(null)} onRemoved={(next) => { setRemoving(null); changed(next); }} />}
    </div>
  );
}

function KeyState({ connection }: { connection: ModelConnection }) {
  const key = connection.key_in === "keychain" ? "Key saved in this computer's keychain"
    : connection.key_in === "file" ? "Key saved in a file in Istaryo's data folder"
    : connection.key_from_env ? `Key from ${connection.key_from_env}` : "No key";
  return (
    <>
      <p className="flex items-center gap-1 text-xs text-muted-foreground"><KeyRound className="size-3 shrink-0" aria-hidden />{key}</p>
      {connection.exposed && (
        <p className="flex items-start gap-1 text-xs text-warning">
          <CircleAlert className="mt-0.5 size-3 shrink-0" aria-hidden />This address is not encrypted, so others on the way can read the key and your questions. Use https://.
        </p>
      )}
    </>
  );
}

function ConnectionDialog({ listing, connection, onClose, onSaved }: {
  listing: Listing;
  connection: ModelConnection | null;
  onClose: () => void;
  onSaved: (next: Listing) => void;
}) {
  const id = useId();
  const [kind, setKind] = useState(connection?.kind ?? "server");
  const [name, setName] = useState(connection?.name ?? "");
  const [url, setUrl] = useState(connection?.kind === "server" ? connection.url : "");
  const [key, setKey] = useState("");
  const [forget, setForget] = useState(false);
  const [model, setModel] = useState(connection?.model ?? "");
  const [context, setContext] = useState(String(connection?.context ?? listing.defaults.context));
  const [reply, setReply] = useState(String(connection?.max_tokens ?? listing.defaults.max_tokens));
  const [use, setUse] = useState(!connection);
  const [busy, setBusy] = useState<"test" | "save" | null>(null);
  const [tested, setTested] = useState<ModelConnectionTest | null>(null);
  const [error, setError] = useState("");
  const saved = !!connection?.key_in && kind === connection.kind;
  const title = listing.kinds.find((entry) => entry.id === kind)?.title ?? kind;

  // Left out, the saved key stays; a kind that changed has none of its own.
  const keyField = key ? { key } : forget || (connection?.key_in && !saved) ? { key: "" } : {};

  function chooseModel(next: string, models = tested?.models) {
    setModel(next);
    const size = models?.find((row) => row.id === next)?.context;
    if (size) setContext(String(Math.min(size, STARTING_CONTEXT)));
  }

  async function test() {
    setBusy("test"); setError(""); setTested(null);
    try {
      const answer = await testConnection({ kind, url, model, ...keyField }, connection?.id);
      setTested(answer);
      if (!model && answer.models.length === 1) chooseModel(answer.models[0].id, answer.models);
    } catch (e) {
      setError(message(e));
    } finally {
      setBusy(null);
    }
  }

  async function save() {
    setBusy("save"); setError("");
    const fields: ModelConnectionFields = {
      kind, name, model, url, context: Number(context), max_tokens: Number(reply), ...keyField, ...(use && !connection ? { use: ["chat"] } : {}),
    };
    try {
      const next = await saveConnection(fields, connection?.id);
      toast.success(connection ? `Saved ${name}` : `Added ${name}`);
      onSaved(next);
    } catch (e) {
      setError(message(e));
      setBusy(null);
    }
  }

  return (
    <Dialog open onOpenChange={(open) => { if (!open && busy !== "save") onClose(); }}>
      <DialogContent className="max-h-[calc(100dvh-2rem)] overflow-y-auto sm:max-w-lg" aria-busy={busy !== null}>
        <form className="grid gap-4" onSubmit={(event) => { event.preventDefault(); if (!busy) void save(); }}>
          <DialogHeader>
            <DialogTitle>{connection ? `Edit ${connection.name}` : "Add a model connection"}</DialogTitle>
            <DialogDescription>What a job sends to its model goes to this address. Your memory itself stays on this computer.</DialogDescription>
          </DialogHeader>
          <FieldGroup className="gap-4">
            <Field>
              <FieldLabel htmlFor={`${id}-kind`}>Where the model runs</FieldLabel>
              <Select items={listing.kinds.map((entry) => ({ value: entry.id, label: entry.title }))} value={kind}
                onValueChange={(value) => { setKind(value as string); setTested(null); }}>
                <SelectTrigger id={`${id}-kind`} className="w-full"><SelectValue /></SelectTrigger>
                <SelectContent alignItemWithTrigger={false}>
                  {listing.kinds.map((entry) => <SelectItem key={entry.id} value={entry.id}>{entry.title}</SelectItem>)}
                </SelectContent>
              </Select>
            </Field>
            <Field>
              <FieldLabel htmlFor={`${id}-name`}>Name</FieldLabel>
              <Input id={`${id}-name`} value={name} maxLength={60} required placeholder={kind === "server" ? "Home server" : title} onChange={(event) => setName(event.target.value)} />
            </Field>
            {kind === "server" && (
              <Field>
                <FieldLabel htmlFor={`${id}-url`}>Address</FieldLabel>
                <Input id={`${id}-url`} value={url} required inputMode="url" spellCheck={false} autoComplete="off" placeholder="http://192.168.1.20:8000/v1"
                  aria-describedby={`${id}-url-help`} onChange={(event) => { setUrl(event.target.value); setTested(null); }} />
                <FieldDescription id={`${id}-url-help`} className="text-xs">Any server that speaks the OpenAI-style API: vLLM, Ollama, LM Studio, llama.cpp, OpenRouter and others. It usually ends in /v1.</FieldDescription>
              </Field>
            )}
            <Field>
              <FieldLabel htmlFor={`${id}-key`}>Key</FieldLabel>
              <Input id={`${id}-key`} type="password" value={key} autoComplete="new-password" spellCheck={false} disabled={forget}
                placeholder={saved ? "Saved. Leave empty to keep it" : kind === "server" ? "Only if the server asks for one" : ""}
                onChange={(event) => { setKey(event.target.value); setTested(null); }} />
              {saved && !key && (
                <label className="flex items-center gap-2 text-xs"><Checkbox checked={forget} onCheckedChange={(on) => setForget(on === true)} />Remove the saved key</label>
              )}
            </Field>
            <Field>
              <FieldLabel htmlFor={`${id}-model`}>Model</FieldLabel>
              <div className="flex gap-2">
                <Input id={`${id}-model`} value={model} required list={`${id}-models`} spellCheck={false} autoComplete="off" onChange={(event) => chooseModel(event.target.value)} />
                <Button type="button" variant="outline" onClick={test} disabled={busy !== null || (kind === "server" && !url.trim())}>{busy === "test" && <Spinner />}Test</Button>
              </div>
              <datalist id={`${id}-models`}>{tested?.models.map((row) => <option key={row.id} value={row.id} />)}</datalist>
              <FieldDescription className="text-xs">Test checks the address and key, and lists the server&apos;s models to pick from.</FieldDescription>
              {tested && (
                <p role="status" className={`flex items-start gap-1.5 text-xs ${tested.ok ? "text-success" : "text-warning"}`}>
                  {tested.ok ? <CircleCheck className="mt-px size-3.5 shrink-0" aria-hidden /> : <CircleAlert className="mt-px size-3.5 shrink-0" aria-hidden />}{tested.text}
                </p>
              )}
            </Field>
            <div className="grid gap-4 sm:grid-cols-2">
              <Field>
                <FieldLabel htmlFor={`${id}-context`}>Context, in tokens</FieldLabel>
                <Input id={`${id}-context`} type="number" min={2048} value={context} required aria-describedby={`${id}-context-help`} onChange={(event) => setContext(event.target.value)} />
                <FieldDescription id={`${id}-context-help`} className="text-xs">Chat condenses what does not fit.</FieldDescription>
              </Field>
              <Field>
                <FieldLabel htmlFor={`${id}-reply`}>Longest reply, in tokens</FieldLabel>
                <Input id={`${id}-reply`} type="number" min={64} value={reply} required aria-describedby={`${id}-reply-help`} onChange={(event) => setReply(event.target.value)} />
                <FieldDescription id={`${id}-reply-help`} className="text-xs">Includes the thinking of models that think first.</FieldDescription>
              </Field>
            </div>
            {!connection && (
              <label className="flex items-center gap-2 text-sm"><Checkbox checked={use} onCheckedChange={(on) => setUse(on === true)} />Answer in Chat and Echo with it</label>
            )}
          </FieldGroup>
          {error && <p role="alert" className="text-sm text-destructive">{error}</p>}
          <DialogFooter>
            <Button type="button" variant="outline" onClick={onClose} disabled={busy === "save"}>Cancel</Button>
            <Button type="submit" disabled={busy !== null}>{busy === "save" && <Spinner />}{connection ? "Save" : "Add connection"}</Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

function RemoveDialog({ connection, onClose, onRemoved }: { connection: ModelConnection; onClose: () => void; onRemoved: (next: Listing) => void }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const uses = connection.used_by.map((use) => USES[use] ?? use).join(" and ");

  async function remove() {
    setBusy(true); setError("");
    try {
      onRemoved(await removeConnection(connection.id));
      toast.success(`Removed ${connection.name}`);
    } catch (e) {
      setError(message(e));
      setBusy(false);
    }
  }

  return (
    <AlertDialog open onOpenChange={(open) => { if (!open && !busy) onClose(); }}>
      <AlertDialogContent aria-busy={busy}>
        <AlertDialogHeader>
          <AlertDialogTitle className="wrap-anywhere">Remove {connection.name}?</AlertDialogTitle>
          <AlertDialogDescription>
            Its address and key are deleted from this computer.{uses && ` ${uses} will use this computer's own model again.`}
          </AlertDialogDescription>
        </AlertDialogHeader>
        {error && <p role="alert" className="text-sm text-destructive">{error}</p>}
        <AlertDialogFooter>
          <AlertDialogCancel disabled={busy}>Cancel</AlertDialogCancel>
          <Button variant="destructive" onClick={remove} disabled={busy}>{busy && <Spinner />}Remove</Button>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  );
}
