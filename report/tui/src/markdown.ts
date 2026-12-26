import { displayWidth } from './layout.js';
import { span, type StyledLine, type StyledSpan } from './components/quant/lines.js';
import { SYMBOLS } from './symbols.js';

/** Wrap styled runs to a fixed width, preserving styles per run. */
export function wrapStyledRuns(runs: StyledSpan[], width: number): StyledLine[] {
  if (width <= 0) return [{ spans: [] }];
  const lines: StyledLine[] = [];
  let current: StyledSpan[] = [];
  let used = 0;
  const pushCurrent = () => {
    lines.push({ spans: current });
    current = [];
    used = 0;
  };
  for (const run of runs) {
    let buffer = '';
    const flush = () => {
      if (buffer) {
        current.push({ ...run, text: buffer });
        buffer = '';
      }
    };
    for (const char of run.text) {
      if (char === '\n') {
        flush();
        pushCurrent();
        continue;
      }
      const charWidth = displayWidth(char);
      if (used + charWidth > width && (current.length > 0 || buffer)) {
        flush();
        pushCurrent();
      }
      buffer += char;
      used += charWidth;
    }
    flush();
  }
  if (current.length > 0 || lines.length === 0) {
    lines.push({ spans: current });
  }
  return lines;
}

function parseInlineMarkdown(text: string): StyledSpan[] {
  const result: StyledSpan[] = [];
  const pattern = /\*\*(.+?)\*\*|`(.+?)`/g;
  let last = 0;
  let match: RegExpExecArray | null;
  while ((match = pattern.exec(text)) !== null) {
    if (match.index > last) {
      result.push(span(text.slice(last, match.index), 'foreground'));
    }
    if (match[1] !== undefined) {
      result.push(span(match[1], 'foreground', true));
    } else if (match[2] !== undefined) {
      result.push(span(match[2], 'accent'));
    }
    last = match.index + match[0].length;
  }
  if (last < text.length) {
    result.push(span(text.slice(last), 'foreground'));
  }
  return result.length > 0 ? result : [span(text, 'foreground')];
}

export function renderMarkdownLines(text: string, width: number): StyledLine[] {
  const lines: StyledLine[] = [];
  for (const rawLine of text.split('\n')) {
    if (rawLine.trim() === '') {
      lines.push({ spans: [] });
      continue;
    }
    const heading = /^(#{1,3})\s+(.*)$/.exec(rawLine);
    if (heading) {
      const headingText = heading[2]!;
      const headingRuns = parseInlineMarkdown(headingText).map((item) => ({ ...item, bold: true }));
      lines.push(...wrapStyledRuns(headingRuns, width));
      continue;
    }
    if (rawLine.startsWith('- ')) {
      const body = rawLine.slice(2);
      const wrapped = wrapStyledRuns(parseInlineMarkdown(body), Math.max(4, width - 2));
      wrapped.forEach((item, index) => {
        lines.push({
          spans: [span(index === 0 ? `${SYMBOLS.bullet} ` : '  ', 'muted'), ...item.spans],
        });
      });
      continue;
    }
    lines.push(...wrapStyledRuns(parseInlineMarkdown(rawLine), width));
  }
  return lines;
}
