/**
 * What the dashboard keeps while it presents, to save the Presentation as a
 * Demo when it stops (ADR 0419): every batch it posted to the Public link's
 * `present/frames`, and how much of a Demo's limit they use.
 *
 * Each event counts as its compact JSON line and the line's end in UTF-8, as
 * `imprint/artifacts/demos.py` measures it (`event_bytes`). A Demo carries
 * the presented Version's files beside its events, so the events have the
 * room those files leave (`demoLimit`). The presenter bar warns from
 * `DEMO_WARN_SHARE`, and the first batch that would cross the limit is not
 * kept, nor any after it, so what is saved always fits one request; the
 * presentation itself goes on. `tests/test_artifacts_demos.py` checks that
 * these numbers are the server's.
 *
 * The person's place and pointer (`place` and `pointer`, ADR 0426) are not
 * kept: a Demo replays the person's own view, whose rrweb events carry the
 * scroll and the pointer, so they would only take its room.
 */

import { LIVE_ONLY_KINDS } from "./present-protocol";

/** A Version holds 50 MB; 1 MB of it is kept for `demo.json`. */
export const DEMO_LIMIT = 50 * 1024 * 1024 - 1024 * 1024;
export const DEMO_WARN_SHARE = 0.8;

/** A batch as the dashboard posted it. */
export type DemoBatch = { key: boolean; events: object[] };

export type DemoUsage = { used: number; limit: number; share: number; warn: boolean; full: boolean; warn_at: number };

const encoder = new TextEncoder();

type Timed = { k?: unknown; t?: unknown; e?: { timestamp?: unknown } };

/** An event's moment: rrweb's timestamp, or the Presentation event's `t`. */
function momentOf(event: object): number | null {
  const timed = event as Timed;
  const at = timed.k === "rr" ? timed.e?.timestamp : timed.t;
  return typeof at === "number" && Number.isFinite(at) ? at : null;
}

/** The bytes an event takes in a Demo: its line and the line's end. */
export function demoEventBytes(event: unknown): number {
  return encoder.encode(JSON.stringify(event)).length + 1;
}

/** What the events may hold beside a presented Version of `presented` bytes: the presented files take at most half. */
export function demoLimit(presented = 0): number {
  return DEMO_LIMIT - Math.min(Math.max(0, presented), Math.floor(DEMO_LIMIT / 2));
}

/** What `used` bytes of events hold of a Demo's limit, as the server's `/api/artifacts/demos/usage` answers. */
export function demoUsage(used: number, presented = 0): DemoUsage {
  const limit = demoLimit(presented);
  const share = used / limit;
  return {
    used, limit, share: Math.round(Math.min(share, 1) * 10000) / 10000,
    warn: share >= DEMO_WARN_SHARE, full: used >= limit, warn_at: DEMO_WARN_SHARE,
  };
}

/** The batches of one Presentation, kept until the person saves or discards them. */
export class DemoRecording {
  readonly batches: DemoBatch[] = [];
  readonly presented: number;
  used = 0;
  /** Batches not kept: the first that would have crossed the limit and every one after it. */
  skipped = 0;
  private start: number | null = null;
  private end = 0;

  /** `presented`: the bytes of the presented Version's files, which the Demo carries. */
  constructor(presented = 0) {
    this.presented = presented;
  }

  /** Keep a batch the dashboard posted, without its place and pointer, unless it would cross the limit; the usage
   * after it. A batch without events (the Presentation's keepalive), or with only those, holds nothing to keep. */
  add(posted: DemoBatch): DemoUsage {
    const batch = { key: posted.key, events: posted.events.filter((event) => !LIVE_ONLY_KINDS.has((event as Timed).k as never)) };
    if (!batch.events.length) return this.usage();
    if (this.skipped) {
      this.skipped += 1;
      return this.usage();
    }
    let size = 0;
    for (const event of batch.events) size += demoEventBytes(event);
    if (this.used + size > demoLimit(this.presented)) {
      this.skipped = 1;
      return this.usage();
    }
    this.batches.push(batch);
    this.used += size;
    for (const event of batch.events) {
      const at = momentOf(event);
      if (at === null) continue;
      if (this.start === null && (event as Timed).k === "rr") this.start = at;
      this.end = Math.max(this.end, at);
    }
    return this.usage();
  }

  /** The usage so far; `full` once a batch was not kept. */
  usage(): DemoUsage {
    const usage = demoUsage(this.used, this.presented);
    return this.skipped ? { ...usage, full: true } : usage;
  }

  /** Whether anything was kept to save. */
  get empty(): boolean {
    return this.batches.length === 0;
  }

  /** Whether it holds a page to replay: a key batch, which carries a full snapshot. */
  get replayable(): boolean {
    return this.batches.some((batch) => batch.key);
  }

  /** Milliseconds from the first recorded page to the last event kept. */
  get length(): number {
    return this.start === null ? 0 : Math.max(0, Math.round(this.end - this.start));
  }
}
