/** A Task's platform requirement: which OS (and optional arch) it runs on.
 * null / missing means any platform. */

export const PLATFORM_ANY = "__any__";

/** Known values in the order the selectors show them (Any is separate). */
export const PLATFORMS = [
  "windows",
  "windows-x64",
  "windows-arm64",
  "linux",
  "linux-x64",
  "linux-arm64",
  "macos",
  "macos-arm64",
  "macos-x64",
] as const;

export type TaskPlatform = (typeof PLATFORMS)[number];

const LABELS: Record<TaskPlatform, string> = {
  windows: "Windows",
  "windows-x64": "Windows x64",
  "windows-arm64": "Windows arm64",
  linux: "Linux",
  "linux-x64": "Linux x64",
  "linux-arm64": "Linux arm64",
  macos: "macOS",
  "macos-arm64": "Apple Silicon",
  "macos-x64": "macOS x64 (Intel)",
};

/** Readable label for a platform value; unknown strings pass through. */
export function platformLabel(value: string | null | undefined): string {
  if (value == null || value === "") return "Any";
  return (LABELS as Record<string, string>)[value] ?? value;
}

/** Selector items: Any first, then each known platform. */
export const PLATFORM_OPTIONS = [
  { value: PLATFORM_ANY, label: "Any" },
  ...PLATFORMS.map((value) => ({ value, label: LABELS[value] })),
];
