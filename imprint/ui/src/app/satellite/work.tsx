import { useState } from "react";
import { TASK_STATUSES, type BoardTask, type LiveAgent, type LiveDevice, type NeedsYouRow, type TaskQuestion } from "@/lib/api";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { Button } from "@/components/ui/button";
import { PromptAnswer } from "@/components/agents/prompt-answer";
import { Back, change, hint, panel, Row, Save, useLocal } from "./local";

type Task = Omit<BoardTask, "comments"> & { comments: string[]; question?: TaskQuestion };
const statusLabel = (status: string) => status.replace("_", " ");

function Detail({ id, close }: { id: string; close: () => void }) {
  const { data: task, notice, reload } = useLocal<Task>("task", { id });
  const question = task?.question;
  return <>
    <Back close={close} />
    {notice}
    {task && <>
      <article className={panel}>
        <p className={hint}>{id} · {task.project} · {task.priority}</p>
        <h2 className="text-lg font-semibold">{task.title}</h2>
        <p className="whitespace-pre-wrap">{task.description}</p>
        {task.acceptance.map((item, i) => <p key={i}>• {item}</p>)}
        {task.blocked && !question && <p>Blocked · {task.blocked.reason}</p>}
        {task.kind !== "feature" && <Save label="Move Task" submit={fields => change("move", { id, ...fields })} done={reload}>
          <select key={task.status} className="h-11 rounded-lg border bg-background px-2" name="status" aria-label="Status" defaultValue={task.status}>
            {TASK_STATUSES.map(s => <option value={s} key={s}>{statusLabel(s)}</option>)}
          </select>
        </Save>}
      </article>
      {question && <div className={panel}>
        <h2 className="font-semibold">{question.text}</h2>
        {question.options.map(text => <Save key={text} label={text}
          submit={() => change("question", { id, question: question.id, text })} done={reload} />)}
        <Save label="Send answer" submit={fields => change("question", { id, question: question.id, ...fields })} done={reload}>
          <Textarea required aria-label="Your answer" name="text" placeholder="Or write an answer" />
        </Save>
      </div>}
      <div className={panel}>
        <h2 className="font-semibold">Comments</h2>
        {task.comments.map((text, i) => <p className="border-t pt-3 whitespace-pre-wrap" key={i}>{text}</p>)}
        <Save label="Add comment" submit={fields => change("comment", { id, ...fields })} done={reload}>
          <Textarea required name="text" aria-label="Comment" placeholder="Reply to this Task" />
        </Save>
      </div>
    </>}
  </>;
}

export function Board() {
  const [open, setOpen] = useState("");
  const [query, setQuery] = useState("");
  const { data, notice, reload } = useLocal<BoardTask[]>("board", {}, "sync");
  const close = () => { setOpen(""); reload(); };
  if (open === "new") return <>
    <Back close={close} />
    <div className={panel}>
      <Save label="Add to Backlog" submit={fields => change("create", fields)} done={close}>
        <Input required name="title" placeholder="Task title" aria-label="Task title" />
        <Input required name="project" placeholder="Project" aria-label="Project" />
        <Textarea name="description" placeholder="Description" aria-label="Description" />
      </Save>
    </div>
  </>;
  if (open) return <Detail id={open} close={close} />;
  return <>
    <Button className="h-11" onClick={() => setOpen("new")}>New Task</Button>
    <Input type="search" aria-label="Find Tasks" placeholder="Find Tasks or projects" value={query} onChange={e => setQuery(e.target.value)} />
    {notice}
    {data?.length === 0 && <p>No Tasks on this phone yet.</p>}
    {TASK_STATUSES.map(status => {
      const tasks = data?.filter(t => t.status === status && [t.project, t.id, t.title].join(" ").toLowerCase().includes(query.toLowerCase()));
      return tasks?.length ? <section key={status} className="grid gap-2">
        <h2 className="mt-2 text-sm font-medium capitalize">{statusLabel(status)} · {tasks.length}</h2>
        {tasks.map(t => <Row key={t.id} title={t.title} meta={[t.priority, t.id, t.project].join(" · ")} open={() => setOpen(t.id)} />)}
      </section> : null;
    })}
  </>;
}

type Peer = LiveDevice & { report?: { agents: LiveAgent[] } };
async function confirmed(device: Peer, agent: LiveAgent, op: string, body: object) {
  const payload = JSON.stringify({ op, fingerprint: device.fingerprint, body: { ...body, agent: agent.id } });
  // Only the Android host can perform this call. No HTTP action or reusable approval.
  const reply = window.prompt("agent", payload);
  if (!reply) throw Error("Confirmation canceled.");
  const result = JSON.parse(reply);
  if (result.error) throw Error(result.error);
  return result;
}

function Agent({ peer, agent, refresh }: { peer: Peer; agent: LiveAgent; refresh: () => void }) {
  const allowed = peer.answer_workspaces?.includes(agent.workspace ?? "");
  return <article className={panel}>
    <p className={hint}>{peer.name} · {agent.project} · {statusLabel(agent.state)}</p>
    <h2 className="font-semibold">{agent.name || agent.client}</h2>
    <p>{agent.task?.title || agent.question || agent.activity?.label}</p>
    {!allowed && <p>On {peer.name}, allow this phone to answer agents in Devices and sync.</p>}
    {agent.prompts?.map(prompt => <PromptAnswer key={prompt.id} prompt={prompt} onAnswered={refresh}
      refusal={allowed ? undefined : "No permission"}
      confirmAnswer={answer => confirmed(peer, agent, "answer", { prompt: prompt.id, answer })} />)}
    {allowed && <>
      <Save label="Send message" success="Message sent" submit={fields => confirmed(peer, agent, "message", fields)}>
        <Textarea name="text" required aria-label="Message" placeholder="Message this agent" />
      </Save>
      {agent.dispatched && <Save label="Stop run" success="Stop requested" done={refresh}
        submit={() => confirmed(peer, agent, "stop", { run: agent.dispatched?.run })} />}
    </>}
  </article>;
}

export function Live({ waiting = false }: { waiting?: boolean }) {
  const { data, notice, reload } = useLocal<Peer[]>("live", {}, 2500);
  const agents = data?.flatMap(peer => peer.online ? (peer.report?.agents || []).filter(agent =>
    !waiting || agent.prompts?.some(p => !p.answered)).map(agent =>
    <Agent key={peer.fingerprint + agent.id} agent={agent} peer={peer} refresh={reload} />) : []);
  return <>
    {notice}
    {!waiting && agents?.length === 0 && <p>{data?.some(p => p.online) ? "No agents reporting yet." : "Open Istaryo on a paired laptop to see its agents."}</p>}
    {agents}
  </>;
}

export function Needs() {
  const [open, setOpen] = useState("");
  const { data, notice, reload } = useLocal<NeedsYouRow[]>("needs", {}, "sync");
  if (open) return <Detail id={open} close={() => { setOpen(""); reload(); }} />;
  return <>
    <Live waiting />
    {notice}
    {data?.length === 0 && <p>No Board requests waiting.</p>}
    {data?.map(row => <article key={row.id} className={panel}>
      <h2 className="font-semibold">{row.title}</h2>
      <p>{row.reason}</p>
      {row.task && <Button className="min-h-10" variant="outline" onClick={() => setOpen(row.task!)}>Open {row.task}</Button>}
      <Save label="Dismiss" submit={() => change("dismiss", { id: row.id })} done={reload} />
    </article>)}
  </>;
}
