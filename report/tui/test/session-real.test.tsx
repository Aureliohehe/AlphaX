import assert from 'node:assert/strict';
import { mkdtempSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { cleanup, render } from 'ink-testing-library';
import React from 'react';
import test from 'node:test';
import type { BridgeEvent } from '../src/bridge/protocol.js';
import { TuiController, type BridgeLike } from '../src/controller.js';
import { AlphaXTuiApp } from '../src/app.js';
import { getTheme } from '../src/theme.js';
import { plainLines } from '../src/components/quant/lines.js';
import { LiveTurn } from '../src/view.js';
import {
  applySessionArtifactMention,
  buildEvaluationDetailLines,
  buildSessionComposerLines,
  buildSessionHistoryLines,
  buildSessionInspectorLines,
  buildSessionTranscriptLines,
  evaluationArtifacts,
  sessionSuggestions,
} from '../src/session/builders.js';

const tick = (ms = 0) => new Promise<void>((resolve) => setTimeout(resolve, ms));

function makeShow(): Record<string, unknown> {
  return {
    id: 'session-abc123456789',
    branch: { id: 'main', name: 'main', head_turn_id: 2 },
    branches: [
      { id: 'main', name: 'main', head_turn_id: 2 },
      { id: 'branch-a', name: '窗口 A', head_turn_id: 1 },
    ],
    scope: {
      market: 'cn',
      universe: 'CSI 300',
      as_of: '2025-06-30',
      windows: { train: ['2019-01-02', '2022-12-30'] },
      features: Array.from({ length: 42 }, (_, index) => `feature_${index}`),
      data_version: 'abcdef1234567890',
    },
    model: { name: 'deepseek-chat', base_url: '' },
    turns: [
      {
        id: 1,
        prompt: '筛选低波动因子并检查换手稳定性',
        answer: '我先检查可用字段，然后比较 `-ts_std(return_5d, 2)` 与 `-ts_std(return_5d, 5)` 的配对表现。\n\n- 训练期诊断\n- 关注 ICIR 与换手\n\n**结论** 样本外回测需另行运行。',
        status: 'completed',
        reason: null,
        started_at: '2025-06-30T08:12:00Z',
        events: [
          { id: 1, kind: 'model_finished', data: { finish_reason: 'tool_calls', usage: { prompt_tokens: 900, completion_tokens: 80, total_tokens: 980 } } },
          { id: 2, kind: 'tool_started', data: { id: 'c1', name: 'list_features', arguments: '{}' } },
          { id: 3, kind: 'tool_finished', data: { id: 'c1', name: 'list_features', output: { ok: true, result: { as_of: '2025-06-30', features: ['return_5d', 'turnover_20d', 'volatility_20d'] } } } },
          { id: 4, kind: 'tool_started', data: { id: 'c2', name: 'validate_expression', arguments: '{"expression":{"op":"negate","input":{"op":"ts_std","feature":"return_5d","window":2}}}' } },
          { id: 5, kind: 'tool_finished', data: { id: 'c2', name: 'validate_expression', output: { ok: true, result: { rendered: '-ts_std(return_5d, 2)', features: ['return_5d'] } } } },
          { id: 6, kind: 'context_compacted', data: { covered_turns: 2, mode: 'model' } },
          { id: 7, kind: 'run_finished', data: { status: 'completed', model_calls: 2, tool_calls: 2 } },
        ],
      },
      {
        id: 2,
        prompt: '比较 window 2 和 window 5',
        answer: '已提交配对诊断，等待你执行评估。',
        status: 'completed',
        reason: null,
        started_at: '2025-06-30T08:15:00Z',
        events: [
          { id: 8, kind: 'model_finished', data: { finish_reason: 'tool_calls', usage: { prompt_tokens: 1200, completion_tokens: 90, total_tokens: 1290 } } },
          { id: 9, kind: 'tool_started', data: { id: 'c3', name: 'submit_pair_evaluation', arguments: '{"control":{"op":"negate","input":{"op":"ts_std","feature":"return_5d","window":2}},"variant":{"op":"negate","input":{"op":"ts_std","feature":"return_5d","window":5}}}' } },
          { id: 10, kind: 'tool_finished', data: { id: 'c3', name: 'submit_pair_evaluation', output: { ok: true, result: { evaluation_id: 'e1a2b3c4d5e6f7a8', status: 'queued', attempts: 0 } } } },
          { id: 11, kind: 'run_finished', data: { status: 'completed', model_calls: 2, tool_calls: 1 } },
        ],
      },
    ],
    evaluations: [
      {
        evaluation_id: 'e1a2b3c4d5e6f7a8', status: 'completed', attempts: 1, reason: null,
        pair: {
          control: { op: 'negate', input: { op: 'ts_std', feature: 'return_5d', window: 2 } },
          variant: { op: 'negate', input: { op: 'ts_std', feature: 'return_5d', window: 5 } },
        },
        result: {
          horizons: {
            '1d': {
              sample: { paired_rows: 420, paired_sessions: 84 },
              control: { rank_ic: 0.0123, rank_icir: 0.45, turnover: 0.31 },
              variant: { rank_ic: 0.0180, rank_icir: 0.62, turnover: 0.35 },
              variant_minus_control: { rank_ic: 0.0057, rank_icir: 0.17, turnover: 0.04 },
              reason: null,
            },
            '5d': {
              sample: { paired_rows: 380, paired_sessions: 76 },
              control: { rank_ic: 0.0201, rank_icir: 0.51, turnover: 0.28 },
              variant: { rank_ic: 0.0250, rank_icir: 0.48, turnover: 0.33 },
              variant_minus_control: { rank_ic: 0.0049, rank_icir: -0.03, turnover: 0.05 },
              reason: null,
            },
          },
        },
      },
      {
        evaluation_id: 'e2b3c4d5e6f7a8b9', status: 'failed', attempts: 1, reason: 'Simulated evaluation failure',
        pair: {
          control: { op: 'negate', input: { op: 'ts_std', feature: 'return_5d', window: 2 } },
          variant: { op: 'negate', input: { op: 'ts_std', feature: 'return_5d', window: 5 } },
        },
        result: null,
      },
      {
        evaluation_id: 'e3c4d5e6f7a8b9c0', status: 'unavailable', attempts: 1,
        reason: 'Published evaluation artifact is missing',
        pair: {
          control: { op: 'feature', feature: 'return_5d' },
          variant: { op: 'negate', input: { op: 'feature', feature: 'return_5d' } },
        },
        result: null,
      },
      {
        evaluation_id: 'e4d5e6f7a8b9c0d1', status: 'completed', attempts: 1, reason: null,
        pair: {
          control: { op: 'negate', input: { op: 'ts_std', feature: 'return_5d', window: 2 } },
          variant: { op: 'negate', input: { op: 'ts_std', feature: 'return_5d', window: 9 } },
        },
        result: {
          horizons: {
            '1d': {
              sample: { paired_rows: 400, paired_sessions: 80 },
              control: { rank_ic: 0.0110, rank_icir: 0.40, turnover: 0.32 },
              variant: { rank_ic: 0.0140, rank_icir: 0.50, turnover: 0.33 },
              variant_minus_control: { rank_ic: 0.0030, rank_icir: 0.10, turnover: 0.01 },
              reason: null,
            },
            '5d': {
              sample: { paired_rows: 360, paired_sessions: 72 },
              control: { rank_ic: 0.0180, rank_icir: 0.45, turnover: 0.30 },
              variant: { rank_ic: 0.0210, rank_icir: 0.42, turnover: 0.31 },
              variant_minus_control: { rank_ic: 0.0030, rank_icir: -0.03, turnover: 0.01 },
              reason: null,
            },
          },
        },
      },
    ],
  };
}

class SessionBridge implements BridgeLike {
  handlers = new Set<(event: BridgeEvent) => void>();
  calls: Array<{ method: string; params: Record<string, unknown> }> = [];
  show = makeShow();
  lastError: string | null = null;
  closed = false;

  onEvent(handler: (event: BridgeEvent) => void): () => void {
    this.handlers.add(handler);
    return () => this.handlers.delete(handler);
  }

  emit(event: BridgeEvent): void {
    for (const handler of this.handlers) handler(event);
  }

  async request<T = unknown>(method: string, params: Record<string, unknown> = {}): Promise<T> {
    this.calls.push({ method, params });
    if (method === 'list_sessions') return [] as T;
    if (method === 'open_session' || method === 'refresh' || method === 'switch_branch') {
      return { show: this.show, externalBusy: false, lastError: this.lastError } as T;
    }
    if (method === 'send') return { requestId: params.requestId } as T;
    if (method === 'cancel') return { cancelled: true } as T;
    if (method === 'start_evaluation' || method === 'retry_evaluation') {
      return { evaluationId: params.evaluationId } as T;
    }
    if (method === 'close') {
      this.closed = true;
      return {} as T;
    }
    throw new Error(`unexpected ${method}`);
  }

  async close(): Promise<void> {
    this.closed = true;
  }
}

function tempPrefs(): { path: string; cleanup: () => void } {
  const root = mkdtempSync(join(tmpdir(), 'alphax-real-session-'));
  return {
    path: join(root, 'tui.json'),
    cleanup: () => rmSync(root, { recursive: true, force: true }),
  };
}

async function type(instance: ReturnType<typeof render>, text: string) {
  for (const char of text) {
    instance.stdin.write(char);
    await tick(1);
  }
}

async function key(instance: ReturnType<typeof render>, value: string, wait = 20) {
  instance.stdin.write(value);
  await tick(wait);
}

async function renderReal(props: Record<string, unknown> = {}) {
  const bridge = new SessionBridge();
  let counter = 0;
  const controller = new TuiController(bridge, { requestIdFactory: () => `req-${++counter}` });
  await controller.openSession('session-abc123456789');
  const prefs = tempPrefs();
  const instance = render(
    <AlphaXTuiApp
      controller={controller}
      store="/tmp/research-store"
      uiTheme={getTheme('quiet-quant')}
      prefsPath={prefs.path}
      env={{ TERM: 'xterm-256color', XDG_CONFIG_HOME: prefs.path.replace(/\/tui\.json$/, '') }}
      columns={160}
      rows={40}
      {...props}
    />,
  );
  await tick(20);
  return { bridge, controller, instance, prefs };
}

test.afterEach(() => cleanup());

test('real session transcript projects turns, tools, markdown and honest evaluation metrics', () => {
  const base = {
    width: 96,
    show: makeShow() as never,
    live: null,
    running: false,
    cancelling: false,
    visibleTurns: 20,
    selectedEval: 0,
    expandedTools: false,
  };
  const lines = buildSessionTranscriptLines(base);
  const text = plainLines(lines);
  assert.match(text, /◆ You · \d{2}:\d{2}/);
  assert.match(text, /α AlphaX Agent · Research summary · #1/);
  assert.match(text, /结论 样本外回测需另行运行。/);
  assert.match(text, /✓ list_features/);
  assert.match(text, /3 approved fields/);
  assert.match(text, /✓ validate_expression/);
  assert.match(text, /-ts_std\(return_5d, 2\)/);
  assert.match(text, /✓ submit_pair_evaluation/);
  assert.match(text, /e1a2b3c4 · queued/);
  assert.match(text, /context compacted.*covered 2 turns/);
  assert.match(text, /RESEARCH RESULT\s+2\/4 completed · viewing 1\/4 · e1a2b3c4 · training-only/);
  const resultHeading = lines.find((entry) => plainLines([entry]).includes('RESEARCH RESULT'));
  assert.ok(resultHeading?.spans.some((part) => part.background === 'surface'));
  assert.match(text, /EVALUATION e1a2b3c4 · ✓ completed · attempts 1/);
  assert.match(text, /Control\s+-\(ts_std\(return_5d, 2\)\)/);
  assert.match(text, /Variant\s+-\(ts_std\(return_5d, 5\)\)/);
  assert.match(text, /0\.0123/);
  assert.match(text, /0\.0180/);
  assert.match(text, /\+0\.0057/);
  assert.match(text, /31\.0%/);
  assert.match(text, /Sample 420 rows · 84 sessions/);
  assert.match(text, /训练期配对诊断 · 非样本外回测 · 无年化收益 \/ 最大回撤 \/ 净值曲线数据/);
  assert.doesNotMatch(text, /SIMULATED|52\.4%|16\.7%|EQUITY CURVE|BACKTEST/);
  assert.doesNotMatch(text, /"ok": true/);

  const expanded = plainLines(buildSessionTranscriptLines({ ...base, expandedTools: true }));
  assert.match(expanded, /args  \{\}/);
  assert.match(expanded, /fields  return_5d, turnover_20d, volatility_20d/);
  assert.match(expanded, /rendered  -ts_std\(return_5d, 2\)/);
  assert.match(expanded, /out  evaluation e1a2b3c4d5e6f7a8 · status queued · attempts 0/);

  const unavailable = plainLines(buildSessionTranscriptLines({ ...base, selectedEval: 2 }));
  assert.match(unavailable, /EVALUATION e3c4d5e6 · ⊘ unavailable · attempts 1/);
  assert.match(unavailable, /结果不可用：Published evaluation artifact is missing/);
  assert.doesNotMatch(unavailable, /Rank IC/);
  assert.doesNotMatch(unavailable, /0\.0123/);

  const failed = plainLines(buildSessionTranscriptLines({ ...base, selectedEval: 1 }));
  assert.match(failed, /原因：Simulated evaluation failure/);
  assert.match(failed, /Enter 重试该评估/);

  const tail = plainLines(buildSessionTranscriptLines({ ...base, visibleTurns: 1 }));
  assert.match(tail, /已折叠 1 个更早轮次/);
  assert.match(tail, /比较 window 2 和 window 5/);
  assert.doesNotMatch(tail, /筛选低波动因子/);
});

test('real inspector shows scope, experiments, real token usage and evaluation artifacts', () => {
  const inspectorLines = buildSessionInspectorLines({
    width: 38,
    height: 42,
    show: makeShow() as never,
    live: null,
    running: false,
    cancelling: false,
    focus: 'inspector',
    selectedEval: 0,
    expandedTools: false,
    store: '/tmp/research-store',
  });
  const inspector = plainLines(inspectorLines);
  assert.match(inspector, /INSPECTOR\s+Focus/);
  assert.match(inspector, /AGENT STATUS/);
  assert.match(inspector, /Research Agent · Research summary/);
  assert.match(inspector, /model calls 2 · tools 1 · turns 2/);
  assert.match(inspector, /SCOPE/);
  assert.match(inspector, /cn · CSI 300/);
  assert.match(inspector, /as_of 2025-06-30/);
  assert.match(inspector, /train 2019-01-02 – 2022-12-30/);
  assert.match(inspector, /as_of 2025-06-30 · 42 features/);
  assert.match(inspector, /EVALUATIONS\s+4/);
  assert.match(inspector, /› ✓ e1a2b3c4\s+completed\s+viewing/);
  const selectedExperiment = inspectorLines.find((entry) => (
    plainLines([entry]).includes('e1a2b3c4') && plainLines([entry]).includes('viewing')
  ));
  assert.ok(selectedExperiment?.spans.some((part) => part.background === 'border'));
  assert.match(inspector, /e2b3c4d5\s+failed/);
  assert.match(inspector, /e3c4d5e6\s+unavailable\?/);
  assert.match(inspector, /e4d5e6f7\s+completed/);
  assert.match(inspector, /CONTEXT/);
  assert.match(inspector, /tokens 2\.3k/);
  assert.match(inspector, /prompt 2\.1k · completion 170/);
  assert.match(inspector, /compactions 1/);
  assert.match(inspector, /ARTIFACTS\s+2/);
  assert.match(inspector, /result-e1a2b3c4\.json/);
  assert.match(inspector, /result-e4d5e6f7\.json/);
  assert.match(inspector, /RUN/);
  assert.match(inspector, /deepseek-chat · Research/);
  assert.match(inspector, /branch main · session session-/);
  assert.match(inspector, /store \/tmp\/research-store/);

  const live = new LiveTurn('继续验证', {
    status: 'running',
    modelCalls: 1,
    toolCalls: 2,
    tokens: { prompt: 100, completion: 20, total: 120 },
  });
  const runningInspector = plainLines(buildSessionInspectorLines({
    width: 36,
    height: 32,
    show: makeShow() as never,
    live,
    running: true,
    cancelling: false,
    focus: 'composer',
    selectedEval: 0,
    expandedTools: false,
    standalone: true,
    spinnerFrame: 1,
  }));
  assert.match(runningInspector, /INSPECTOR\s+Standalone/);
  assert.match(runningInspector, /◎ Research Agent · Researching/);
  assert.match(runningInspector, /Research Agent · Researching/);
  assert.match(runningInspector, /model calls 1 · tools 2/);
  assert.match(runningInspector, /tokens 2\.4k/);
  assert.match(runningInspector, /Ctrl\+B Back/);
});

test('real history, evaluation detail, suggestions and composer stay honest and width-safe', () => {
  const history = plainLines(buildSessionHistoryLines({
    width: 86,
    show: makeShow() as never,
    selectedIndex: 0,
    expanded: false,
  }));
  assert.match(history, /EXPERIMENT HISTORY\s+4 evaluations/);
  assert.match(history, /e2b3c4d5/);
  assert.match(history, /e3c4d5e6/);
  assert.match(history, /EVALUATION DIFF\s+e4d5e6f7 → e1a2b3c4/);
  assert.match(history, /1d Δ Rank IC/);
  assert.match(history, /\+0\.0057/);
  assert.match(history, /\+0\.0030/);
  assert.match(history, /\+0\.0027/);
  assert.match(history, /Esc Close/);
  assert.doesNotMatch(history, /SIMULATED|annualized|Sharpe/);

  const expandedHistory = plainLines(buildSessionHistoryLines({
    width: 86,
    show: makeShow() as never,
    selectedIndex: 0,
    expanded: true,
  }));
  assert.match(expandedHistory, /Baseline variant/);
  assert.match(expandedHistory, /Current variant/);

  const failedHistory = plainLines(buildSessionHistoryLines({
    width: 86,
    show: makeShow() as never,
    selectedIndex: 1,
    expanded: false,
  }));
  assert.match(failedHistory, /原因：Simulated evaluation failure/);
  assert.doesNotMatch(failedHistory, /EVALUATION DIFF/);

  const single = makeShow();
  single.evaluations = [(single.evaluations as Array<Record<string, unknown>>)[0]!];
  const singleHistory = plainLines(buildSessionHistoryLines({
    width: 86,
    show: single as never,
    selectedIndex: 0,
    expanded: false,
  }));
  assert.match(singleHistory, /需要至少两个已完成实验/);

  const detail = plainLines(buildEvaluationDetailLines({
    evaluationId: 'e1a2b3c4d5e6f7a8',
    status: 'completed',
    attempts: 1,
    reason: null,
    control: '-(ts_std(return_5d, 2))',
    variant: '-(ts_std(return_5d, 5))',
    horizons: {
      '1d': {
        pairedRows: 420, pairedSessions: 84,
        control: { rank_ic: 0.0123, rank_icir: 0.45, turnover: 0.31 },
        variant: { rank_ic: 0.018, rank_icir: 0.62, turnover: 0.35 },
        delta: { rank_ic: 0.0057, rank_icir: 0.17, turnover: 0.04 },
        reason: null,
      },
      '5d': {
        pairedRows: 380, pairedSessions: 76,
        control: { rank_ic: 0.0201, rank_icir: 0.51, turnover: 0.28 },
        variant: { rank_ic: 0.025, rank_icir: 0.48, turnover: 0.33 },
        delta: { rank_ic: 0.0049, rank_icir: -0.03, turnover: 0.05 },
        reason: null,
      },
    },
    unavailable: false,
    canStart: false,
    canRetry: false,
  }, 86));
  assert.match(detail, /EVALUATION DETAIL/);
  assert.match(detail, /e1a2b3c4/);
  assert.match(detail, /Sample 420 rows · 84 sessions/);
  assert.match(detail, /evaluations\/e1a2b3c4d5e6f7a8\/result\.json/);
  assert.match(detail, /Esc \/ Enter Close/);

  const commands = sessionSuggestions('/', makeShow() as never, false);
  assert.ok(commands.some((item) => item.value === '/history'));
  assert.ok(commands.some((item) => item.value === '/artifacts'));
  assert.ok(commands.some((item) => item.value === '/refresh'));
  assert.ok(commands.some((item) => item.value === '/cancel'));
  assert.deepEqual(sessionSuggestions('/hi', makeShow() as never, false).map((item) => item.value), ['/history']);
  assert.equal(sessionSuggestions('/', makeShow() as never, true).length, 0);
  const mentions = sessionSuggestions('review @res', makeShow() as never, false);
  assert.equal(mentions.length, 2);
  assert.equal(mentions[0]?.value, '@result-e1a2b3c4.json');
  assert.equal(applySessionArtifactMention('review @res', '@result-e1a2b3c4.json'), 'review @result-e1a2b3c4.json ');
  assert.equal(evaluationArtifacts(makeShow() as never).length, 2);

  const composer = plainLines(buildSessionComposerLines({
    width: 80,
    draft: '/his',
    focus: 'composer',
    running: false,
    cancelling: false,
    suggestions: sessionSuggestions('/his', makeShow() as never, false),
    suggestionIndex: 0,
    overlayOpen: false,
    message: null,
    lastError: null,
    scrollNotice: null,
    exitArmed: false,
  }));
  assert.match(composer, /› \/history/);
  assert.match(composer, /查看实验历史与差异/);
  assert.match(composer, /Tab 补全/);

  const runningComposer = plainLines(buildSessionComposerLines({
    width: 80,
    draft: 'draft',
    focus: 'composer',
    running: true,
    cancelling: false,
    suggestions: [],
    suggestionIndex: 0,
    overlayOpen: false,
    message: null,
    lastError: null,
    scrollNotice: null,
    exitArmed: false,
  }));
  assert.match(runningComposer, /研究运行中/);
  assert.match(runningComposer, /Ctrl\+C 取消/);

  const scrollComposer = plainLines(buildSessionComposerLines({
    width: 80,
    draft: '',
    focus: 'transcript',
    running: true,
    cancelling: false,
    suggestions: [],
    suggestionIndex: 0,
    overlayOpen: false,
    message: null,
    lastError: null,
    scrollNotice: '↓ 下方还有 12 行 · PgDn 查看',
    exitArmed: false,
  }));
  assert.match(scrollComposer, /↓ 下方还有 12 行/);
});

test('real app supports focus cycle, history/diff overlay, artifact preview and @ completion', async () => {
  const { instance: app, prefs } = await renderReal();
  try {
    await key(app, '\t');
    assert.match(app.lastFrame() ?? '', /滚动转录/);
    await key(app, '\t');
    assert.match(app.lastFrame() ?? '', /INSPECTOR\s+Focus/);
    assert.match(app.lastFrame() ?? '', /选择实验/);
    await key(app, '\t');
    assert.match(app.lastFrame() ?? '', /\/ 命令 · @ 产物/);

    await type(app, '/history');
    await key(app, '\r', 40);
    let frame = app.lastFrame() ?? '';
    assert.match(frame, /EXPERIMENT HISTORY\s+4 evaluations/);
    assert.match(frame, /EVALUATION DIFF\s+e4d5e6f7 → e1a2b3c4/);
    assert.match(frame, /1d Δ Rank IC/);
    await key(app, '\u000f', 30);
    assert.match(app.lastFrame() ?? '', /Baseline variant/);
    await key(app, '\r', 40);
    frame = app.lastFrame() ?? '';
    assert.match(frame, /EVALUATION DETAIL/);
    assert.match(frame, /evaluations\/e1a2b3c4d5e6f7a8\/result\.json/);
    await key(app, '\u001b', 50);
    assert.match(app.lastFrame() ?? '', /EXPERIMENT HISTORY/);
    await key(app, '\u001b', 50);

    await type(app, '@res');
    frame = app.lastFrame() ?? '';
    assert.match(frame, /result-e1a2b3c4\.json/);
    await key(app, '\t', 40);
    assert.match(app.lastFrame() ?? '', /@result-e1a2b3c4\.json/);
    await key(app, '\u0003', 40);
    assert.match(app.lastFrame() ?? '', /已清空草稿/);

    await key(app, '\u0002', 50);
    assert.doesNotMatch(app.lastFrame() ?? '', /EVALUATIONS\s+4/);
    await key(app, '\u0002', 50);
    assert.match(app.lastFrame() ?? '', /EVALUATIONS\s+4/);
  } finally {
    app.unmount();
    prefs.cleanup();
  }
});

test('real app streams live text, tools, usage and keeps reading position while output grows', async () => {
  const { bridge, controller, instance: app, prefs } = await renderReal({ columns: 120, rows: 40 });
  try {
    await type(app, '继续验证');
    await key(app, '\r', 30);
    const requestId = controller.activeRequestId!;
    assert.match(app.lastFrame() ?? '', /研究运行中/);
    bridge.emit({
      event: 'agent_event',
      requestId,
      kind: 'text_delta',
      data: { text: '正在检查 **新回复** 的工具结果' },
    });
    await tick(20);
    let frame = app.lastFrame() ?? '';
    assert.match(frame, /Researching/);
    assert.match(frame, /正在检查/);
    assert.match(frame, /model calls 0|model calls 1/);

    bridge.emit({
      event: 'agent_event',
      requestId,
      kind: 'tool_started',
      data: { id: 'live-t1', name: 'list_features', arguments: '{}' },
    });
    await tick(20);
    assert.match(app.lastFrame() ?? '', /◉ list_features/);
    bridge.emit({
      event: 'agent_event',
      requestId,
      kind: 'tool_finished',
      data: { id: 'live-t1', name: 'list_features', output: { ok: true, result: { as_of: '2025-06-30', features: ['return_5d'] } } },
    });
    bridge.emit({
      event: 'agent_event',
      requestId,
      kind: 'model_finished',
      data: { usage: { prompt_tokens: 300, completion_tokens: 30, total_tokens: 330 } },
    });
    await tick(20);
    frame = app.lastFrame() ?? '';
    assert.match(frame, /✓ list_features/);
    assert.match(frame, /1 approved fields/);
    assert.match(frame, /tokens 2\.6k/);

    // Expand live tool details.
    await key(app, '\u000f', 30);
    frame = app.lastFrame() ?? '';
    assert.match(frame, /args\s+\{\}/);
    assert.match(frame, /fields\s+return_5d/);
    await key(app, '\u000f', 30);

    // Move focus to transcript and scroll far up; new output must not yank view.
    await key(app, '\t', 30);
    for (let index = 0; index < 24; index += 1) {
      app.stdin.write('\u001b[A');
      await tick(2);
    }
    frame = app.lastFrame() ?? '';
    assert.match(frame, /筛选低波动因子/);
    assert.match(frame, /下方还有/);
    bridge.emit({
      event: 'agent_event',
      requestId,
      kind: 'text_delta',
      data: { text: '后续流式内容XYZ' },
    });
    await tick(30);
    frame = app.lastFrame() ?? '';
    assert.match(frame, /筛选低波动因子/);
    assert.match(frame, /下方还有/);
    assert.doesNotMatch(frame, /后续流式内容XYZ/);
  } finally {
    app.unmount();
    prefs.cleanup();
  }
});

test('help overlay scrolls inside short terminals instead of clipping', async () => {
  const { instance: app, prefs } = await renderReal({ columns: 80, rows: 24 });
  try {
    await key(app, '?', 40);
    let frame = app.lastFrame() ?? '';
    assert.match(frame, /AlphaX 研究终端帮助/);
    assert.match(frame, /GLOBAL/);
    assert.match(frame, /PgUp\/PgDn 滚动 1-\d+\/\d+/);
    await key(app, '\u001b[6~', 40);
    frame = app.lastFrame() ?? '';
    assert.match(frame, /COMMANDS/);
    assert.doesNotMatch(frame, /滚动 1-/);
    await key(app, '\u001b[5~', 40);
    frame = app.lastFrame() ?? '';
    assert.match(frame, /GLOBAL/);
    await key(app, '\u001b', 40);
    assert.doesNotMatch(app.lastFrame() ?? '', /AlphaX 研究终端帮助/);
  } finally {
    app.unmount();
    prefs.cleanup();
  }
});

test('command palette keeps the selected suggestion visible beyond five rows', async () => {
  const { instance: app, prefs } = await renderReal({ columns: 120, rows: 36 });
  try {
    await type(app, '/');
    let frame = app.lastFrame() ?? '';
    assert.match(frame, /› \/sessions/);
    for (let index = 0; index < 7; index += 1) {
      await key(app, '\u001b[B', 8);
    }
    frame = app.lastFrame() ?? '';
    assert.match(frame, /› \/cancel/);
    assert.doesNotMatch(frame, /› \/sessions/);
    await key(app, '\u001b', 20);
    await key(app, '\u001b', 20);
  } finally {
    app.unmount();
    prefs.cleanup();
  }
});
