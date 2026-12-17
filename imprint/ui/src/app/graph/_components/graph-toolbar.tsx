"use client";

import { useId } from "react";
import { Layers, Maximize, Orbit, Pause, Play, ScanEye, Share2, Shuffle, SlidersHorizontal, ZoomIn, ZoomOut, type LucideIcon } from "lucide-react";
import { Hint } from "@/components/hint";
import { Button } from "@/components/ui/button";
import { Label } from "@/components/ui/label";
import { Popover, PopoverContent, PopoverTitle, PopoverTrigger } from "@/components/ui/popover";
import { RadioGroup, RadioGroupItem } from "@/components/ui/radio-group";
import { Separator } from "@/components/ui/separator";
import { Slider } from "@/components/ui/slider";
import { Switch } from "@/components/ui/switch";
import type { GraphDesign } from "./graph-design";
import type { GraphForces } from "./graph-model";

export type GraphMode = "graph" | "stars";

export interface GraphSettings {
  /** The flat graph, or the animated star system. */
  mode: GraphMode;
  design: GraphDesign;
  showLabels: boolean;
  showEdges: boolean;
  depth: number;
  forces: GraphForces;
}

const BREADTH = [
  { depth: 1, label: "Top" },
  { depth: 2, label: "More" },
  { depth: 3, label: "Most" },
];

function ToolButton({ icon: Icon, label, onClick, pressed }: { icon: LucideIcon; label: string; onClick: () => void; pressed?: boolean }) {
  return (
    <Hint label={label} side="top">
      <Button
        variant="ghost"
        size="icon"
        onClick={onClick}
        aria-label={label}
        aria-pressed={pressed}
        className={pressed ? "bg-accent text-foreground" : "text-muted-foreground"}
      >
        <Icon aria-hidden />
      </Button>
    </Hint>
  );
}

export function GraphToolbar({
  settings,
  onSettings,
  breadthApplies,
  onReset,
}: {
  settings: GraphSettings;
  onSettings: (s: GraphSettings) => void;
  /** Whether the current scope lists more items at a higher breadth. */
  breadthApplies: boolean;
  onReset: () => void;
}) {
  const set = (patch: Partial<GraphSettings>) => onSettings({ ...settings, ...patch });
  const force = (patch: Partial<GraphForces>) => set({ forces: { ...settings.forces, ...patch } });

  return (
    <div className="flex items-center gap-1" role="toolbar" aria-label="Graph view" data-tour="graph-toolbar">
      <div className="flex gap-0.5 rounded-xl border border-border bg-muted/50 p-0.5">
        {(["stars", "graph"] as const).map((mode) => {
          const Icon = mode === "stars" ? Orbit : Share2;
          const label = mode === "stars" ? "Star view" : "Graph view";
          return (
            <Button key={mode} variant="ghost" size="sm" aria-label={label} aria-pressed={settings.mode === mode}
              onClick={() => set({ mode })}
              className="gap-1.5 rounded-[9px] px-2.5 text-muted-foreground aria-pressed:bg-background aria-pressed:text-foreground aria-pressed:shadow-sm">
              <Icon aria-hidden /><span className="hidden min-[445px]:inline">{label}</span>
            </Button>
          );
        })}
      </div>
      <Popover>
        <Hint label="Graph settings" side="bottom">
          <PopoverTrigger render={<Button variant="ghost" size="icon" aria-label="Graph settings" className="text-muted-foreground" />}>
            <SlidersHorizontal aria-hidden />
          </PopoverTrigger>
        </Hint>
        <PopoverContent side="bottom" align="end" sideOffset={8} className="max-h-[min(85dvh,var(--available-height))] w-76 max-w-[95vw] gap-0 overflow-y-auto rounded-2xl p-4">
          <PopoverTitle className="font-semibold">Graph settings</PopoverTitle>

          <Section title="Design">
            <RadioGroup aria-label="Graph design" value={settings.design} className="grid-cols-2"
              onValueChange={(design) => { if (design === "atlas" || design === "iris") set({ design }); }}>
              {(["atlas", "iris"] as const).map((design) => {
                const Icon = design === "atlas" ? Layers : ScanEye;
                return (
                  <Label key={design} className="cursor-pointer gap-2 rounded-xl border border-border px-2.5 py-3 has-data-checked:border-primary/40 has-data-checked:bg-accent">
                    <Icon className="size-4" aria-hidden />
                    {design === "atlas" ? "Atlas" : "Iris"}
                    <RadioGroupItem value={design} className="ml-auto" />
                  </Label>
                );
              })}
            </RadioGroup>
            <p className="mt-1.5 text-xs text-muted-foreground">
              {settings.design === "atlas" ? "Explore groups around projects and main topics." : "Follow connections around one central node."}
            </p>
          </Section>

          <Section title="Display">
            <Row label="Labels" htmlFor="graph-labels">
              <Switch id="graph-labels" checked={settings.showLabels} onCheckedChange={(v) => set({ showLabels: v })} />
            </Row>
            <Row label="Connections" htmlFor="graph-edges">
              <Switch id="graph-edges" checked={settings.showEdges} onCheckedChange={(v) => set({ showEdges: v })} />
            </Row>
          </Section>

          <Section title="Items per group">
            <RadioGroup
              aria-label="Items per group"
              value={settings.depth}
              onValueChange={(depth) => set({ depth: depth as number })}
              disabled={!breadthApplies}
              className="flex gap-4"
            >
              {BREADTH.map((b) => (
                <Label key={b.depth} className="font-normal has-data-disabled:cursor-not-allowed has-data-disabled:opacity-50">
                  <RadioGroupItem value={b.depth} />
                  {b.label}
                </Label>
              ))}
            </RadioGroup>
            <p className="mt-1.5 text-xs text-muted-foreground">
              {breadthApplies
                ? "How many topics, sources and chunks to show."
                : "Applies inside a project, topic or source."}
            </p>
          </Section>

          <Section title="Layout">
            <ForceSlider label="Spacing" value={settings.forces.repel} min={200} max={4000} step={100} onChange={(v) => force({ repel: v })} />
            <ForceSlider label="Node padding" value={settings.forces.collide} min={2} max={60} step={2} onChange={(v) => force({ collide: v })} />
            <ForceSlider label="Gravity" value={settings.forces.centerStrength} min={0} max={0.3} step={0.01} onChange={(v) => force({ centerStrength: v })} />
          </Section>

          <Button variant="link" size="xs" onClick={onReset} className="mt-4 self-start px-0 text-muted-foreground hover:text-foreground">
            Reset to defaults
          </Button>
        </PopoverContent>
      </Popover>
    </div>
  );
}

function Section({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <section className="mt-4">
      <h3 className="mb-1.5 text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">{title}</h3>
      {children}
    </section>
  );
}

function Row({ label, htmlFor, children }: { label: string; htmlFor: string; children: React.ReactNode }) {
  return (
    <div className="flex items-center justify-between py-1">
      <Label htmlFor={htmlFor} className="font-normal">{label}</Label>
      {children}
    </div>
  );
}

function ForceSlider({ label, value, min, max, step, onChange }: {
  label: string; value: number; min: number; max: number; step: number; onChange: (v: number) => void;
}) {
  const labelId = useId();
  return (
    <div className="space-y-2.5 py-1">
      <Label id={labelId} className="font-normal">{label}</Label>
      <Slider
        aria-labelledby={labelId}
        value={[value]}
        min={min}
        max={max}
        step={step}
        onValueChange={(v) => onChange(Array.isArray(v) ? v[0] : (v as number))}
      />
    </div>
  );
}

export function GraphControls({ onZoom, onFit, onRelayout, paused, onPause }: {
  onZoom: (ratio: number) => void;
  onFit: () => void;
  onRelayout: () => void;
  paused: boolean;
  onPause?: () => void;
}) {
  return (
    <div className="flex items-center gap-0.5 rounded-xl border border-border bg-card/95 p-1 shadow-lg">
      {onPause && <ToolButton icon={paused ? Play : Pause} label={paused ? "Resume motion" : "Pause motion"} onClick={onPause} />}
      <ToolButton icon={Shuffle} label="Re-run layout" onClick={onRelayout} />
      <Separator orientation="vertical" className="mx-1 data-vertical:h-4" />
      <ToolButton icon={ZoomOut} label="Zoom out" onClick={() => onZoom(1 / 1.3)} />
      <ToolButton icon={ZoomIn} label="Zoom in" onClick={() => onZoom(1.3)} />
      <ToolButton icon={Maximize} label="Fit to view" onClick={onFit} />
    </div>
  );
}
