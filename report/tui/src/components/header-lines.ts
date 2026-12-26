import { displayWidth, truncateMiddle } from '../layout.js';
import { SYMBOLS } from '../symbols.js';
import { span, twoSided, type StyledLine, type StyledSpan } from './quant/lines.js';

export interface HeaderOptions {
  width: number;
  mode: string;
  workspace: string;
  scope: string;
}

export function buildHeaderTextLines(options: HeaderOptions): StyledLine[] {
  const { width, mode, workspace, scope } = options;
  const compact = width < 62;
  const left1: StyledSpan[] = [
    span(SYMBOLS.brand, 'accent', true),
    span(' AlphaX', 'foreground', true),
  ];
  if (!compact) {
    left1.push(span('  quant research', 'muted'));
  }
  const right1 = [span(`${SYMBOLS.dot} `, 'accent'), span(mode, 'accent')];
  const line1 = twoSided(left1, right1, width);
  const compactScope = scope.split('·')[0]!.trim();
  const scopeText = width < 52 ? compactScope : scope;
  const right2 = [span(scopeText, 'muted')];
  const maxLeft = Math.max(8, width - displayWidth(scopeText) - 1);
  const workspaceText = truncateMiddle(workspace, maxLeft);
  const line2 = twoSided([span(workspaceText, 'muted')], right2, width);
  return [line1, line2];
}
