export type AgentStatus = 'pending' | 'running' | 'completed' | 'failed' | 'cancelled';

export interface PipelineAgent {
  id: string;
  name: string;
  role?: string;
  status: AgentStatus;
  elapsedLabel?: string;
  candidates?: number;
  summary?: string;
  detail?: string;
  reason?: string;
}

export interface FactorRow {
  id: string;
  name: string;
  rankIc: number | null;
  icir: number | null;
  coverage: number | null;
  turnover?: number | null;
  description?: string;
  expression?: string;
  sample?: string;
}

export type FactorSortKey = 'rankIc' | 'icir' | 'coverage' | 'name';

export interface BacktestBlock {
  cumulative: number | null;
  annualized: number | null;
  sharpe: number | null;
  maxDrawdown: number | null;
  turnover: number | null;
  costBps: number | null;
}

export interface BacktestBenchmark {
  inSample?: Partial<BacktestBlock>;
  outOfSample?: Partial<BacktestBlock>;
}

export interface BacktestSummaryData {
  simulated?: boolean;
  experimentId?: string;
  subtitle?: string;
  periods: { inSample: string; outOfSample: string };
  inSample: BacktestBlock;
  outOfSample: BacktestBlock;
  benchmark?: BacktestBenchmark;
  notes?: string[];
}

export type ArtifactType = 'csv' | 'python' | 'report' | 'json' | 'other';

export interface ResearchArtifactData {
  id: string;
  name: string;
  type: ArtifactType;
  path?: string;
  size?: string;
  summary?: string;
  preview?: string;
}

export interface ExperimentMetrics {
  inSampleAnnualized: number | null;
  outOfSampleAnnualized: number | null;
  outOfSampleSharpe: number | null;
  outOfSampleMaxDrawdown: number | null;
  outOfSampleTurnover?: number | null;
}

export interface ExperimentRecord {
  id: string;
  label?: string;
  model?: string;
  scope: string;
  factors: string[];
  params: string;
  horizon: string;
  neutralize: string;
  costBps: number | null;
  metrics: ExperimentMetrics;
  simulated?: boolean;
}
