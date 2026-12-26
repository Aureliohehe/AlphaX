import assert from 'node:assert/strict';
import test from 'node:test';
import {
  LiveTurn,
  applyLiveEvent,
  evaluationCards,
  liveText,
  parseSlashCommand,
  projectTurns,
  sanitizeTerminalText,
  sessionRows,
  statusLine,
} from '../src/view.js';

const SHOW = {
  id: 's1',
  branch: { id: 'main', name: 'main' },
  branches: [{ id: 'main', name: 'main', head_turn_id: 2 }],
  scope: { universe: 'csi300', as_of: '2023-01-10' },
  model: { name: 'test-model', base_url: '' },
  turns: [
    {
      id: 1,
      prompt: 'Compare \x1b[31mvolatility\x1b[0m',
      answer: 'Use \x1b]0;bad\x07window 20\n第二行',
      status: 'completed',
      reason: null,
      events: [
        { id: 1, kind: 'tool_started', data: { id: 'c1', name: 'validate_expression', arguments: '{"expression": {"op": "feature"}}' } },
        { id: 2, kind: 'tool_finished', data: { id: 'c1', name: 'validate_expression', output: { ok: true, result: { ok: 1 } } } },
        { id: 3, kind: 'context_compacted', data: { through_turn_id: 1, covered_turns: 2, mode: 'model' } },
      ],
    },
    { id: 2, prompt: 'Second', answer: null, status: 'failed', reason: 'Model stream failed', events: [] },
  ],
  evaluations: [
    {
      evaluation_id: 'e1', status: 'completed', attempts: 1, reason: null,
      pair: {
        control: { op: 'negate', input: { op: 'ts_std', feature: 'return_5d', window: 2 } },
        variant: { op: 'negate', input: { op: 'ts_std', feature: 'return_5d', window: 5 } },
      },
      result: {
        horizons: {
          '1d': { sample: { paired_rows: 12, paired_sessions: 4 }, control: { rank_ic: 0.01, rank_icir: 0.2 }, variant: { rank_ic: 0.03, rank_icir: 0.4 }, variant_minus_control: { rank_ic: 0.02 }, reason: null },
          '5d': { sample: { paired_rows: 8, paired_sessions: 2 }, control: { rank_ic: 0.0, rank_icir: 0.1 }, variant: { rank_ic: 0.01, rank_icir: 0.2 }, variant_minus_control: { rank_ic: 0.01 }, reason: 'No common session' },
        },
      },
    },
    {
      evaluation_id: 'e2', status: 'unavailable', attempts: 1,
      reason: 'Published evaluation artifact is missing',
      pair: { control: { op: 'feature', feature: 'return_5d' }, variant: { op: 'negate', input: { op: 'feature', feature: 'return_5d' } } },
      result: null,
    },
    {
      evaluation_id: 'e3', status: 'failed', attempts: 1,
      reason: 'Pinned panel fingerprint changed',
      pair: { control: { op: 'feature', feature: 'return_5d' }, variant: { op: 'negate', input: { op: 'feature', feature: 'return_5d' } } },
      result: null,
    },
  ],
};

test('sanitizer strips ANSI OSC C1 and control characters preserving layout', () => {
  const raw = 'a\x1b[31mred\x1b[0m\tb\nx\x1b]0;window title\x07y\x1b]52;c;c2VjcmV0\x1b\\z\x00\x07\x08\x1b[?25l\u009b2Jq';
  assert.equal(sanitizeTerminalText(raw), 'ared\tb\nxyzq');
  assert.equal(sanitizeTerminalText('truncated\x1b]0;title'), 'truncated');
  assert.equal(sanitizeTerminalText('carriage\rreturn'), 'carriagereturn');
});

test('turns project tool cards compaction and sanitized content', () => {
  const turns = projectTurns(SHOW as never);
  assert.equal(turns.length, 2);
  const [first, second] = turns;
  assert.equal(first.turnId, 1);
  assert.equal(first.prompt, 'Compare volatility');
  assert.equal(first.answer, 'Use window 20\n第二行');
  assert.equal(first.tools.length, 1);
  assert.equal(first.tools[0].id, 'c1');
  assert.match(first.tools[0].output ?? '', /"ok": true/);
  assert.equal(first.compactions.length, 1);
  assert.equal(second.status, 'failed');
  assert.equal(second.reason, 'Model stream failed');
  assert.equal(second.answer, null);
});

test('live projection accumulates deltas, tools and terminal state', () => {
  let live = new LiveTurn('Q');
  const events = [
    { kind: 'run_started', data: { as_of: '2023-01-10' } },
    { kind: 'model_started', data: { number: 1 } },
    { kind: 'text_delta', data: { text: 'Hello \x1b[31mred' } },
    { kind: 'text_delta', data: { text: ' 世界' } },
    { kind: 'tool_started', data: { id: 't1', name: 'list_features', arguments: '{}' } },
    { kind: 'tool_finished', data: { id: 't1', name: 'list_features', output: { ok: true, result: { x: 1 } } } },
    { kind: 'context_compacted', data: { covered_turns: 3, mode: 'model' } },
    { kind: 'run_finished', data: { status: 'cancelled', reason: 'Run cancelled', model_calls: 1, tool_calls: 1 } },
  ];
  for (const event of events) {
    live = applyLiveEvent(live, event);
  }
  assert.equal(liveText(live), 'Hello red 世界');
  assert.equal(live.status, 'cancelled');
  assert.equal(live.reason, 'Run cancelled');
  assert.equal(live.modelCalls, 1);
  assert.equal(live.toolCalls, 1);
  assert.equal(live.tools.length, 1);
  assert.equal(live.tools[0].status, 'completed');
  assert.match(live.tools[0].output ?? '', /"x": 1/);
  assert.equal(live.compactions.length, 1);
});

test('evaluation cards expose metrics, unavailable and retry flags', () => {
  const cards = new Map(evaluationCards(SHOW as never).map((card) => [card.evaluationId, card]));
  const completed = cards.get('e1')!;
  assert.equal(completed.status, 'completed');
  assert.equal(completed.unavailable, false);
  assert.equal(completed.canStart, false);
  assert.match(completed.control, /ts_std/);
  assert.equal(completed.horizons['1d'].pairedRows, 12);
  assert.equal(completed.horizons['1d'].delta!.rank_ic, 0.02);
  assert.equal(completed.horizons['5d'].reason, 'No common session');
  const unavailable = cards.get('e2')!;
  assert.equal(unavailable.unavailable, true);
  assert.equal(unavailable.canStart, false);
  assert.match(unavailable.reason ?? '', /artifact is missing/);
  const failed = cards.get('e3')!;
  assert.equal(failed.canStart, true);
  assert.equal(failed.canRetry, true);
});

test('session rows and status line are terminal-safe and slash commands are recognized', () => {
  const rows = sessionRows([
    { id: 'b', scope: { universe: 'us' }, created_at: '2026-01-02T00:00:00Z', model: { name: 'm', base_url: 'https://secret.example/v1' } },
    { id: 'a', scope: { universe: 'csi300' }, created_at: '2026-01-01T00:00:00Z', model: { name: 'm2', base_url: '' } },
  ]);
  assert.deepEqual(rows.map((row) => row.sessionId), ['b', 'a']);
  assert.equal(rows[0]!.universe, 'us');
  assert.doesNotMatch(rows[0]!.detail, /secret\.example/);
  assert.match(rows[1]!.label, /csi300/);
  const line = statusLine(SHOW as never, { running: true, cancelling: true, live: new LiveTurn('Q', { status: 'running', modelCalls: 2, toolCalls: 3 }), sidebarOpen: true, columns: 120 });
  assert.match(line, /main/);
  assert.match(line, /正在取消/);
  assert.match(line, /2/);
  assert.match(line, /3/);
  assert.equal(parseSlashCommand('/help'), '/help');
  assert.equal(parseSlashCommand('/unknown'), null);
  assert.equal(parseSlashCommand(' /theme '), '/theme');
});
