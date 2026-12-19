import { useState } from "react";
import Markdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { Button } from "@/components/ui/button";
import type { CoreMemory, Note, NoteRow, SkillItem } from "@/lib/api";
import { Back, change, hint, panel, Row, Save, useLocal } from "./local";

type Editor = { id: string; close: () => void };

function NoteEditor({ id, close }: Editor) {
  const { data: note, notice } = useLocal<Note>("note", { id });
  return <>
    <Back close={close} />
    {notice}
    {note && <NoteFields note={note} close={close} />}
  </>;
}

function NoteFields({ note, close }: { note?: Note; close: () => void }) {
  return <div className={panel}>
    <Save label="Save Note" done={close}
      submit={fields => change("save-note", { ...fields, id: note?.id, revision: note?.revision })}>
      <Input name="title" aria-label="Note title" placeholder="Title" defaultValue={note?.title} />
      <Textarea name="body" aria-label="Note text" placeholder="Write a Note" className="min-h-64" defaultValue={note?.body} />
    </Save>
  </div>;
}

export function Notes() {
  const [id, setId] = useState("");
  const [query, setQuery] = useState("");
  const [offset, setOffset] = useState(0);
  const { data, notice, reload } = useLocal<{ notes: NoteRow[]; total: number }>("notes", { offset, query }, "sync");
  const close = () => { setId(""); reload(); };
  if (id === "new") return <><Back close={close} /><NoteFields close={close} /></>;
  if (id) return <NoteEditor id={id} close={close} />;
  return <>
    <Button className="h-11" onClick={() => setId("new")}>New Note</Button>
    <Input type="search" aria-label="Search Notes" placeholder="Search Notes" value={query}
      onChange={e => { setOffset(0); setQuery(e.target.value); }} />
    {notice}
    {offset > 0 && <Button variant="outline" onClick={() => setOffset(offset - 100)}>Newer Notes</Button>}
    {!data?.notes.length && data && <p>No Notes found.</p>}
    {data?.notes.map(note => <Row key={note.id} title={note.heading} detail={note.excerpt} open={() => setId(note.id)} />)}
    {data && offset + 100 < data.total && <Button variant="outline" onClick={() => setOffset(offset + 100)}>Older Notes</Button>}
  </>;
}

type Artifact = { id: string; kind: string; title: string; description: string };
type FileView = { title: string; version: string; files: string[]; path: string; type: string;
  image?: string; text?: string; comments: string[] };

function Viewer({ id, close }: Editor) {
  const [file, setFile] = useState({});
  const { data, notice, reload } = useLocal<FileView>("artifact", { id, ...file });
  return <>
    <Back close={close} />
    {notice}
    {data && <>
      <h2 className="font-semibold">{data.title}</h2>
      <select aria-label="File" className="h-11 min-w-0 rounded-lg border bg-card px-2" value={data.path}
        onChange={e => setFile({ path: e.target.value, version: data.version })}>
        {data.files.map(path => <option key={path}>{path}</option>)}
      </select>
      {data.image ? <img alt={data.title} src={"data:" + data.type + ";base64," + data.image} />
        : data.text == null ? <p>This file has no text preview.</p>
        : data.type.startsWith("text/html") ? <iframe className="h-[55vh] w-full rounded-lg bg-white"
          title={data.title} sandbox="" srcDoc={data.text} />
        : data.path.endsWith(".md") ? <div className={panel}><Markdown remarkPlugins={[remarkGfm]}>{data.text}</Markdown></div>
        : <pre className="overflow-auto text-sm whitespace-pre-wrap">{data.text}</pre>}
      <div className={panel}>
        <h3 className="font-semibold">Comments</h3>
        {data.comments.map((text, i) => <p key={i}>{text}</p>)}
        <Save label="Add comment" submit={fields => change("artifact-comment", { id, version: data.version, ...fields })} done={reload}>
          <Textarea required aria-label="Comment" name="text" placeholder="Comment on this version" />
        </Save>
      </div>
    </>}
  </>;
}

export function Artifacts() {
  const [id, setId] = useState("");
  const { data, notice } = useLocal<Artifact[]>("artifacts", {}, "sync");
  if (id) return <Viewer id={id} close={() => setId("")} />;
  return <>
    {notice}
    {data?.length === 0 && <p>No Artifacts on this phone yet.</p>}
    {data?.map(a => <Row key={a.id} meta={a.kind + " · " + a.id} title={a.title} detail={a.description} open={() => setId(a.id)} />)}
  </>;
}

export function Core() {
  const { data, notice, reload } = useLocal<CoreMemory[]>("core", {}, "sync");
  const [item, setItem] = useState<CoreMemory | "new">();
  const close = () => { setItem(undefined); reload(); };
  if (item) {
    const current = item === "new" ? undefined : item;
    return <>
      <Back close={close} />
      <Save label={current ? "Save changes" : "Save preference"} done={close}
        submit={fields => change("save-core", { id: current?.id, version: current?.updated_at, ...fields })}>
        <Textarea required name="text" aria-label="Core memory" defaultValue={current?.text} className="min-h-48" />
      </Save>
    </>;
  }
  return <>
    <Button className="h-11" onClick={() => setItem("new")}>New preference</Button>
    {notice}
    {data?.map(c => <Row key={c.id} open={() => setItem(c)} title={c.text} meta={[c.kind, c.scope, c.state].join(" · ")} />)}
  </>;
}

function Instructions({ id, close }: Editor) {
  const { data, notice } = useLocal<SkillItem>("skill", { id });
  const main = data?.kind === "skill" ? "SKILL.md" : "PERSONA.md";
  return <>
    <Back close={close} />
    {notice}
    {data && <>
      <h2 className="font-semibold">{data.name}</h2>
      {data.origin === "builtin" ? <pre className="whitespace-pre-wrap">{data.files?.[main]}</pre>
        : <Save label="Save changes" submit={fields => change("save-skill", { id, hash: data.hash, ...fields })} done={close}>
          <Textarea required name="text" defaultValue={data.files?.[main]} aria-label="Instructions" className="min-h-64" />
        </Save>}
      {Object.entries(data.files || {}).filter(([path]) => path !== main).map(([path, text]) =>
        <details key={path}><summary>{path}</summary><pre className="whitespace-pre-wrap">{text}</pre></details>)}
    </>}
  </>;
}

export function Skills() {
  const { data, notice, reload } = useLocal<SkillItem[]>("skills", {}, "sync");
  const [id, setId] = useState("");
  const close = () => { setId(""); reload(); };
  if (id === "new") return <>
    <Back close={close} />
    <Save label="Save instructions" submit={fields => change("save-skill", fields)} done={close}>
      <select name="kind" aria-label="Kind" className="h-11 rounded-lg border bg-card px-2">
        <option value="skill">Skill</option><option value="persona">Persona</option>
      </select>
      <Input required name="name" aria-label="Name" placeholder="Name" />
      <Input required name="description" aria-label="Description" placeholder="Description" />
      <Textarea required name="text" aria-label="Instructions" placeholder="Instructions" className="min-h-48" />
    </Save>
  </>;
  if (id) return <Instructions id={id} close={close} />;
  return <>
    <Button className="h-11" onClick={() => setId("new")}>New skill or persona</Button>
    <p className={hint}>Changes sync to your paired devices. This phone keeps a local copy.</p>
    {notice}
    {data?.map(s => <Row key={s.id} meta={s.kind + " · " + s.state} title={s.name} detail={s.description} open={() => setId(s.id)} />)}
  </>;
}
