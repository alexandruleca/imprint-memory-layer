/** Line by line differences between two texts, for comparing two Versions of
 * an Artifact. This file imports nothing, so tests read it too. */

export type DiffLine = {
  kind: "same" | "added" | "removed";
  text: string;
  /** The line's number in the earlier text (same, removed) and the later one (same, added). */
  before?: number;
  after?: number;
};
/** Unchanged lines left out between two changes. */
export type DiffGap = { kind: "gap"; count: number };

/** Above this many compared line pairs the texts are too different to compare
 * here: the work and memory grow with their product. */
export const MAX_PAIRS = 4_000_000;

const lines = (text: string) => (text === "" ? [] : text.replace(/\r\n?/g, "\n").replace(/\n$/, "").split("\n"));

/** Every line of both texts, in order, as kept, removed or added; null when
 * the changed middle is too large to compare (see MAX_PAIRS). */
export function lineDiff(beforeText: string, afterText: string): DiffLine[] | null {
  const a = lines(beforeText);
  const b = lines(afterText);
  let start = 0;
  while (start < a.length && start < b.length && a[start] === b[start]) start++;
  let endA = a.length;
  let endB = b.length;
  while (endA > start && endB > start && a[endA - 1] === b[endB - 1]) { endA--; endB--; }
  const n = endA - start;
  const m = endB - start;
  if (n * m > MAX_PAIRS) return null;
  // Longest common subsequence of the changed middle, from its end.
  const width = m + 1;
  const table = new Uint32Array((n + 1) * width);
  for (let i = n - 1; i >= 0; i--) {
    for (let j = m - 1; j >= 0; j--) {
      table[i * width + j] = a[start + i] === b[start + j]
        ? table[(i + 1) * width + j + 1] + 1
        : Math.max(table[(i + 1) * width + j], table[i * width + j + 1]);
    }
  }
  const out: DiffLine[] = [];
  for (let k = 0; k < start; k++) out.push({ kind: "same", text: a[k], before: k + 1, after: k + 1 });
  let i = 0;
  let j = 0;
  // A tie goes to the removal, so a replaced line reads as removed, then added.
  while (i < n || j < m) {
    if (i < n && j < m && a[start + i] === b[start + j]) {
      out.push({ kind: "same", text: a[start + i], before: start + i + 1, after: start + j + 1 });
      i++; j++;
    } else if (j < m && (i === n || table[i * width + j + 1] > table[(i + 1) * width + j])) {
      out.push({ kind: "added", text: b[start + j], after: start + j + 1 });
      j++;
    } else {
      out.push({ kind: "removed", text: a[start + i], before: start + i + 1 });
      i++;
    }
  }
  for (let k = 0; k < a.length - endA; k++) {
    out.push({ kind: "same", text: a[endA + k], before: endA + k + 1, after: endB + k + 1 });
  }
  return out;
}

/** The changes with `context` unchanged lines around each; longer unchanged
 * runs become one gap. */
export function withContext(diff: DiffLine[], context = 3): (DiffLine | DiffGap)[] {
  const changed = diff.map((line) => line.kind !== "same");
  const near = diff.map((_, index) => {
    for (let k = Math.max(0, index - context); k <= Math.min(diff.length - 1, index + context); k++) if (changed[k]) return true;
    return false;
  });
  const out: (DiffLine | DiffGap)[] = [];
  let gap = 0;
  diff.forEach((line, index) => {
    if (near[index]) {
      if (gap) out.push({ kind: "gap", count: gap });
      gap = 0;
      out.push(line);
    } else gap++;
  });
  if (gap) out.push({ kind: "gap", count: gap });
  return out;
}
