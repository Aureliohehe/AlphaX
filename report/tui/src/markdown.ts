import { displayWidth } from './layout.js';
import { span, type StyledLine, type StyledSpan } from './components/quant/lines.js';
import { SYMBOLS } from './symbols.js';

/** Wrap styled runs to a fixed width, keeping Latin words intact and preserving styles. */
export function wrapStyledRuns(runs: StyledSpan[], width: number): StyledLine[] {
  if (width <= 0) return [{ spans: [] }];
  interface StyledChar {
    char: string;
    color?: StyledSpan['color'];
    bold?: boolean;
    background?: StyledSpan['background'];
  }
  const chars: StyledChar[] = [];
  for (const run of runs) {
    for (const char of run.text) {
      chars.push({ char, color: run.color, bold: run.bold, background: run.background });
    }
  }
  // Tokenize into words / spaces / single CJK characters while retaining style.
  const tokens: StyledChar[][] = [];
  let index = 0;
  const isWordChar = (char: string) => /[A-Za-z0-9_./:%+\-]/.test(char);
  while (index < chars.length) {
    const current = chars[index]!;
    if (current.char === '\n') {
      tokens.push([current]);
      index += 1;
      continue;
    }
    if (isWordChar(current.char)) {
      const token: StyledChar[] = [];
      while (index < chars.length && isWordChar(chars[index]!.char)) {
        token.push(chars[index]!);
        index += 1;
      }
      tokens.push(token);
    } else if (/\s/.test(current.char)) {
      const token: StyledChar[] = [];
      while (index < chars.length && /\s/.test(chars[index]!.char) && chars[index]!.char !== '\n') {
        token.push(chars[index]!);
        index += 1;
      }
      tokens.push(token);
    } else {
      tokens.push([current]);
      index += 1;
    }
  }
  const toLine = (lineChars: StyledChar[]): StyledLine => {
    const spans: StyledSpan[] = [];
    for (const item of lineChars) {
      const last = spans[spans.length - 1];
      if (last && last.color === item.color && last.bold === item.bold && last.background === item.background) {
        last.text += item.char;
      } else {
        spans.push(span(item.char, item.color, item.bold, item.background));
      }
    }
    return { spans };
  };
  const lines: StyledLine[] = [];
  let currentChars: StyledChar[] = [];
  let used = 0;
  const tokenWidth = (token: StyledChar[]) => token.reduce((sum, item) => sum + displayWidth(item.char), 0);
  const pushLine = () => {
    while (currentChars.length > 0 && /\s/.test(currentChars[currentChars.length - 1]!.char)) {
      currentChars.pop();
    }
    lines.push(toLine(currentChars));
    currentChars = [];
    used = 0;
  };
  for (const token of tokens) {
    if (token.length === 1 && token[0]!.char === '\n') {
      pushLine();
      continue;
    }
    const total = tokenWidth(token);
    if (total <= width) {
      if (used + total > width && currentChars.length > 0) {
        pushLine();
      }
      const onlySpace = token.every((item) => /\s/.test(item.char));
      if (currentChars.length === 0 && onlySpace) continue;
      currentChars.push(...token);
      used += total;
    } else {
      if (currentChars.length > 0) pushLine();
      for (const item of token) {
        const charWidth = displayWidth(item.char);
        if (used + charWidth > width && currentChars.length > 0) pushLine();
        currentChars.push(item);
        used += charWidth;
      }
    }
  }
  if (currentChars.length > 0 || lines.length === 0) {
    lines.push(toLine(currentChars));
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
