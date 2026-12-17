import type { Island, SimNode } from "./graph-model";

const TAU = Math.PI * 2;
type Pen = CanvasRenderingContext2D;

export function prominent(n: SimNode): boolean {
  return n.iris || n.island?.hub === n || !!n.node.hub || !!n.node.focus;
}

function circle(ctx: Pen, x: number, y: number, r: number) {
  ctx.beginPath();
  ctx.arc(x, y, r, 0, TAU);
  ctx.stroke();
}

/** Flat badges keep their shape at any zoom. Use the same ink on the
 * brightest project colours in both themes. */
export function drawBadge(ctx: Pen, n: SimNode, alpha: number) {
  ctx.save();
  ctx.globalAlpha = alpha;
  ctx.translate(n.x, n.y);
  ctx.scale(n.r / 20, n.r / 20);
  ctx.fillStyle = "#0b172a";
  ctx.beginPath();
  ctx.arc(0, 0, 17.8, 0, TAU);
  ctx.fill();
  ctx.strokeStyle = "#f4faff";
  ctx.lineWidth = 1.65;
  ctx.lineJoin = "round";
  if (n.iris) {
    circle(ctx, 0, 0, 5);
    ctx.beginPath();
    ctx.ellipse(0, 0, 12, 8, 0, 0, TAU);
    ctx.stroke();
    ctx.strokeStyle = "#72deff";
    circle(ctx, 0, 0, 14.5);
  } else if (n.node.kind === "project") {
    ctx.beginPath();
    ctx.moveTo(-9, -7);
    ctx.lineTo(-2, -7);
    ctx.lineTo(1, -4);
    ctx.lineTo(9, -4);
    ctx.lineTo(9, 7);
    ctx.lineTo(-9, 7);
    ctx.closePath();
    ctx.stroke();
  } else {
    for (let i = 0; i < 3; i++) {
      const a = i * TAU / 3 - Math.PI / 2;
      ctx.beginPath();
      ctx.moveTo(0, 0);
      ctx.lineTo(6 * Math.cos(a), 6 * Math.sin(a));
      ctx.stroke();
      circle(ctx, 8.5 * Math.cos(a), 8.5 * Math.sin(a), 2.5);
    }
  }
  ctx.restore();
}

/** Flat maps use world coordinates. Star view passes the already-projected
 * positions, including camera rotation, so rings follow the same nodes. */
export function drawIslands(ctx: Pen, islands: Island[], opacity: number, screen?: Float32Array) {
  ctx.save();
  for (const { hub, members } of islands) {
    if (members.length < 2) continue;
    let left = Infinity, right = -Infinity, top = Infinity, bottom = -Infinity;
    for (const n of members) {
      const i = n.index! * 3;
      const x = screen ? screen[i] : n.x, y = screen ? screen[i + 1] : n.y;
      if (screen && x < -1e4) continue;
      const r = screen ? screen[i + 2] : n.r;
      left = Math.min(left, x - r);
      right = Math.max(right, x + r);
      top = Math.min(top, y - r);
      bottom = Math.max(bottom, y + r);
    }
    if (left === Infinity) continue;
    const x = (left + right) / 2, y = (top + bottom) / 2;
    const pad = screen ? 19 : 32;
    const rx = (right - left) * 0.57 + pad, ry = (bottom - top) * 0.57 + pad;
    ctx.fillStyle = ctx.strokeStyle = hub.node.color;
    ctx.lineWidth = screen ? 0.85 : 1.5;
    ctx.beginPath();
    ctx.ellipse(x, y, rx, ry, 0, 0, TAU);
    ctx.globalAlpha = opacity * (screen ? 0.2 : 0.42);
    ctx.stroke();
    if (screen) {
      ctx.globalAlpha = opacity * 0.52;
      ctx.beginPath();
      const angle = hub.index! * 2.4;
      for (const a of [angle, angle + Math.PI]) {
        ctx.moveTo(x + (rx + 6) * Math.cos(a), y + (ry + 6) * Math.sin(a));
        ctx.ellipse(x, y, rx + 6, ry + 6, 0, a, a + 0.86);
      }
      ctx.stroke();
    } else {
      ctx.globalAlpha = opacity * 0.075;
      ctx.fill();
      ctx.globalAlpha = opacity * 0.16;
      for (const step of [7, 14, 21]) {
        ctx.beginPath();
        ctx.ellipse(x, y, rx - step, ry - step, 0, 0, TAU);
        ctx.stroke();
      }
    }
  }
  ctx.restore();
}

/** Paint the static part of the eye once. Only the iris, the moving arcs
 * and the pointer offset need to change while the star system turns. */
export function eyeFrame(): HTMLCanvasElement {
  const canvas = document.createElement("canvas");
  canvas.width = canvas.height = 512;
  const ctx = canvas.getContext("2d")!;
  ctx.translate(256, 256);
  const glow = ctx.createRadialGradient(0, 0, 70, 0, 0, 250);
  glow.addColorStop(0, "#27ddffa0");
  glow.addColorStop(0.35, "#137cff3a");
  glow.addColorStop(1, "#0b97ff00");
  ctx.fillStyle = glow;
  ctx.fillRect(-256, -256, 512, 512);
  ctx.lineWidth = 1.6;
  for (const tilt of [-0.51, 0.69, -0.13]) {
    ctx.strokeStyle = tilt > 0 ? "#a892ffbe" : "#71deffae";
    ctx.beginPath();
    ctx.ellipse(0, 0, 220, 95, tilt, 0, TAU);
    ctx.stroke();
  }
  ctx.strokeStyle = "#78dafa";
  circle(ctx, 0, 0, 144);
  ctx.beginPath();
  for (let i = 0; i < 100; i++) {
    const a = i * TAU / 100, d = i % 5 ? 154 : 164;
    ctx.moveTo(148 * Math.cos(a), 148 * Math.sin(a));
    ctx.lineTo(d * Math.cos(a), d * Math.sin(a));
  }
  ctx.stroke();
  ctx.setLineDash([2, 6]);
  circle(ctx, 0, 0, 122);
  return canvas;
}

export function drawEye(ctx: Pen, frame: HTMLCanvasElement, iris: HTMLImageElement, time: number, gazeX: number, gazeY: number) {
  ctx.drawImage(frame, -3.2, -3.2, 6.4, 6.4);
  ctx.strokeStyle = "#9ceeff";
  ctx.lineWidth = 0.055;
  circle(ctx, 0, 0, 1.025);
  ctx.save();
  ctx.clip();
  ctx.drawImage(iris, -1.08 + gazeX * 0.08, -1.08 + gazeY * 0.08, 2.16, 2.16);
  ctx.restore();
  ctx.rotate(-time * 0.18);
  for (let i = 0; i < 3; i++) {
    ctx.rotate(TAU / 3);
    ctx.beginPath();
    ctx.arc(0, 0, 1.22, 0, 1.61);
    ctx.stroke();
    circle(ctx, 1.22, 0, 0.036);
  }
}
