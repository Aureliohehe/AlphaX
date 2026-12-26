import assert from 'node:assert/strict';
import test from 'node:test';
import { buildAgentPipelineLines, agentStatusGlyph } from '../src/components/quant/AgentPipeline.js';
import { buildFactorTableLines, sortFactors } from '../src/components/quant/FactorTable.js';
import { buildBacktestSummaryLines, metricRole } from '../src/components/quant/BacktestSummary.js';
import { buildEquityCurveLines } from '../src/components/quant/EquityCurve.js';
import { buildExperimentDiffLines } from '../src/components/quant/ExperimentDiff.js';
import {
  buildArtifactListLines,
  buildArtifactPreviewLines,
  artifactTypeLabel,
} from '../src/components/quant/ResearchArtifact.js';
import { plainLines, span } from '../src/components/quant/lines.js';
import { wrapStyledRuns } from '../src/markdown.js';
import {
  DEMO_ARTIFACTS,
  DEMO_BACKTEST,
  DEMO_CURRENT_EXPERIMENT,
  DEMO_EXPERIMENTS,
  DEMO_FACTORS,
  DEMO_PROMPT,
  buildDemoEquitySeries,
} from '../src/prototype/demoData.js';
import {
  buildComposerLines,
  buildHeaderTextLines,
  buildHistoryOverlayLines,
  buildInspectorLines,
  buildTranscriptLines,
  suggestionsFor,
} from '../src/prototype/builders.js';

test('agent pipeline shows all statuses, elapsed time, candidates and expanded details', () => {
  const lines = buildAgentPipelineLines(
    [
      { id: 'a', name: 'Miner', status: 'completed', summary: '12 candidates', elapsedLabel: '3.2s', detail: 'detail text' },
      { id: 'b', name: 'Screener', status: 'running', summary: '4 selected', elapsedLabel: '0.8s' },
      { id: 'c', name: 'Validator', status: 'failed', summary: 'failed', reason: 'missing field' },
      { id: 'd', name: 'Reporter', status: 'cancelled', summary: 'cancelled' },
      { id: 'e', name: 'Queued', status: 'pending', summary: '等待调度' },
    ],
    { width: 80, expanded: true },
  );
  const text = plainLines(lines);
  assert.match(text, /RESEARCH PIPELINE/);
  assert.match(text, /✓ Miner/);
  assert.match(text, /12 candidates · 3\.2s/);
  assert.match(text, /↳ detail text/);
  assert.match(text, /◉ Screener/);
  assert.match(text, /✕ Validator/);
  assert.match(text, /原因：missing field/);
  assert.match(text, /⊘ Reporter/);
  assert.match(text, /○ Queued/);
  assert.ok(lines.every((item) => item.spans.every((part) => part.color !== undefined || part.text.trim() === '')));
});

test('factor table sorts, aligns numeric columns and expands selection', () => {
  const byRank = sortFactors(DEMO_FACTORS, 'rankIc');
  assert.equal(byRank[0]!.name, 'Volatility_20d');
  const byIcir = sortFactors(DEMO_FACTORS, 'icir');
  assert.equal(byIcir[0]!.name, 'Volatility_20d');
  assert.deepEqual(
    sortFactors(DEMO_FACTORS, 'name').map((row) => row.name),
    [...DEMO_FACTORS].map((row) => row.name).sort((a, b) => a.localeCompare(b)),
  );
  const lines = buildFactorTableLines(DEMO_FACTORS, {
    width: 80,
    selectedIndex: 1,
    sortBy: 'rankIc',
    expandedId: 'smooth60',
    hint: 'hint',
  });
  const text = plainLines(lines);
  assert.match(text, /FACTOR EVALUATION\s+Rank IC ↓/);
  assert.match(text, /› Smooth_vol_60d/);
  assert.match(text, /Coverage/);
  assert.match(text, /Turnover/);
  assert.match(text, /98\.2%/);
  assert.match(text, /ts_mean/);
  assert.match(text, /hint/);
  // Selected row has accent name; numeric columns stay in foreground.
  const selectedRow = lines.find((item) => item.spans.some((part) => part.text.includes('Smooth_vol_60d')));
  assert.ok(selectedRow?.spans.some((part) => part.color === 'accent'));
  const focusedLines = buildFactorTableLines(DEMO_FACTORS, {
    width: 80,
    selectedIndex: 1,
    focused: true,
  });
  const focusedRow = focusedLines.find((item) => item.spans.some((part) => part.text.includes('Smooth_vol_60d')));
  assert.ok(focusedRow?.spans.some((part) => part.background === 'border'));
  const narrow = buildFactorTableLines(DEMO_FACTORS, { width: 38, selectedIndex: 0 });
  assert.doesNotMatch(plainLines(narrow), /Coverage/);
});

test('backtest report highlights OOS metrics, risk and in/out-of-sample detail', () => {
  const lines = buildBacktestSummaryLines(DEMO_BACKTEST, 80);
  const text = plainLines(lines);
  assert.match(text, /◇ RESEARCH RESULT/);
  assert.match(text, /SIMULATED 演示数据/);
  assert.match(text, /exp-018 · In-sample \/ Out-of-sample/);
  assert.match(text, /IS 2019-01–2022-12/);
  assert.match(text, /OOS 2023-01–2025-06/);
  assert.match(text, /OOS annualized/);
  assert.match(text, /OOS Sharpe/);
  assert.match(text, /OOS max DD/);
  assert.match(text, /\+3\.2%/);
  assert.match(text, /0\.41/);
  assert.match(text, /-16\.7%/);
  assert.match(text, /样本外风险高于样本内/);
  assert.match(text, /In-sample/);
  assert.match(text, /Out-of-sample/);
  assert.match(text, /Annualized/);
  assert.match(text, /\+14\.8%/);
  assert.match(text, /Ctrl\+O · Details/);
  assert.match(text, /Ctrl\+R · Compare experiments/);
  const oosDrawdown = lines.find((item) => item.spans.some((part) => part.text.trim() === '-16.7%'));
  assert.ok(oosDrawdown?.spans.some((part) => part.color === 'error'));
  assert.equal(metricRole('maxDrawdown', -0.08), 'warning');
  assert.equal(metricRole('maxDrawdown', -0.16), 'error');
  assert.equal(metricRole('annualized', -0.02), 'error');
  assert.equal(metricRole('sharpe', 0.3), 'warning');

  const expanded = plainLines(buildBacktestSummaryLines(DEMO_BACKTEST, 80, { expanded: true }));
  assert.match(expanded, /Cumulative/);
  assert.match(expanded, /Turnover/);
  assert.match(expanded, /Cost/);
  assert.match(expanded, /基准年化/);
  assert.match(expanded, /Collapse details/);

  const missing = plainLines(buildBacktestSummaryLines(
    {
      ...DEMO_BACKTEST,
      outOfSample: {
        cumulative: null, annualized: null, sharpe: null, maxDrawdown: null, turnover: null, costBps: null,
      },
    },
    80,
  ));
  assert.match(missing, /—/);
  const narrow = plainLines(buildBacktestSummaryLines(DEMO_BACKTEST, 38));
  assert.match(narrow, /OOS annualized/);
  assert.match(narrow, /In-sample/);
});

test('equity curve renders axis, legend, braille comparison and honest empty state', () => {
  const { strategy, benchmark } = buildDemoEquitySeries(48);
  const lines = buildEquityCurveLines(
    { strategy, benchmark, simulated: true },
    { width: 60, height: 5, simulated: true, xLabels: ['2019-01', '2025-06'] },
  );
  const text = plainLines(lines);
  assert.match(text, /EQUITY CURVE\s+SIMULATED/);
  assert.match(text, /⣿ Strategy/);
  assert.match(text, /⠶ Benchmark/);
  assert.match(text, /Strategy \+\d/);
  assert.match(text, /Benchmark \+\d/);
  assert.match(text, /区间 [+-]?\d+\.\d+% – [+-]?\d+\.\d+%/);
  assert.match(text, /┤/);
  assert.match(text, /└/);
  assert.match(text, /2019-01/);
  assert.match(text, /2025-06/);
  assert.match(text, /演示数据，非真实回测/);
  assert.ok(lines.length >= 8);

  const splitLines = buildEquityCurveLines(
    { strategy, benchmark, simulated: true },
    {
      width: 60,
      height: 5,
      simulated: true,
      xLabels: ['2019-01', '2025-06'],
      split: {
        ratio: 0.6,
        inSample: 'In-sample 2019-01–2022-12',
        outOfSample: 'Out-of-sample 2023-01–2025-06',
      },
    },
  );
  const splitText = plainLines(splitLines);
  assert.match(splitText, /In-sample 2019-01–2022-12/);
  assert.match(splitText, /Out-of-sample 2023-01–2025-06/);
  assert.match(splitText, /┊ split/);
  assert.ok(splitLines.filter((item) => plainLines([item]).includes('┊')).length >= 2);

  const insufficient = buildEquityCurveLines({ strategy: [100], simulated: true }, { width: 60 });
  const insufficientText = plainLines(insufficient);
  assert.match(insufficientText, /样本不足（1 点），暂不绘制收益曲线/);
  assert.doesNotMatch(insufficientText, /⣿ Strategy/);
});

test('experiment diff shows configuration and metric deltas without raw JSON', () => {
  const lines = buildExperimentDiffLines(DEMO_EXPERIMENTS[0]!, DEMO_CURRENT_EXPERIMENT, {
    width: 82,
    expanded: false,
    simulated: true,
  });
  const text = plainLines(lines);
  assert.match(text, /EXPERIMENT DIFF\s+SIMULATED/);
  assert.match(text, /exp-014 → exp-018/);
  assert.match(text, /Factors/);
  assert.match(text, /\+1/);
  assert.match(text, /1d → 5d/);
  assert.match(text, /\+3\.6pp/);
  assert.match(text, /\+0\.22/);
  assert.match(text, /Factor changes/);
  assert.doesNotMatch(text, /\{.*"scope"/);

  const expanded = buildExperimentDiffLines(DEMO_EXPERIMENTS[0]!, DEMO_CURRENT_EXPERIMENT, {
    width: 82,
    expanded: true,
    simulated: true,
  });
  assert.match(plainLines(expanded), /Base factors/);
  const narrow = buildExperimentDiffLines(DEMO_EXPERIMENTS[0]!, DEMO_CURRENT_EXPERIMENT, {
    width: 40,
    simulated: true,
  });
  assert.match(plainLines(narrow), /Base/);
});

test('artifacts show type labels, selection and preview with simulated marker', () => {
  assert.equal(artifactTypeLabel('csv'), 'CSV');
  assert.equal(artifactTypeLabel('python'), 'PY');
  assert.equal(artifactTypeLabel('report'), 'MD');
  assert.equal(artifactTypeLabel('json'), 'JSON');
  const list = buildArtifactListLines(DEMO_ARTIFACTS, { width: 80, selectedIndex: null });
  const listText = plainLines(list);
  assert.match(listText, /ARTIFACTS\s+4/);
  assert.match(listText, /  CSV\s+factors\.csv/);
  assert.match(listText, /  JSON\s+ic_report\.json/);
  const selected = buildArtifactListLines(DEMO_ARTIFACTS, { width: 80, selectedIndex: 1 });
  assert.match(plainLines(selected), /› JSON\s+ic_report\.json/);
  const activeSelected = buildArtifactListLines(DEMO_ARTIFACTS, {
    width: 80,
    selectedIndex: 1,
    active: true,
  });
  const activeRow = activeSelected.find((item) => plainLines([item]).includes('ic_report.json'));
  assert.ok(activeRow?.spans.some((part) => part.background === 'border'));
  assert.match(listText, /PY\s+backtest\.py/);
  const preview = buildArtifactPreviewLines(DEMO_ARTIFACTS[0]!, { width: 70, simulated: true });
  const previewText = plainLines(preview);
  assert.match(previewText, /ARTIFACT PREVIEW\s+SIMULATED/);
  assert.match(previewText, /CSV factors\.csv/);
  assert.match(previewText, /rank_ic,icir/);
  const empty = buildArtifactListLines([], { width: 60 });
  assert.match(plainLines(empty), /暂无研究产物/);
});

test('prototype builders keep chrome and suggestions width-safe', () => {
  const header = buildHeaderTextLines({
    width: 80,
    mode: 'Research',
    workspace: '~/research/alphax',
    scope: 'CSI 300 · 2019–2025',
  });
  const headerText = plainLines(header);
  assert.match(headerText, /◈ AlphaX/);
  assert.match(headerText, /quantitative research/);
  assert.match(headerText, /● Research/);
  assert.match(headerText, /CSI 300/);
  const narrowHeader = plainLines(buildHeaderTextLines({
    width: 40,
    mode: 'Review',
    workspace: '~/research/alphax',
    scope: 'CSI 300 · 2019–2025',
  }));
  assert.match(narrowHeader, /Review/);

  const suggestions = suggestionsFor('/', false, [], false);
  assert.ok(suggestions.some((item) => item.value === '/run'));
  assert.ok(suggestions.some((item) => item.value === '/history'));
  assert.deepEqual(suggestionsFor('/', false, [], true), []);
  const mentions = suggestionsFor('review @fac', true, DEMO_ARTIFACTS, false);
  assert.equal(mentions[0]?.value, '@factors.csv');

  const composer = buildComposerLines({
    width: 80,
    input: '/',
    focus: 'composer',
    runStatus: 'idle',
    scenario: 'normal',
    suggestions,
    suggestionIndex: 0,
    overlayOpen: false,
    notice: null,
    exitArmed: false,
  });
  const composerText = plainLines(composer);
  assert.match(composerText, /› \/run/);
  assert.match(composerText, /启动模拟研究流程/);

  const inspector = plainLines(buildInspectorLines({
    width: 36,
    height: 30,
    runStatus: 'completed',
    scenario: 'normal',
    step: 18,
    mode: 'Research',
    focus: 'inspector',
    selectedArtifact: 0,
  }));
  assert.match(inspector, /INSPECTOR/);
  assert.match(inspector, /AGENT STATUS/);
  assert.match(inspector, /PROGRESS/);
  assert.match(inspector, /AGENT STATUS\s+3\/3/);
  assert.match(inspector, /SCOPE/);
  assert.match(inspector, /In-sample 2019-01/);
  assert.match(inspector, /CONTEXT/);
  assert.match(inspector, /ARTIFACTS/);
  assert.match(inspector, /RUN/);
  assert.match(inspector, /18\.4k \/ 64k|18\.6k \/ 64k/);
  assert.match(inspector, /SIMULATED/);

  const history = plainLines(buildHistoryOverlayLines({
    width: 82,
    selectedIndex: 0,
    experiments: DEMO_EXPERIMENTS,
    current: DEMO_CURRENT_EXPERIMENT,
    expanded: false,
  }));
  assert.match(history, /EXPERIMENT HISTORY/);
  assert.match(history, /EXPERIMENT DIFF/);
});

test('prototype transcript uses a light timeline and removes inspector duplication', () => {
  const state = {
    width: 100,
    scenario: 'normal' as const,
    runStatus: 'completed' as const,
    step: 18,
    prompt: DEMO_PROMPT,
    mode: 'Research' as const,
    expandedDetails: false,
    focus: 'composer' as const,
    selectedFactor: 0,
    sortBy: 'rankIc' as const,
    expandedFactor: null,
    selectedArtifact: 0,
    hasRun: true,
  };
  const transcriptLines = buildTranscriptLines(state);
  const transcript = plainLines(transcriptLines);
  assert.match(transcript, /◆ You · 14:32/);
  assert.match(transcript, /α AlphaX Agent · Research summary/);
  assert.match(transcript, /│/);
  assert.match(transcript, /TOOLS\s+4 calls · Ctrl\+O details/);
  assert.match(transcript, /RESEARCH RESULT/);
  assert.match(transcript, /EQUITY CURVE/);
  assert.doesNotMatch(transcript, /ARTIFACTS/);

  const inspectorLines = buildInspectorLines({
    width: 38,
    height: 34,
    runStatus: 'completed',
    scenario: 'normal',
    step: 18,
    mode: 'Research',
    focus: 'composer',
    selectedArtifact: 0,
  });
  const inspector = plainLines(inspectorLines);
  assert.match(inspector, /AGENT STATUS\s+3\/3/);
  assert.match(inspector, /SCOPE/);
  assert.match(inspector, /ARTIFACTS\s+4/);
  assert.doesNotMatch(inspector, /RESEARCH PIPELINE/);
  assert.doesNotMatch(inspector, /Miner/);
});

test('running indicators pulse with width-one frames without changing structure', () => {
  assert.equal(agentStatusGlyph('running'), '◉');
  assert.equal(agentStatusGlyph('running', 1), '◎');
  const runningTranscript = plainLines(buildTranscriptLines({
    width: 100,
    scenario: 'normal',
    runStatus: 'running',
    step: 7,
    prompt: DEMO_PROMPT,
    mode: 'Research',
    expandedDetails: false,
    focus: 'composer',
    selectedFactor: 0,
    sortBy: 'rankIc',
    expandedFactor: null,
    selectedArtifact: 0,
    hasRun: true,
    spinnerFrame: 1,
  }));
  assert.match(runningTranscript, /◎ Researching/);
  const runningInspector = plainLines(buildInspectorLines({
    width: 36,
    height: 30,
    runStatus: 'running',
    scenario: 'normal',
    step: 7,
    mode: 'Research',
    focus: 'composer',
    selectedArtifact: 0,
    spinnerFrame: 1,
  }));
  assert.match(runningInspector, /AGENT STATUS\s+1\/3/);
  assert.match(runningInspector, /◎ Screener/);
});

test('line helpers support styled spans', () => {
  assert.equal(plainLines([{ spans: [span('a', 'accent', true), span('b')] }]), 'ab');
});

test('markdown wrapping keeps English words intact while preserving styles', () => {
  const lines = wrapStyledRuns([span('alpha beta gamma', 'foreground')], 10);
  assert.deepEqual(lines.map((item) => plainLines([item])), ['alpha beta', 'gamma']);
  const styled = wrapStyledRuns([
    span('Validate ', 'foreground'),
    span('expression', 'accent', true),
  ], 12);
  assert.deepEqual(styled.map((item) => plainLines([item])), ['Validate', 'expression']);
  assert.ok(styled[1]?.spans[0]?.color === 'accent');
});
