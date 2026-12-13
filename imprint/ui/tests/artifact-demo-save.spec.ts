import { test, expect } from '@playwright/test';
import { DEMO_LIMIT, DemoRecording, demoEventBytes, demoLimit, demoUsage } from '../src/lib/demo-recording';

// Saving a Presentation as a Demo (ADR 0419): what the presenter bar keeps
// while it presents, measured as imprint/artifacts/demos.py measures it.

/** A batch of `count` events of about `each` bytes. */
function batch(count: number, each: number, key = false) {
  const filler = 'x'.repeat(Math.max(0, each - demoEventBytes({ k: 'chapter', title: '', t: 1 })));
  return { key, events: Array.from({ length: count }, () => ({ k: 'chapter', title: filler, t: 1 })) };
}

test.describe('what a recording keeps', () => {
  test('the presented files take the events\' room, at most half of it', () => {
    expect(demoLimit()).toBe(DEMO_LIMIT);
    expect(demoLimit(1000)).toBe(DEMO_LIMIT - 1000);
    expect(demoLimit(DEMO_LIMIT * 3)).toBe(DEMO_LIMIT - Math.floor(DEMO_LIMIT / 2));
    expect(demoLimit(-5)).toBe(DEMO_LIMIT);
    expect(demoUsage(10, 1000)).toEqual({ used: 10, limit: DEMO_LIMIT - 1000, share: 0, warn: false, full: false, warn_at: 0.8 });
    // An event counts as its line in UTF-8 and the line's end.
    expect(demoEventBytes({ k: 'chapter', title: 'Été', t: 1 })).toBe(new TextEncoder().encode('{"k":"chapter","title":"Été","t":1}').length + 1);
  });

  test('the batch that would cross the limit is not kept, nor any after it, so the save fits one request', () => {
    // A large presented Version: its files take half the room.
    const presented = DEMO_LIMIT - 10_000;
    const limit = demoLimit(presented);
    const recording = new DemoRecording(presented);
    const big = batch(10, Math.ceil(limit / 25)); // 40% of the room
    expect(recording.add(big).share).toBeCloseTo(0.4, 2);
    expect(recording.add(big)).toMatchObject({ warn: true, full: false });
    expect(recording.usage().warn).toBe(true);
    const kept = recording.used;
    // 40% more would cross the limit: that batch goes, and so does a small one after it, though it would fit.
    expect(recording.add(big)).toMatchObject({ used: kept, full: true });
    const small = batch(1, 100);
    recording.add(small);
    expect(recording.batches).toEqual([big, big]);
    expect(recording.used).toBe(kept);
    expect(recording.used).toBeLessThanOrEqual(limit);
    expect(recording.skipped).toBe(2);
    expect(recording.usage().full).toBe(true);
    // What is kept is what the server counts: every event's line.
    expect(recording.used).toBe(recording.batches.flatMap((b) => b.events).reduce((sum, e) => sum + demoEventBytes(e), 0));
  });

  test('empty batches are not kept and a recording starts empty', () => {
    const recording = new DemoRecording();
    expect(recording.empty).toBe(true);
    recording.add({ key: false, events: [] });
    expect(recording.empty).toBe(true);
    recording.add(batch(2, 50, true));
    expect(recording.empty).toBe(false);
    expect(recording.usage()).toMatchObject({ used: 100, limit: DEMO_LIMIT, full: false, warn: false });
  });
});
