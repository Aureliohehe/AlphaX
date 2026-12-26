import { existsSync, readFileSync } from 'node:fs';
import { dirname, relative, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

export interface SessionPreset {
  id: string;
  name: string;
  dataset: string;
  available: boolean;
  reason: string | null;
  baseDir: string;
  config: Record<string, string>;
  display: {
    dataset: string;
    trainWindow: string;
    asOf: string;
    model: string;
    panel: string;
    calendar: string;
  };
}

const PANEL_RELATIVE = 'quant-method/machine-learn/data/processed/sp500_features_label_dates.csv.gz';
const CALENDAR_RELATIVE = 'quant-method/machine-learn/data/processed/sp500_xnys_xcal_4_13_3.csv';
const TRAIN_START = '2016-01-04';
const TRAIN_END = '2022-12-30';
const AS_OF = '2022-12-30';
const DEFAULT_MODEL = 'deepseek-flash';

function defaultRepoRoot(): string {
  return resolve(dirname(fileURLToPath(import.meta.url)), '../../../..');
}

function compactPath(root: string, path: string): string {
  const rel = relative(root, path);
  return rel && !rel.startsWith('..') ? rel : path;
}

/** Detect the built-in local research dataset without requiring path/date input. */
export function detectDefaultPreset(repoRoot: string = defaultRepoRoot()): SessionPreset {
  const root = resolve(repoRoot);
  const panel = resolve(root, PANEL_RELATIVE);
  const calendar = resolve(root, CALENDAR_RELATIVE);
  let available = existsSync(panel) && existsSync(calendar);
  let reason: string | null = null;
  if (!available) {
    reason = '未检测到内置 S&P 500 数据文件（面板或交易日历缺失）';
  } else {
    try {
      const calendarText = readFileSync(calendar, 'utf8');
      if (!calendarText.includes(TRAIN_START) || !calendarText.includes(AS_OF)) {
        available = false;
        reason = '内置交易日历不包含默认研究区间（2016-01-04 至 2022-12-30）';
      }
    } catch {
      available = false;
      reason = '无法读取内置交易日历文件';
    }
  }
  return {
    id: 'sp500-local',
    name: 'S&P 500',
    dataset: 'S&P 500 · 本地默认数据',
    available,
    reason,
    baseDir: root,
    config: {
      market: 'us',
      universe: 'S&P 500',
      panel,
      calendar,
      as_of: AS_OF,
      train_start: TRAIN_START,
      train_end: TRAIN_END,
      memory_db: '',
      model: DEFAULT_MODEL,
      base_url: '',
    },
    display: {
      dataset: 'S&P 500 · 本地默认数据',
      trainWindow: `${TRAIN_START} → ${TRAIN_END}`,
      asOf: AS_OF,
      model: DEFAULT_MODEL,
      panel: compactPath(root, panel),
      calendar: compactPath(root, calendar),
    },
  };
}

export function quickPresetScript(): string[] {
  return [
    '无需填写参数，按 Enter 直接创建并开始研究。',
    '需要自定义市场、路径、日期或记忆库时按 a 进入高级设置。',
  ];
}
