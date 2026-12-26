import React, { useEffect, useState } from 'react';
import { Box, Text, useInput } from 'ink';
import type { TuiController } from '../controller.js';
import {
  DEFAULT_RATIO,
  TOO_SMALL_COLUMNS,
  canSplit as canSplitColumns,
  resolveInspectorSplit,
} from '../layout.js';
import type { Theme } from '../theme.js';
import { SYMBOLS } from '../symbols.js';
import { LinesView } from '../components/quant/lines.js';
import { evaluationCards, type EvaluationCard } from '../view.js';
import type { ExperimentSummary, ResearchPlan } from '../bridge/protocol.js';
import { useSpinnerFrame } from '../animation.js';
import {
  buildSessionComposerLines,
  buildSessionHeaderLines,
  buildSessionInspectorLines,
  buildSessionStatusLines,
  buildSessionTranscriptLines,
  type SessionFocus,
  type SessionSuggestion,
} from '../session/builders.js';

export interface SessionScreenProps {
  controller: TuiController;
  theme: Theme;
  store: string;
  columns: number;
  rows?: number | null;
  draft: string;
  message: string | null;
  visibleTurns: number;
  expandedTools: boolean;
  sidebarOpen: boolean;
  selectedEval: number;
  focus: SessionFocus;
  suggestions: SessionSuggestion[];
  suggestionIndex: number;
  overlayOpen: boolean;
  exitArmed: boolean;
  scrollResetKey: number;
  pendingPlan?: ResearchPlan | null;
  experiments?: ExperimentSummary[];
}

export function SessionScreen({
  controller,
  theme,
  store,
  columns,
  rows = null,
  draft,
  message,
  visibleTurns,
  expandedTools,
  sidebarOpen,
  selectedEval,
  focus,
  suggestions,
  suggestionIndex,
  overlayOpen,
  exitArmed,
  scrollResetKey,
  pendingPlan,
  experiments,
}: SessionScreenProps) {
  const [scrollTop, setScrollTop] = useState(0);
  const [followTail, setFollowTail] = useState(true);
  const spinnerFrame = useSpinnerFrame(controller.running || controller.cancelling);

  useEffect(() => {
    setFollowTail(true);
    setScrollTop(0);
  }, [scrollResetKey, controller.currentSessionId]);

  const show = controller.show;
  const live = controller.live;
  const canSplit = canSplitColumns(columns);
  const split = canSplit && sidebarOpen ? resolveInspectorSplit(columns, DEFAULT_RATIO) : null;
  const transcriptPaneWidth = split ? split.chat : columns;
  const transcriptInnerWidth = Math.max(8, transcriptPaneWidth - 2);
  const inspectorInnerWidth = split ? Math.max(8, split.panel - 2) : Math.max(8, columns - 2);

  const headerLines = buildSessionHeaderLines({
    width: Math.max(8, columns - 2),
    show,
    store,
  });
  const statusLines = buildSessionStatusLines({
    width: Math.max(8, columns - 2),
    show,
    running: controller.running,
    cancelling: controller.cancelling,
    live,
  });
  const transcriptLines = buildSessionTranscriptLines({
    width: transcriptInnerWidth,
    show,
    live,
    running: controller.running,
    cancelling: controller.cancelling,
    visibleTurns,
    selectedEval,
    expandedTools,
    spinnerFrame,
  });

  const baseComposer = buildSessionComposerLines({
    width: Math.max(8, columns - 2),
    draft,
    focus,
    running: controller.running,
    cancelling: controller.cancelling,
    suggestions,
    suggestionIndex,
    overlayOpen,
    message,
    lastError: controller.lastError,
    scrollNotice: null,
    exitArmed,
  });
  const bodyHeight = rows !== null && rows > 0
    ? Math.max(3, rows - 3 - baseComposer.length - 1)
    : null;
  const maxScroll = bodyHeight !== null ? Math.max(0, transcriptLines.length - bodyHeight) : 0;
  const effectiveScroll = bodyHeight !== null
    ? Math.min(followTail ? maxScroll : scrollTop, maxScroll)
    : 0;
  const visibleTranscriptLines = bodyHeight !== null
    ? transcriptLines.slice(effectiveScroll, effectiveScroll + bodyHeight)
    : transcriptLines;
  const hiddenBelow = bodyHeight !== null
    ? Math.max(0, transcriptLines.length - effectiveScroll - visibleTranscriptLines.length)
    : 0;
  const scrollNotice = !followTail && hiddenBelow > 0
    ? `↓ 下方还有 ${hiddenBelow} 行 · PgDn 查看`
    : null;
  const composerLines = scrollNotice === null
    ? baseComposer
    : buildSessionComposerLines({
      width: Math.max(8, columns - 2),
      draft,
      focus,
      running: controller.running,
      cancelling: controller.cancelling,
      suggestions,
      suggestionIndex,
      overlayOpen,
      message,
      lastError: controller.lastError,
      scrollNotice,
      exitArmed,
    });

  const cards: EvaluationCard[] = evaluationCards(show);
  const inspectorLines = split
    ? buildSessionInspectorLines({
      width: inspectorInnerWidth,
      height: bodyHeight ?? 30,
      show,
      live,
      running: controller.running,
      cancelling: controller.cancelling,
      focus,
      selectedEval,
      expandedTools,
      store,
      pad: bodyHeight !== null,
      spinnerFrame,
      pendingPlan,
      experiments,
    })
    : [];

  useInput((_value, key) => {
    if (bodyHeight === null) return;
    let delta = 0;
    const page = Math.max(4, Math.floor(bodyHeight / 2));
    if (key.upArrow) delta = -1;
    else if (key.downArrow) delta = 1;
    else if (key.pageUp) delta = -page;
    else if (key.pageDown) delta = page;
    if (delta === 0) return;
    const current = followTail ? maxScroll : Math.min(scrollTop, maxScroll);
    const next = Math.max(0, Math.min(maxScroll, current + delta));
    setScrollTop(next);
    setFollowTail(next >= maxScroll);
  }, { isActive: focus === 'transcript' && !overlayOpen && columns >= TOO_SMALL_COLUMNS });

  if (columns < TOO_SMALL_COLUMNS) {
    return (
      <Box width={columns} padding={1}>
        <Text color={theme.colors.warning}>终端过小（至少 32 列）</Text>
      </Box>
    );
  }

  return (
    <Box
      flexDirection="column"
      width={columns}
      height={rows !== null && rows > 0 ? rows : undefined}
      backgroundColor={theme.colors.background}
    >
      <Box flexDirection="column" width={columns}>
        <Box flexDirection="column" paddingX={1} width={columns}>
          <LinesView lines={headerLines} theme={theme} />
        </Box>
        <Text color={theme.colors.border}>{SYMBOLS.horizontalRule.repeat(columns)}</Text>
      </Box>
      <Box flexDirection="row" width={columns} height={bodyHeight !== null ? bodyHeight : undefined}>
        <Box
          flexDirection="column"
          width={transcriptPaneWidth}
          height={bodyHeight !== null ? bodyHeight : undefined}
          paddingX={1}
        >
          <LinesView lines={visibleTranscriptLines} theme={theme} />
        </Box>
        {split ? (
          <>
            <Box width={1} flexShrink={0} />
            <Box
              flexDirection="column"
              width={split.panel}
              height={bodyHeight !== null ? bodyHeight : undefined}
              paddingX={1}
              backgroundColor={theme.colors.surface}
            >
              <LinesView lines={inspectorLines} theme={theme} />
            </Box>
          </>
        ) : null}
      </Box>
      <Box flexDirection="column" width={columns} paddingX={1}>
        <LinesView lines={composerLines} theme={theme} />
      </Box>
      <Box flexDirection="column" width={columns} paddingX={1}>
        <LinesView lines={statusLines} theme={theme} />
      </Box>
    </Box>
  );
}

export function sessionEvaluationCount(controller: TuiController): number {
  return evaluationCards(controller.show).length;
}
