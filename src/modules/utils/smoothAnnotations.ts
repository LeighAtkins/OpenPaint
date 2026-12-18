// One reusable surface per size class, never a bitmap retained by each annotation.
const surfaces = new Map<number, CanvasRenderingContext2D>();
const installed = new WeakSet<object>();

function surfaceFor(width: number, height: number) {
  if (!Number.isFinite(width + height)) return;
  const w = 2 ** Math.ceil(Math.log2(Math.max(64, width)));
  const h = 2 ** Math.ceil(Math.log2(Math.max(64, height)));
  if (w > 4096 || h > 4096 || w * h > 4194304) return;
  const key = w * h <= 262144 ? 0 : 1;
  let brush = surfaces.get(key);
  if (!brush) {
    brush = document.createElement('canvas').getContext('2d') ?? undefined;
    if (!brush) return;
    surfaces.set(key, brush);
  }
  if (brush.canvas.width < w || brush.canvas.height < h) {
    const nextWidth = Math.max(w, brush.canvas.width);
    const nextHeight = Math.max(h, brush.canvas.height);
    const fits = nextWidth * nextHeight <= (key ? 4194304 : 262144);
    brush.canvas.width = fits ? nextWidth : w;
    brush.canvas.height = fits ? nextHeight : h;
  }
  brush.clearRect(0, 0, width, height);
  return brush;
}

// Fabric stores object geometry in local coordinates. Render at the final device
// pixel origin so panning by a fraction of a pixel doesn't snap the annotation.
export function smoothAnnotation(obj: any) {
  if (!obj || installed.has(obj)) return;
  const text = ['text', 'i-text', 'textbox'].includes(obj.type);
  const curve =
    obj.type === 'path' &&
    !obj.isHighlighter &&
    obj.path?.some((segment: unknown[]) => segment[0] === 'C' || segment[0] === 'Q');
  if (!text && !curve) return;
  const method = text ? '_render' : '_renderStroke';
  const render = obj[method];
  if (typeof render !== 'function') return;
  installed.add(obj);
  obj.objectCaching = false;
  obj[method] = function (ctx: CanvasRenderingContext2D) {
    if (
      this.shadow ||
      (this.path && text) ||
      this.isEditing ||
      !ctx.getTransform ||
      ctx.globalCompositeOperation !== 'source-over' ||
      (!text && (!this.stroke || !this._renderPathCommands))
    ) {
      return render.call(this, ctx);
    }
    const { a, b, c, d, e, f } = ctx.getTransform();
    const pad = (this.strokeWidth || 0) + (text ? this.fontSize * 0.5 : 0);
    const w = this.width / 2 + pad;
    const h = this.height / 2 + pad;
    const dx = Math.abs(a) * w + Math.abs(c) * h + 2;
    const dy = Math.abs(b) * w + Math.abs(d) * h + 2;
    const x = Math.floor(e - dx);
    const y = Math.floor(f - dy);
    const width = Math.ceil(e + dx) - x;
    const height = Math.ceil(f + dy) - y;
    const factor = 2;
    const brush = surfaceFor(width * factor, height * factor);
    if (!brush || !('filter' in brush)) return render.call(this, ctx);
    brush.save();
    try {
      brush.setTransform(
        a * factor,
        b * factor,
        c * factor,
        d * factor,
        (e - x) * factor,
        (f - y) * factor
      );
      // Soften coverage by 0.4 device pixels before the 2:1 reduction.
      brush.filter = 'blur(0.8px)';
      if (!text) this._renderPathCommands(brush);
      render.call(this, brush);
    } finally {
      brush.restore();
    }
    ctx.save();
    ctx.resetTransform();
    ctx.imageSmoothingEnabled = true;
    ctx.imageSmoothingQuality = 'medium';
    ctx.drawImage(brush.canvas, 0, 0, width * factor, height * factor, x, y, width, height);
    ctx.restore();
  };
}
