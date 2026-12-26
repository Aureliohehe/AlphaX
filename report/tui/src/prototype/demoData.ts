import type {
  AgentStatus,
  BacktestSummaryData,
  ExperimentRecord,
  FactorRow,
  PipelineAgent,
  ResearchArtifactData,
} from '../components/quant/types.js';

export type DemoScenario = 'normal' | 'failure';
export type RunStatus = 'idle' | 'running' | 'completed' | 'failed' | 'cancelled';
export type ModeName = 'Research' | 'Review';

export const DEMO_TICK_MS = 120;
export const DEMO_STEPS = 18;
export const FAILURE_STEPS = 8;

export const DEMO_WORKSPACE = '~/research/alphax';
export const DEMO_SCOPE = 'CSI 300 · 2019–2025';
export const DEMO_MODEL = 'DeepSeek';
export const DEMO_PROMPT = '筛选低波动因子，在沪深 300 上验证样本外稳健性';
/** 2019-01–2022-12 in-sample (48 months) vs 2023-01–2025-06 out-of-sample (30 months). */
export const DEMO_SPLIT_RATIO = 48 / 78;

export const DEMO_FULL_TEXT = [
  '**研究范围** 沪深 300（演示），样本内 2019-01 至 2022-12，样本外 2023-01 至 2025-06。',
  '',
  '**处理方式** 先按低波动与换手稳定性初筛，再用 1d/5d 配对检验检查 IC 衰减与行业暴露。所有输出仅用于界面演示，不代表真实回测。',
].join('\n');

export const DEMO_FAILURE_TEXT = [
  '**研究范围** 沪深 300（演示）。正在加载面板并检查因子所需字段…',
].join('\n');

export const DEMO_FAILURE_REASON = '数据列 turnover_20d 在 2023 年切片中缺失，无法完成 IC 筛选。';

export interface ToolCallView {
  id: string;
  name: string;
  status: AgentStatus;
  summary: string;
  arguments: string;
  output: string;
  elapsedLabel?: string;
}

export const DEMO_FACTORS: FactorRow[] = [
  {
    id: 'vol20',
    name: 'Volatility_20d',
    rankIc: 0.042,
    icir: 0.81,
    coverage: 0.982,
    turnover: 0.23,
    description: '20 日已实现波动率（低波动方向）',
    expression: '-ts_std(return_1d, 20)',
    sample: '全样本 · 日均覆盖 98.2% · 年换手 23.0%',
  },
  {
    id: 'smooth60',
    name: 'Smooth_vol_60d',
    rankIc: 0.038,
    icir: 0.76,
    coverage: 0.975,
    turnover: 0.18,
    description: '60 日平滑波动率，降低短期噪声',
    expression: '-ts_mean(ts_std(return_1d, 5), 60)',
    sample: '全样本 · 日均覆盖 97.5% · 年换手 18.0%',
  },
  {
    id: 'down20',
    name: 'Downside_vol_20d',
    rankIc: 0.031,
    icir: 0.64,
    coverage: 0.968,
    turnover: 0.27,
    description: '20 日下行波动率',
    expression: '-ts_std(min(return_1d, 0), 20)',
    sample: '全样本 · 日均覆盖 96.8% · 年换手 27.0%',
  },
  {
    id: 'turnover20',
    name: 'Turnover_stability_20d',
    rankIc: 0.027,
    icir: 0.58,
    coverage: 0.941,
    turnover: 0.35,
    description: '换手率稳定性：换手波动越低越好',
    expression: '-ts_std(turnover, 20) / ts_mean(turnover, 20)',
    sample: '全样本 · 日均覆盖 94.1% · 年换手 35.0%',
  },
];

export const DEMO_BACKTEST: BacktestSummaryData = {
  simulated: true,
  experimentId: 'exp-018',
  subtitle: 'In-sample / Out-of-sample',
  periods: {
    inSample: '2019-01 – 2022-12',
    outOfSample: '2023-01 – 2025-06',
  },
  inSample: {
    cumulative: 0.524,
    annualized: 0.148,
    sharpe: 1.62,
    maxDrawdown: -0.098,
    turnover: 0.38,
    costBps: 12.4,
  },
  outOfSample: {
    cumulative: 0.087,
    annualized: 0.032,
    sharpe: 0.41,
    maxDrawdown: -0.167,
    turnover: 0.42,
    costBps: 13.1,
  },
  benchmark: {
    inSample: { cumulative: 0.186, annualized: 0.059, sharpe: 0.54, maxDrawdown: -0.214 },
    outOfSample: { cumulative: -0.042, annualized: -0.016, sharpe: -0.18, maxDrawdown: -0.238 },
  },
  notes: ['样本外风险高于样本内；演示数据不可用于投资决策。'],
};

function buildCurve(
  points: number,
  earlyGain: number,
  lateGain: number,
  seed: number,
  drawdowns: Array<{ center: number; depth: number; width: number }>,
): number[] {
  const values: number[] = [];
  for (let index = 0; index < points; index += 1) {
    const t = points === 1 ? 1 : index / (points - 1);
    const trend = t <= DEMO_SPLIT_RATIO
      ? earlyGain * (t / DEMO_SPLIT_RATIO)
      : earlyGain + lateGain * ((t - DEMO_SPLIT_RATIO) / (1 - DEMO_SPLIT_RATIO));
    const envelope = Math.sin(Math.PI * t);
    const wobble = envelope * (
      Math.sin(index * 0.31 + seed) * 2.2
      + Math.sin(index * 0.17 + seed * 1.7) * 1.6
    );
    const drawdown = drawdowns.reduce(
      (total, item) => total - item.depth * Math.exp(-(((t - item.center) / item.width) ** 2)),
      0,
    );
    values.push(100 + trend + wobble + drawdown);
  }
  return values;
}

/** Deterministic simulated equity curves; never used as real backtest data. */
export function buildDemoEquitySeries(points = 96): { strategy: number[]; benchmark: number[] } {
  return {
    strategy: buildCurve(points, 55, 11.5, 0.4, [
      { center: 0.46, depth: 5.2, width: 0.045 },
      { center: 0.62, depth: 7.4, width: 0.055 },
      { center: 0.85, depth: 4.1, width: 0.045 },
    ]),
    benchmark: buildCurve(points, 20, -6.4, 1.7, [
      { center: 0.40, depth: 7.2, width: 0.05 },
      { center: 0.63, depth: 11.4, width: 0.065 },
      { center: 0.86, depth: 6.2, width: 0.05 },
    ]),
  };
}

export const DEMO_EQUITY = buildDemoEquitySeries(96);

export const DEMO_ARTIFACTS: ResearchArtifactData[] = [  {
    id: 'factors',
    name: 'factors.csv',
    type: 'csv',
    path: '~/research/alphax/sessions/demo/artifacts/factors.csv',
    size: '2.1 KB',
    summary: '4 selected factors · metrics',
    preview: [
      'factor,rank_ic,icir,coverage,turnover',
      'Volatility_20d,0.042,0.81,98.2%,23.0%',
      'Smooth_vol_60d,0.038,0.76,97.5%,18.0%',
      'Downside_vol_20d,0.031,0.64,96.8%,27.0%',
      'Turnover_stability_20d,0.027,0.58,94.1%,35.0%',
    ].join('\n'),
  },
  {
    id: 'ic',
    name: 'ic_report.json',
    type: 'json',
    path: '~/research/alphax/sessions/demo/artifacts/ic_report.json',
    size: '1.4 KB',
    summary: 'IC / ICIR by horizon',
    preview: [
      'horizon 1d · paired_rows 482 · mean_rank_ic 0.036 · mean_icir 0.69',
      'horizon 5d · paired_rows 476 · mean_rank_ic 0.042 · mean_icir 0.78',
      'sample_window · in 2019-01–2022-12 / out 2023-01–2025-06',
      'note · synthetic demo output, not a real evaluation',
    ].join('\n'),
  },
  {
    id: 'backtest',
    name: 'backtest.py',
    type: 'python',
    path: '~/research/alphax/sessions/demo/artifacts/backtest.py',
    size: '3.8 KB',
    summary: 'OOS backtest script · 演示',
    preview: [
      '# simulated research script (demo only)',
      'def run_backtest(panel, config):',
      '    train = panel[panel.date <= config.train_end]',
      '    test = panel[panel.date > config.train_end]',
      '    return evaluate_pair(train, test, config.factors)',
    ].join('\n'),
  },
  {
    id: 'report',
    name: 'research_report.md',
    type: 'report',
    path: '~/research/alphax/sessions/demo/artifacts/research_report.md',
    size: '4.6 KB',
    summary: '研究摘要与风险说明 · 演示',
    preview: [
      '# 研究摘要（模拟）',
      '- 候选因子：12 个；筛选后保留 4 个',
      '- 样本内年化 +14.8%，Sharpe 1.62，最大回撤 -9.8%',
      '- 样本外年化 +3.2%，Sharpe 0.41，最大回撤 -16.7%',
      '- 风险提示：样本外表现显著弱于样本内，换手与交易成本上升',
      '- 本报告来自界面演示数据，不可用于投资决策',
    ].join('\n'),
  },
];

export const DEMO_CURRENT_EXPERIMENT: ExperimentRecord = {
  id: 'exp-018',
  label: 'current · 5d + industry neutral',
  model: DEMO_MODEL,
  scope: 'CSI 300 · 2019–2025',
  factors: ['Volatility_20d', 'Smooth_vol_60d', 'Downside_vol_20d', 'Turnover_stability_20d'],
  params: 'horizon=5d · neutralize=industry · cost=12bps',
  horizon: '5d',
  neutralize: 'industry',
  costBps: 12.0,
  metrics: {
    inSampleAnnualized: 0.148,
    outOfSampleAnnualized: 0.032,
    outOfSampleSharpe: 0.41,
    outOfSampleMaxDrawdown: -0.167,
    outOfSampleTurnover: 0.42,
  },
  simulated: true,
};

export const DEMO_EXPERIMENTS: ExperimentRecord[] = [
  {
    id: 'exp-014',
    label: 'baseline · 1d',
    model: DEMO_MODEL,
    scope: 'CSI 300 · 2019–2025',
    factors: ['Volatility_20d', 'Smooth_vol_60d', 'Turnover_stability_20d'],
    params: 'horizon=1d · neutralize=none · cost=8bps',
    horizon: '1d',
    neutralize: 'none',
    costBps: 8.0,
    metrics: {
      inSampleAnnualized: 0.112,
      outOfSampleAnnualized: 0.014,
      outOfSampleSharpe: 0.19,
      outOfSampleMaxDrawdown: -0.218,
      outOfSampleTurnover: 0.47,
    },
    simulated: true,
  },
  {
    id: 'exp-016',
    label: 'industry neutral · 5d',
    model: DEMO_MODEL,
    scope: 'CSI 300 · 2019–2025',
    factors: ['Volatility_20d', 'Smooth_vol_60d', 'Downside_vol_20d', 'Turnover_stability_20d'],
    params: 'horizon=5d · neutralize=industry · cost=12bps',
    horizon: '5d',
    neutralize: 'industry',
    costBps: 12.0,
    metrics: {
      inSampleAnnualized: 0.139,
      outOfSampleAnnualized: 0.027,
      outOfSampleSharpe: 0.34,
      outOfSampleMaxDrawdown: -0.181,
      outOfSampleTurnover: 0.44,
    },
    simulated: true,
  },
];

function agentStatusFor(step: number, scenario: DemoScenario, runStatus: RunStatus, id: string): AgentStatus {
  if (scenario === 'failure') {
    if (id === 'miner') return step >= 4 ? 'completed' : step >= 1 ? 'running' : 'pending';
    if (id === 'screener') {
      if (runStatus === 'failed' || step >= 6) return 'failed';
      return step >= 4 ? 'running' : 'pending';
    }
    return 'pending';
  }
  if (id === 'miner') {
    if (step >= 6) return 'completed';
    if (step >= 1) return runStatus === 'cancelled' ? 'cancelled' : 'running';
    return 'pending';
  }
  if (id === 'screener') {
    if (step >= 9) return 'completed';
    if (step >= 6) return runStatus === 'cancelled' ? 'cancelled' : 'running';
    return 'pending';
  }
  if (step >= 14) return 'completed';
  if (step >= 9) return runStatus === 'cancelled' ? 'cancelled' : 'running';
  return 'pending';
}

function runningElapsed(step: number, start: number, end: number, totalSeconds: number): string {
  const fraction = Math.max(0, Math.min(1, (step - start) / Math.max(1, end - start)));
  return `${Math.max(0.1, fraction * totalSeconds).toFixed(1)}s`;
}

export function buildDemoAgents(step: number, scenario: DemoScenario, runStatus: RunStatus): PipelineAgent[] {
  if (!['running', 'completed', 'failed', 'cancelled'].includes(runStatus) && step === 0) {
    return [];
  }
  const minerStatus = agentStatusFor(step, scenario, runStatus, 'miner');
  const screenerStatus = agentStatusFor(step, scenario, runStatus, 'screener');
  const validatorStatus = agentStatusFor(step, scenario, runStatus, 'validator');
  const minerElapsed = minerStatus === 'completed'
    ? '3.2s'
    : minerStatus === 'running'
      ? runningElapsed(step, 1, 5, 3.2)
      : minerStatus === 'cancelled'
        ? runningElapsed(step, 1, 5, 3.2)
        : undefined;
  const screenerElapsed = screenerStatus === 'completed'
    ? '1.8s'
    : screenerStatus === 'running' || screenerStatus === 'cancelled'
      ? runningElapsed(step, 6, 8, 1.8)
      : undefined;
  const validatorElapsed = validatorStatus === 'completed'
    ? '4.1s'
    : validatorStatus === 'running' || validatorStatus === 'cancelled'
      ? runningElapsed(step, 9, 13, 4.1)
      : undefined;
  const screenerSummary = (() => {
    if (scenario === 'failure' && screenerStatus === 'failed') return '字段缺失';
    if (screenerStatus === 'completed') return '4 selected';
    if (screenerStatus === 'running') return '评估 12 个因子';
    if (screenerStatus === 'cancelled') return '已取消';
    return '等待调度';
  })();
  return [
    {
      id: 'miner',
      name: 'Miner',
      role: '因子挖掘',
      status: minerStatus,
      summary: minerStatus === 'pending' ? '等待调度' : minerStatus === 'cancelled' ? '已取消' : '12 candidates',
      elapsedLabel: minerElapsed,
      candidates: 12,
      detail: '扫描 4,721 个候选表达式，按低相关聚类保留 12 个低波动候选。',
    },
    {
      id: 'screener',
      name: 'Screener',
      role: '因子筛选',
      status: screenerStatus,
      summary: screenerSummary,
      elapsedLabel: screenerElapsed,
      detail: '按 Rank IC、ICIR、覆盖率与两两相关性过滤，保留 4 个代表因子。',
      ...(screenerStatus === 'failed'
        ? { reason: '数据列 turnover_20d 在 2023 年切片中缺失，无法完成 IC 筛选' }
        : {}),
    },
    {
      id: 'validator',
      name: 'Validator',
      role: '样本外检验',
      status: validatorStatus,
      summary: validatorStatus === 'pending'
        ? '等待调度'
        : validatorStatus === 'cancelled'
          ? '已取消'
          : validatorStatus === 'completed'
            ? '2 passed'
            : '配对检验 1d/5d',
      elapsedLabel: validatorElapsed,
      detail: '执行样本内外 1d/5d 配对检验与行业中性化检查，2 个因子通过稳健性门槛。',
      reason: validatorStatus === 'cancelled' ? '用户取消当前研究轮次' : undefined,
    },
  ];
}

export function buildDemoTools(step: number, scenario: DemoScenario, runStatus: RunStatus): ToolCallView[] {
  const base: ToolCallView[] = [
    {
      id: 'load_panel',
      name: 'load_panel',
      status: step >= 2 ? 'completed' : step >= 1 ? (runStatus === 'cancelled' ? 'cancelled' : 'running') : 'pending',
      summary: 'CSI 300 · 499 names · 1,622 sessions',
      arguments: '--scope csi300 --panel panel.csv',
      output: '499 names · 1,622 sessions · 42 fields',
      elapsedLabel: step >= 2 ? '0.8s' : step >= 1 ? '0.4s' : undefined,
    },
    {
      id: 'eval_factors',
      name: 'eval_factors',
      status: scenario === 'failure'
        ? step >= 6 ? 'failed' : step >= 2 ? 'running' : 'pending'
        : step >= 9
          ? 'completed'
          : step >= 2
            ? runStatus === 'cancelled' ? 'cancelled' : 'running'
            : 'pending',
      summary: scenario === 'failure' && step >= 6
        ? '缺少 turnover_20d'
        : step >= 9
          ? '12 scored → 4 selected'
          : '12 candidates',
      arguments: '--candidates low_vol.json --horizons 1d,5d',
      output: scenario === 'failure' && step >= 6
        ? 'error: column turnover_20d missing in 2023 slice'
        : '12 factors scored · 4 selected',
      elapsedLabel: step >= 9 || (scenario === 'failure' && step >= 6) ? '2.6s' : step >= 2 ? '1.1s' : undefined,
    },
  ];
  if (scenario === 'failure') {
    return base;
  }
  base.push(
    {
      id: 'run_backtest',
      name: 'run_backtest',
      status: step >= 15 ? 'completed' : step >= 10 ? (runStatus === 'cancelled' ? 'cancelled' : 'running') : 'pending',
      summary: step >= 15 ? 'IS / OOS metrics ready' : '配置 exp-018',
      arguments: '--config exp-018 --split 2023-01',
      output: 'in-sample +52.4% · out-of-sample +8.7% · simulated',
      elapsedLabel: step >= 15 ? '4.1s' : step >= 10 ? '1.7s' : undefined,
    },
    {
      id: 'write_artifacts',
      name: 'write_artifacts',
      status: step >= 18 ? 'completed' : step >= 15 ? (runStatus === 'cancelled' ? 'cancelled' : 'running') : 'pending',
      summary: step >= 18 ? '4 files written' : 'artifacts/',
      arguments: '--out artifacts/ --format csv,json,py,md',
      output: 'factors.csv · ic_report.json · backtest.py · research_report.md',
      elapsedLabel: step >= 18 ? '0.6s' : step >= 15 ? '0.2s' : undefined,
    },
  );
  return base;
}

export interface PlanTask {
  id: string;
  label: string;
  status: AgentStatus;
}

const PLAN_TASKS: Array<{ id: string; label: string; normalStep: number; failureStep?: number }> = [
  { id: 'scope', label: '确定范围与数据切片', normalStep: 1, failureStep: 1 },
  { id: 'mine', label: 'Miner 挖掘候选因子', normalStep: 6, failureStep: 4 },
  { id: 'screen', label: 'Screener 筛选与去相关', normalStep: 9, failureStep: 6 },
  { id: 'validate', label: 'Validator 样本外配对检验', normalStep: 14 },
  { id: 'report', label: '回测与归档研究产物', normalStep: 18 },
];

export function buildDemoPlan(step: number, scenario: DemoScenario, runStatus: RunStatus): PlanTask[] {
  if (runStatus === 'idle') return [];
  let activeMarked = false;
  return PLAN_TASKS.map((task) => {
    if (scenario === 'failure') {
      if (task.id === 'screen' && step >= 6) {
        return { id: task.id, label: task.label, status: 'failed' };
      }
      if (task.failureStep !== undefined && step >= task.failureStep) {
        return { id: task.id, label: task.label, status: 'completed' };
      }
      if (task.failureStep !== undefined && step >= 1 && !activeMarked && !['scope', 'mine', 'screen'].includes(task.id)) {
        return { id: task.id, label: task.label, status: 'pending' };
      }
      if (task.id === 'mine' && step >= 1 && step < 4) {
        activeMarked = true;
        return { id: task.id, label: task.label, status: runStatus === 'cancelled' ? 'cancelled' : 'running' };
      }
      return { id: task.id, label: task.label, status: 'pending' };
    }
    if (step >= task.normalStep && task.normalStep > 0) {
      return { id: task.id, label: task.label, status: 'completed' };
    }
    if (!activeMarked && step >= 1) {
      activeMarked = true;
      return { id: task.id, label: task.label, status: runStatus === 'cancelled' ? 'cancelled' : 'running' };
    }
    return { id: task.id, label: task.label, status: 'pending' };
  });
}

export function demoElapsedLabel(step: number, runStatus: RunStatus): string {
  const seconds = runStatus === 'completed'
    ? 9.3
    : Math.min(9.3, step * 0.52);
  const minutes = Math.floor(seconds / 60);
  const remainder = seconds - minutes * 60;
  return `${String(minutes).padStart(2, '0')}:${remainder.toFixed(1).padStart(4, '0')}`;
}

export function demoTokenUsage(step: number): { used: number; limit: number; fraction: number } {
  const used = Math.min(18600, 12800 + Math.max(0, step) * 320);
  const limit = 64000;
  return { used, limit, fraction: used / limit };
}

export function demoProgress(step: number, scenario: DemoScenario, runStatus: RunStatus): number {
  if (runStatus === 'idle') return 0;
  if (scenario === 'failure') return Math.min(1, step / FAILURE_STEPS) * 0.45;
  if (runStatus === 'completed') return 1;
  if (runStatus === 'cancelled') return Math.min(1, step / DEMO_STEPS);
  return Math.min(1, step / DEMO_STEPS);
}

export function demoRunText(step: number, scenario: DemoScenario): string {
  const full = scenario === 'failure' ? DEMO_FAILURE_TEXT : DEMO_FULL_TEXT;
  if (scenario === 'normal' && step >= DEMO_STEPS) return full;
  const budget = Math.max(0, Math.min(full.length, step * 16));
  return full.slice(0, budget);
}
