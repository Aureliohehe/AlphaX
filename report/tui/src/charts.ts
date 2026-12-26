/**
 * Terminal-native charts for Quiet Quant.
 * Pure geometry: no React, no terminal I/O. EquityCurve and tests share this.
 */
export type ChartRole = 'primary' | 'secondary';
export type CellRole = ChartRole | 'blank';

export interface ChartSeries {
  values: number[];
  role: ChartRole;
}

export interface ChartCell {
  char: string;
  role: CellRole;
}

export interface ChartGrid {
  rows: ChartCell[][];
  min: number;
  max: number;
}

const DOT_BITS: Record<string, number[]> = {
  '0,0': [0x01],
  '0,1': [0x02],
  '0,2': [0x04],
  '0,3': [0x40],
  '1,0': [0x08],
  '1,1': [0x10],
  '1,2': [0x20],
  '1,3': [0x80],
};

const BLOCKS = '▁▂▃▄▅▆▇█';

function isValidSeries(values: number[]): boolean {
  return values.length >= 2 && values.every((value) => Number.isFinite(value));
}

function plotLine(
  grid: Uint8Array,
  x0: number,
  y0: number,
  x1: number,
  y1: number,
  width: number,
  height: number,
): void {
  let x = x0;
  let y = y0;
  const dx = Math.abs(x1 - x0);
  const dy = Math.abs(y1 - y0);
  const sx = x0 < x1 ? 1 : -1;
  const sy = y0 < y1 ? 1 : -1;
  let error = dx - dy;
  for (let guard = 0; guard < width * height * 4; guard += 1) {
    if (x >= 0 && x < width && y >= 0 && y < height) {
      grid[y * width + x] = 1;
    }
    if (x === x1 && y === y1) {
      break;
    }
    const doubled = error * 2;
    if (doubled > -dy) {
      error -= dy;
      x += sx;
    }
    if (doubled < dx) {
      error += dx;
      y += sy;
    }
  }
}

/**
 * Render one or two numeric series into a Braille grid (2x4 subpixels/cell).
 * Returns null when no series has at least two finite points so callers can
 * show an honest empty state instead of a fabricated curve.
 */
export function buildBrailleChart(
  series: ChartSeries[],
  width: number,
  height: number,
): ChartGrid | null {
  const usable = series.filter((item) => item.role && isValidSeries(item.values));
  if (usable.length === 0 || width < 2 || height < 1) {
    return null;
  }
  const allValues = usable.flatMap((item) => item.values);
  let min = Math.min(...allValues);
  let max = Math.max(...allValues);
  if (min === max) {
    const pad = Math.abs(min) * 0.01 || 1;
    min -= pad;
    max += pad;
  }
  const pixelWidth = width * 2;
  const pixelHeight = height * 4;
  const grids: Record<ChartRole, Uint8Array> = {
    primary: new Uint8Array(pixelWidth * pixelHeight),
    secondary: new Uint8Array(pixelWidth * pixelHeight),
  };
  for (const item of usable) {
    const values = item.values;
    const span = values.length - 1;
    let previous: { x: number; y: number } | null = null;
    for (let index = 0; index < values.length; index += 1) {
      const x = Math.round((index / span) * (pixelWidth - 1));
      const y = Math.round((1 - (values[index]! - min) / (max - min)) * (pixelHeight - 1));
      const current = { x: Math.max(0, Math.min(pixelWidth - 1, x)), y: Math.max(0, Math.min(pixelHeight - 1, y)) };
      if (previous) {
        plotLine(grids[item.role], previous.x, previous.y, current.x, current.y, pixelWidth, pixelHeight);
      } else {
        grids[item.role][current.y * pixelWidth + current.x] = 1;
      }
      previous = current;
    }
  }
  const rows: ChartCell[][] = [];
  for (let row = 0; row < height; row += 1) {
    const cells: ChartCell[] = [];
    for (let column = 0; column < width; column += 1) {
      let bits = 0;
      let primary = false;
      let secondary = false;
      for (let dx = 0; dx < 2; dx += 1) {
        for (let dy = 0; dy < 4; dy += 1) {
          const gx = column * 2 + dx;
          const gy = row * 4 + dy;
          const index = gy * pixelWidth + gx;
          if (grids.primary[index]) {
            bits |= DOT_BITS[`${dx},${dy}`]![0]!;
            primary = true;
          }
          if (grids.secondary[index]) {
            bits |= DOT_BITS[`${dx},${dy}`]![0]!;
            secondary = true;
          }
        }
      }
      if (bits === 0) {
        cells.push({ char: ' ', role: 'blank' });
      } else {
        cells.push({
          char: String.fromCodePoint(0x2800 + bits),
          role: primary ? 'primary' : secondary ? 'secondary' : 'blank',
        });
      }
    }
    rows.push(cells);
  }
  return { rows, min, max };
}

export function sparkline(values: number[], width?: number): string {
  const finite = values.filter((value) => Number.isFinite(value));
  if (finite.length === 0) {
    return '';
  }
  let samples = finite;
  if (width && width > 0 && finite.length > width) {
    samples = [];
    for (let index = 0; index < width; index += 1) {
      const at = Math.round((index / (width - 1 || 1)) * (finite.length - 1));
      samples.push(finite[at]!);
    }
  }
  const min = Math.min(...samples);
  const max = Math.max(...samples);
  if (min === max) {
    return BLOCKS[3]!.repeat(samples.length);
  }
  return samples
    .map((value) => BLOCKS[Math.max(0, Math.min(BLOCKS.length - 1, Math.round(((value - min) / (max - min)) * (BLOCKS.length - 1))))]!)
    .join('');
}

/** Fixed-width progress bar using only width-1 block glyphs. */
export function progressBar(fraction: number, width: number): string {
  if (width <= 0) {
    return '';
  }
  const clamped = Number.isFinite(fraction) ? Math.max(0, Math.min(1, fraction)) : 0;
  const filled = Math.round(clamped * width);
  return `${'█'.repeat(filled)}${'░'.repeat(width - filled)}`;
}
