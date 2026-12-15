"use client";

import { Hint } from "@/components/hint";
import { Button } from "@/components/ui/button";

/** The frameless desktop window's close, minimize and maximize buttons, at the start of the top row. */
export function TrafficLights({ closeTitle }: { closeTitle: string }) {
  const buttons = [
    { color: "#ff5f57", label: "×", title: closeTitle, action: () => window.electronAPI?.close() },
    { color: "#febc2e", label: "−", title: "Minimize", action: () => window.electronAPI?.minimize() },
    { color: "#28c840", label: "+", title: "Maximize", action: () => window.electronAPI?.maximize() },
  ];

  return (
    <div className="app-no-drag mr-1 flex shrink-0 gap-1.5">
      {buttons.map(({ color, label, title, action }) => (
        <Hint key={title} label={title} side="bottom">
          <Button
            aria-label={title}
            onClick={action}
            className="group size-3 rounded-full border-0 p-0 transition-opacity hover:opacity-80"
            style={{ background: color }}
          >
            <span className="text-[7px] font-bold leading-none text-black/0 group-hover:text-black/50 select-none">
              {label}
            </span>
          </Button>
        </Hint>
      ))}
    </div>
  );
}
