import type { Viewport } from "next";

// With a phone's keyboard up the page gets shorter, so the line being written and the bar under it stay in view.
export const viewport: Viewport = { interactiveWidget: "resizes-content" };

export default function NotesLayout({ children }: { children: React.ReactNode }) {
  return children;
}
