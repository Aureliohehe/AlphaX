import React from 'react';
import { Box } from 'ink';
import { alignCell, truncateDisplay, wrapDisplay } from '../../layout.js';
import type { Theme } from '../../theme.js';
import { LinesView, fillLineBackground, line, span, type StyledLine } from './lines.js';
import type { ArtifactType, ResearchArtifactData } from './types.js';

export function artifactTypeLabel(type: ArtifactType): string {
  if (type === 'csv') return 'CSV';
  if (type === 'python') return 'PY';
  if (type === 'report') return 'MD';
  if (type === 'json') return 'JSON';
  return 'FILE';
}

export interface ArtifactListOptions {
  width: number;
  selectedIndex?: number | null;
  active?: boolean;
  compact?: boolean;
  title?: string;
}

export function buildArtifactListLines(
  artifacts: ResearchArtifactData[],
  options: ArtifactListOptions,
): StyledLine[] {
  const { width, selectedIndex = 0, active = false, compact = false, title = 'ARTIFACTS' } = options;
  const lines: StyledLine[] = [
    line(
      span(title, 'heading', true),
      span(`  ${artifacts.length}${active ? ' · ↑↓ Enter' : ''}`, 'secondary'),
    ),
  ];
  if (artifacts.length === 0) {
    lines.push(line(span('暂无研究产物', 'secondary')));
    return lines;
  }
  const safeSelected = selectedIndex === null || selectedIndex === undefined
    ? null
    : Math.min(Math.max(0, selectedIndex), artifacts.length - 1);
  const prefixWidth = 2 + 4 + 1;
  const showSummary = !compact && width >= 58;
  const nameW = showSummary
    ? Math.max(14, Math.min(24, Math.floor((width - prefixWidth) * 0.42)))
    : Math.max(8, width - prefixWidth);
  artifacts.forEach((artifact, index) => {
    const selected = index === safeSelected;
    const row = line(
      span(selected ? '› ' : '  ', selected ? 'accent' : 'muted', selected),
      span(alignCell(artifactTypeLabel(artifact.type), 4, 'left'), 'secondary'),
      span(' ', 'secondary'),
      span(alignCell(truncateDisplay(artifact.name, nameW), nameW, 'left'), selected ? 'accent' : 'foreground', selected),
    );
    if (showSummary && artifact.summary) {
      const used = prefixWidth + nameW;
      const remaining = width - used - 2;
      if (remaining >= 8) {
        row.spans.push(span(`  ${truncateDisplay(artifact.summary, remaining)}`, 'secondary'));
      }
    }
    if (active && selected) {
      lines.push(fillLineBackground(row, width, 'border'));
    } else {
      lines.push(row);
    }
  });
  return lines;
}

export function buildArtifactPreviewLines(
  artifact: ResearchArtifactData,
  options: { width: number; simulated?: boolean },
): StyledLine[] {
  const { width, simulated = true } = options;
  const lines: StyledLine[] = [];
  const title = line(span('ARTIFACT PREVIEW', 'heading', true));
  if (simulated) {
    title.spans.push(span('  ', 'secondary'), span('SIMULATED', 'warning'));
  }
  lines.push(title);
  lines.push(line(
    span(`${artifactTypeLabel(artifact.type)} `, 'secondary'),
    span(artifact.name, 'strong', true),
    artifact.size ? span(` · ${artifact.size}`, 'muted') : span('', 'muted'),
  ));
  if (artifact.path) {
    lines.push(line(span(`路径 ${truncateDisplay(artifact.path, Math.max(8, width - 5))}`, 'muted')));
  }
  if (artifact.summary) {
    for (const text of wrapDisplay(artifact.summary, width)) {
      lines.push(line(span(text, 'muted')));
    }
  }
  lines.push({ spans: [] });
  const preview = artifact.preview ?? '（暂无预览）';
  for (const rawLine of preview.split('\n')) {
    if (rawLine === '') {
      lines.push({ spans: [] });
      continue;
    }
    for (const wrapped of wrapDisplay(rawLine, width)) {
      const heading = rawLine.startsWith('#') || rawLine.startsWith('//');
      lines.push(line(span(wrapped, heading ? 'accent' : 'foreground')));
    }
  }
  return lines;
}

export function ArtifactList({
  artifacts,
  theme,
  width,
  selectedIndex = 0,
  active = false,
  compact = false,
}: {
  artifacts: ResearchArtifactData[];
  theme: Theme;
  width: number;
} & Omit<ArtifactListOptions, 'width'>) {
  const lines = buildArtifactListLines(artifacts, { width, selectedIndex, active, compact });
  return (
    <Box flexDirection="column" width={width}>
      <LinesView lines={lines} theme={theme} />
    </Box>
  );
}

export function ArtifactPreview({
  artifact,
  theme,
  width,
  simulated = true,
}: {
  artifact: ResearchArtifactData;
  theme: Theme;
  width: number;
  simulated?: boolean;
}) {
  const lines = buildArtifactPreviewLines(artifact, { width, simulated });
  return (
    <Box flexDirection="column" width={width}>
      <LinesView lines={lines} theme={theme} />
    </Box>
  );
}
