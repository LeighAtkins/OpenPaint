/** Extract geometry from a Baidu redraw without mounting generated SVG markup. */
export function readVectorFaces(xml: string, width: number, height: number) {
  const root = new DOMParser().parseFromString(xml, 'image/svg+xml').documentElement;
  if (root.localName !== 'svg') throw Error('Choose an SVG redraw of this photo.');
  const box = (root.getAttribute('viewBox') || '').trim().split(/[ ,]+/).map(Number);
  if (box.length !== 4 || !box.every(Number.isFinite) || box[2]! <= 0 || box[3]! <= 0)
    throw Error('The redraw needs a valid viewBox.');
  const scale = Math.min(box[2]! / width, box[3]! / height);
  const dw = width * scale,
    dh = height * scale;
  const dx = box[0]! + (box[2]! - dw) / 2,
    dy = box[1]! + (box[3]! - dh) / 2;
  const faces: { group: string; points: number[][] }[] = [];
  const seen = new Set<string>();
  const defs = new Map(Array.from(root.querySelectorAll('[id]'), e => [e.id, e]));
  function visit(node: Element, group: string, fill: string) {
    if (
      faces.length >= 64 ||
      ['transform', 'clip-path', 'mask', 'filter', 'style'].some(k => node.hasAttribute(k))
    )
      return;
    fill = node.getAttribute('fill') || fill;
    if (node.localName === 'svg' || node.localName === 'g') {
      if (node.id) group = group ? group + '/' + node.id : node.id;
      if (/shadow|background|texture|fabric-contours|details|feet|legs/i.test(group)) return;
      for (const child of node.children) visit(child, group, fill);
      return;
    }
    if (node.localName === 'use') {
      const href =
        node.getAttribute('href') || node.getAttributeNS('http://www.w3.org/1999/xlink', 'href');
      const target = href?.startsWith('#') && defs.get(href.slice(1));
      if (
        target &&
        ['path', 'ellipse'].includes(target.localName) &&
        !node.hasAttribute('x') &&
        !node.hasAttribute('y')
      )
        visit(target, group, fill);
      return;
    }
    if (fill === 'none') return;
    let data = node.getAttribute('d') || '';
    if (node.localName === 'ellipse') {
      const [x, y, a, b] = ['cx', 'cy', 'rx', 'ry'].map(k => Number(node.getAttribute(k)));
      if (!a || !b) return;
      data = `M${x! - a} ${y}a${a} ${b} 0 1 0 ${2 * a} 0a${a} ${b} 0 1 0 ${-2 * a} 0z`;
    } else if (node.localName !== 'path') return;
    const key = group + '|' + data;
    if (
      !/z\s*$/i.test(data) ||
      (data.match(/m/gi) || []).length !== 1 ||
      seen.has(key) ||
      data.length > 32000
    )
      return;
    seen.add(key);
    const geom = document.createElementNS('http://www.w3.org/2000/svg', 'path');
    geom.setAttribute('d', data);
    const length = geom.getTotalLength();
    if (!Number.isFinite(length) || length <= 0) return;
    const points = Array.from({ length: 120 }, (_, i) => {
      const p = geom.getPointAtLength((length * i) / 120);
      return [+((p.x - dx) / dw).toFixed(5), +((p.y - dy) / dh).toFixed(5)];
    });
    const area =
      Math.abs(
        points.reduce((s, p, i) => {
          const q = points[(i + 1) % points.length]!;
          return s + p[0]! * q[1]! - p[1]! * q[0]!;
        }, 0)
      ) / 2;
    if (area > 0.012 && area < 0.76 && points.every(p => p.every(v => v > -0.06 && v < 1.06)))
      faces.push({ group: group.slice(0, 120), points });
  }
  visit(root, '', 'black');
  if (!faces.length) throw Error('This redraw contains no supported closed fabric faces.');
  return faces;
}
