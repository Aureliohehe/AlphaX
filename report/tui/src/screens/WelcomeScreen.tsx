import React, { useMemo } from 'react';
import { Box, Text } from 'ink';
import {
  LinesView,
  clipStyledLine,
  line,
  span,
  spansWidth,
  twoSided,
  type StyledLine,
  type StyledSpan,
} from '../components/quant/lines.js';
import { buildHeaderTextLines } from '../components/header-lines.js';
import { TOO_SMALL_COLUMNS, alignCell, displayWidth, truncateDisplay } from '../layout.js';
import type { Theme } from '../theme.js';
import {
  BRAND_LOGO_COMPACT_LINES,
  BRAND_LOGO_LINES,
  BRAND_TAGLINE,
  SYMBOLS,
} from '../symbols.js';
import type { SessionPreset } from '../session/presets.js';
import { buildSessionComposerLines } from '../session/builders.js';
import { RESEARCH_SUGGESTIONS } from '../welcome.js';

function centered(spans: StyledSpan[], width: number): StyledLine {
  const used = spansWidth(spans);
  const left = Math.max(0, Math.floor((width - used) / 2));
  const right = Math.max(0, width - used - left);
  return line(
    span(' '.repeat(left), 'muted'),
    ...spans,
    span(' '.repeat(right), 'muted'),
  );
}

function brandLogoLines(compact: boolean, width: number): StyledLine[] {
  const source = compact ? BRAND_LOGO_COMPACT_LINES : BRAND_LOGO_LINES;
  return source.map((row) => {
    const markIndex = row.indexOf(SYMBOLS.brand);
    if (markIndex < 0) {
      return centered([span(row, 'accent', true)], width);
    }
    const before = row.slice(0, markIndex);
    const after = row.slice(markIndex + SYMBOLS.brand.length);
    const spans: StyledSpan[] = [];
    if (before) spans.push(span(before, 'accent', true));
    spans.push(span(SYMBOLS.brand, 'strong', true));
    if (after) spans.push(span(after, 'accent', true));
    return centered(spans, width);
  });
}

function suggestionLine(
  index: number,
  selected: boolean,
  width: number,
  titleWidth: number,
  showDescription: boolean,
): StyledLine {
  const item = RESEARCH_SUGGESTIONS[index]!;
  const marker = selected ? `${SYMBOLS.selected} ` : '  ';
  const titleColor = selected ? 'strong' : 'foreground';
  const bg = selected ? 'surface' : undefined;
  const content: StyledLine = line(
    span('  ', 'muted', false, bg),
    span(marker, 'accent', true, bg),
    span(alignCell(item.title, titleWidth, 'left'), titleColor, selected, bg),
  );
  if (showDescription) {
    const descWidth = Math.max(4, width - 4 - titleWidth - 2);
    content.spans.push(
      span('  ', 'muted', false, bg),
      span(truncateDisplay(item.description, descWidth), 'secondary', false, bg),
    );
  }
  if (!selected) return clipStyledLine(content, width);
  const used = spansWidth(content.spans);
  content.spans.push(span(' '.repeat(Math.max(0, width - used)), 'secondary', false, 'surface'));
  return content;
}

export function WelcomeScreen({
  store,
  query,
  selected,
  creating,
  message,
  columns,
  heightRows = null,
  theme,
  preset,
  sessionsCount = 0,
}: {
  store: string;
  query: string;
  selected: number;
  creating: boolean;
  message: string | null;
  columns: number;
  heightRows?: number | null;
  theme: Theme;
  preset: SessionPreset;
  sessionsCount?: number;
}) {
  const contentWidth = Math.min(Math.max(28, columns - 6), 72);
  const safeSelected = RESEARCH_SUGGESTIONS.length === 0
    ? 0
    : Math.min(Math.max(0, selected), RESEARCH_SUGGESTIONS.length - 1);
  const startYear = preset.config.train_start.slice(0, 4);
  const endYear = preset.config.train_end.slice(0, 4);
  const scope = preset.available ? `${preset.name} · ${startYear}–${endYear}` : 'no local data';
  const headerLines = useMemo(() => buildHeaderTextLines({
    width: Math.max(8, columns - 2),
    mode: 'Ready',
    modeRole: 'success',
    workspace: store,
    scope,
  }), [columns, store, scope]);
  const compactLogo = columns < 72 || (heightRows !== null && heightRows > 0 && heightRows < 26);
  const welcomeHint = query
    ? 'Enter 以该问题开始研究 · Esc 清空'
    : 'Enter 开始研究 · ↑↓ 选择研究任务 · 输入自定义问题';
  const composerLines = useMemo(() => buildSessionComposerLines({
    width: contentWidth,
    draft: query,
    focus: 'composer',
    running: false,
    cancelling: false,
    suggestions: [],
    suggestionIndex: 0,
    overlayOpen: false,
    message: creating ? '正在创建会话并校验数据指纹，请稍候…' : null,
    lastError: !creating ? message : null,
    scrollNotice: null,
    exitArmed: false,
    placeholder: 'Describe your research question...',
    idleHint: welcomeHint,
  }), [contentWidth, query, creating, message, welcomeHint]);

  if (columns < TOO_SMALL_COLUMNS) {
    return (
      <Box width={columns} height={heightRows ?? undefined} paddingX={1} backgroundColor={theme.colors.background}>
        <Text color={theme.colors.warning}>终端过小（至少 32 列）</Text>
      </Box>
    );
  }

  const titleWidth = Math.min(
    Math.max(...RESEARCH_SUGGESTIONS.map((item) => displayWidth(item.title)), 8),
    Math.max(8, contentWidth - 8),
  );
  const showDescription = contentWidth >= 54;
  const bodyLines: StyledLine[] = [
    ...brandLogoLines(compactLogo, contentWidth),
    centered([span('AlphaX', 'strong', true)], contentWidth),
    centered([span(BRAND_TAGLINE, 'secondary')], contentWidth),
    { spans: [] },
    line(span('START RESEARCH', 'heading', true)),
  ];
  RESEARCH_SUGGESTIONS.forEach((_, index) => {
    bodyLines.push(suggestionLine(index, index === safeSelected, contentWidth, titleWidth, showDescription));
  });
  bodyLines.push({ spans: [] });

  const leftFooter: StyledSpan[] = [
    span(preset.display.model, 'strong'),
    span(' · ', 'muted'),
    span('Ready', 'success'),
    span(' · ', 'muted'),
    span(`${preset.name} local`, 'secondary'),
  ];
  const sessionsHint = sessionsCount > 0 ? `Tab Sessions (${sessionsCount}) · ` : '';
  const rightText = (columns - 2) >= 112
    ? `↑↓ Select · Enter Start · ${sessionsHint}Ctrl+N · ? Help · Ctrl+C Quit`
    : (columns - 2) >= 86
      ? `Enter Start · ${sessionsHint}Ctrl+N · ? Help`
      : (columns - 2) >= 72
        ? (sessionsCount > 0 ? 'Tab Sessions · Ctrl+N · ?' : 'Enter Start · Ctrl+N · ? Help')
        : '? Help';
  const statusLine = twoSided(leftFooter, [span(rightText, 'secondary')], Math.max(8, columns - 2));

  return (
    <Box
      flexDirection="column"
      width={columns}
      height={heightRows !== null && heightRows > 0 ? heightRows : undefined}
      backgroundColor={theme.colors.background}
    >
      <Box flexDirection="column" width={columns}>
        <Box flexDirection="column" paddingX={1} width={columns}>
          <LinesView lines={headerLines} theme={theme} />
        </Box>
        <Text color={theme.colors.border}>{SYMBOLS.horizontalRule.repeat(columns)}</Text>
      </Box>
      <Box
        flexDirection="column"
        width={columns}
        flexGrow={1}
        justifyContent="center"
        alignItems="center"
        paddingX={1}
      >
        <Box flexDirection="column" width={contentWidth}>
          <LinesView lines={bodyLines} theme={theme} />
          <LinesView lines={composerLines} theme={theme} />
        </Box>
      </Box>
      <Box flexDirection="column" width={columns} paddingX={1}>
        <LinesView lines={[statusLine]} theme={theme} />
      </Box>
    </Box>
  );
}
