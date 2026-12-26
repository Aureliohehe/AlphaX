import React from 'react';
import { Box } from 'ink';
import { SYMBOLS, RUNNING_FRAMES } from '../../symbols.js';
import { alignCell, displayWidth, truncateDisplay, wrapDisplay } from '../../layout.js';
import type { Theme } from '../../theme.js';
import {
  LinesView,
  clipStyledLine,
  line,
  span,
  type ColorRole,
  type StyledLine,
} from './lines.js';
import type { AgentStatus, PipelineAgent } from './types.js';

export function agentStatusGlyph(status: AgentStatus, spinnerFrame = 0): string {
  if (status === 'completed') return SYMBOLS.completed;
  if (status === 'running') {
    const frame = Math.abs(Math.trunc(spinnerFrame)) % RUNNING_FRAMES.length;
    return RUNNING_FRAMES[frame]!;
  }
  if (status === 'failed') return SYMBOLS.failed;
  if (status === 'cancelled') return SYMBOLS.cancelled;
  return SYMBOLS.pending;
}

export function agentStatusRole(status: AgentStatus): ColorRole {
  if (status === 'completed') return 'success';
  if (status === 'running') return 'accent';
  if (status === 'failed') return 'error';
  if (status === 'cancelled') return 'warning';
  return 'muted';
}

export interface AgentPipelineOptions {
  width: number;
  expanded?: boolean;
  spinnerFrame?: number;
}

export function buildAgentPipelineLines(
  agents: PipelineAgent[],
  options: AgentPipelineOptions,
): StyledLine[] {
  const { width, expanded = false, spinnerFrame = 0 } = options;
  if (agents.length === 0) {
    return [line(span('RESEARCH PIPELINE', 'heading', true)), line(span('暂无 Agent 任务', 'secondary'))];
  }
  const done = agents.filter((agent) => agent.status === 'completed').length;
  const lines: StyledLine[] = [
    line(
      span('RESEARCH PIPELINE', 'heading', true),
      span(`  ${done}/${agents.length} completed`, 'secondary'),
    ),
  ];
  const nameWidth = Math.max(...agents.map((agent) => displayWidth(agent.name)), 8);
  for (const agent of agents) {
    const statusRole = agentStatusRole(agent.status);
    const metaParts: string[] = [];
    if (agent.summary) metaParts.push(agent.summary);
    else if (agent.candidates !== undefined) metaParts.push(`${agent.candidates} candidates`);
    if (agent.elapsedLabel) metaParts.push(agent.elapsedLabel);
    const meta = metaParts.join(` ${SYMBOLS.separator} `);
    const row = line(
      span(`${agentStatusGlyph(agent.status, spinnerFrame)} `, statusRole, agent.status === 'running'),
      span(alignCell(agent.name, nameWidth, 'left'), agent.status === 'pending' ? 'muted' : 'strong', agent.status === 'running'),
      span(`  ${meta}`, 'secondary'),
    );
    lines.push(clipStyledLine(row, width));
    if (agent.reason && (agent.status === 'failed' || agent.status === 'cancelled')) {
      const reasonLines = wrapDisplay(`原因：${agent.reason}`, Math.max(8, width - 4));
      for (const reasonLine of reasonLines) {
        lines.push(clipStyledLine(line(span(`    ${reasonLine}`, agent.status === 'failed' ? 'error' : 'warning')), width));
      }
    }
    if (expanded && agent.detail) {
      const detailLines = wrapDisplay(`↳ ${agent.detail}`, Math.max(8, width - 4));
      for (const detailLine of detailLines) {
        lines.push(clipStyledLine(line(span(`    ${detailLine}`, 'secondary')), width));
      }
    }
  }
  return lines;
}

export function AgentPipeline({
  agents,
  theme,
  width,
  expanded = false,
}: {
  agents: PipelineAgent[];
  theme: Theme;
  width: number;
  expanded?: boolean;
}) {
  const lines = buildAgentPipelineLines(agents, { width, expanded });
  return (
    <Box flexDirection="column" width={width}>
      <LinesView lines={lines} theme={theme} />
    </Box>
  );
}
