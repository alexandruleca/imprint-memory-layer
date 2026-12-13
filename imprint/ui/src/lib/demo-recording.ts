/**
 * What the dashboard keeps while it presents, to save the Presentation as a
 * Demo when it stops (ADR 0419): every batch it posted to the Public link's
 * `present/frames`, and how much of a Demo's limit they use.
 *
 * Each event counts as its compact JSON line and the line's end in UTF-8, as
 * `imprint/artifacts/demos.py` measures it (`event_bytes`). The presenter bar
 * warns from `DEMO_WARN_SHARE` and keeps no more batches once the limit is
 * reached; the presentation itself goes on. `tests/test_artifacts_demos.py`
 * checks that these numbers are the server's.
 */

/** A Version holds 50 MB; 1 MB of it is kept for `demo.json`. */
export const DEMO_LIMIT = 50 * 1024 * 1024 - 1024 * 1024;
export const DEMO_WARN_SHARE = 0.8;

/** A batch as the dashboard posted it. */
export type DemoBatch = { key: boolean; events: object[] };

export type DemoUsage = { used: number; limit: number; share: number; warn: boolean; full: boolean; warn_at: number };

const encoder = new TextEncoder();

/** The bytes an event takes in a Demo: its line and the line's end. */
export function demoEventBytes(event: unknown): number {
  return encoder.encode(JSON.stringify(event)).length + 1;
}

/** What `used` bytes of events hold of a Demo's limit, as the server's `/api/artifacts/demos/usage` answers. */
export function demoUsage(used: number): DemoUsage {
  const share = used / DEMO_LIMIT;
  return {
    used, limit: DEMO_LIMIT, share: Math.round(Math.min(share, 1) * 10000) / 10000,
    warn: share >= DEMO_WARN_SHARE, full: used >= DEMO_LIMIT, warn_at: DEMO_WARN_SHARE,
  };
}

/** The batches of one Presentation, kept until the person saves or discards them. */
export class DemoRecording {
  readonly batches: DemoBatch[] = [];
  used = 0;
  /** Batches not kept because the limit was reached. */
  skipped = 0;

  /** Keep a batch the dashboard posted, unless the limit is reached; the usage after it. */
  add(batch: DemoBatch): DemoUsage {
    if (this.used >= DEMO_LIMIT) {
      this.skipped += 1;
      return this.usage();
    }
    this.batches.push(batch);
    for (const event of batch.events) this.used += demoEventBytes(event);
    return this.usage();
  }

  usage(): DemoUsage {
    return demoUsage(this.used);
  }

  /** Whether anything was kept to save. */
  get empty(): boolean {
    return this.batches.length === 0;
  }
}
