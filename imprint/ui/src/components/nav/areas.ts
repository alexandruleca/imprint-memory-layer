import { AudioLines, Brain, Hammer, Settings, Shapes, type LucideIcon } from "lucide-react";
import type { Area } from "@/lib/pages";

export const AREA_ICONS: Record<Area, LucideIcon> = {
  Imprint: Brain, Forge: Hammer, Artifacts: Shapes, Echo: AudioLines, Settings,
};
