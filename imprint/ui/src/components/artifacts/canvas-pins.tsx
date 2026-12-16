"use client";

import { createContext, useContext, useLayoutEffect, type RefObject } from "react";
import { readFrameMessage, toFrame, type DrawnPin, type PinSpot } from "@/lib/pin-protocol";
import type { CanvasView } from "@/lib/present-protocol";

export type CanvasTools = {
  pins: DrawnPin[]; commenting: boolean; focus: DrawnPin | null;
  take: (pin: PinSpot) => void; open: (id: string) => void; cancel: () => void;
  present?: (view: CanvasView) => void;
};
export const CanvasContext = createContext<CanvasTools | null>(null);

/** Only the parent knows which screen this window belongs to. Give it only its own markers. */
export function useScreenPins(frame: RefObject<HTMLIFrameElement | null>, screen: string) {
  const tools = useContext(CanvasContext);
  useLayoutEffect(() => {
    if (!tools) return;
    const pins = tools.pins.filter(({ pin }) => pin.type === "element" && pin.screen === screen).slice(0, 500);
    const send = () => {
      const target = frame.current?.contentWindow;
      target?.postMessage(toFrame({ type: "pins", pins }), "*");
      target?.postMessage(toFrame({ type: "mode", on: tools.commenting }), "*");
      if (tools.focus && pins.some((pin) => pin.id === tools.focus?.id)) {
        target?.postMessage(toFrame({ type: "focus", id: tools.focus.id }), "*");
      }
    };
    const handler = (event: MessageEvent) => {
      if (!frame.current || event.source !== frame.current.contentWindow || event.origin !== "null") return;
      const message = readFrameMessage(event.data);
      if (message?.type === "ready") send();
      if (message?.type === "spot" && tools.commenting && message.pin.type === "element") tools.take({ ...message.pin, screen });
      if (message?.type === "open" && pins.some((pin) => pin.id === message.id)) tools.open(message.id);
      if (message?.type === "escape" && tools.commenting) tools.cancel();
    };
    window.addEventListener("message", handler);
    send();
    return () => window.removeEventListener("message", handler);
  }, [frame, screen, tools]);
}
