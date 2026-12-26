import assert from 'node:assert/strict';
import { cleanup, render } from 'ink-testing-library';
import React from 'react';
import test from 'node:test';
import { PrototypeScreen } from '../src/prototype/PrototypeScreen.js';
import { getTheme } from '../src/theme.js';

const tick = (ms = 0) => new Promise<void>((resolve) => setTimeout(resolve, ms));
const DRIVER_WAIT = 2600;
const FAIL_WAIT = 1300;

async function write(instance: ReturnType<typeof render>, text: string) {
  for (const char of text) {
    instance.stdin.write(char);
    await tick(2);
  }
}

async function press(instance: ReturnType<typeof render>, value: string, wait = 25) {
  instance.stdin.write(value);
  await tick(wait);
}

test.afterEach(() => cleanup());

test('prototype renders Quiet Quant workspace and runs the simulated research flow', async () => {
  const app = render(<PrototypeScreen columns={160} rows={60} theme={getTheme('quiet-quant')} />);
  await tick();
  let frame = app.lastFrame() ?? '';
  assert.match(frame, /◈/);
  assert.match(frame, /RESEARCH WORKSPACE/);
  assert.match(frame, /AlphaX/);
  assert.match(frame, /quantitative research/);
  assert.match(frame, /Research/);
  assert.match(frame, /INSPECTOR/);
  assert.match(frame, /RESEARCH WORKSPACE/);
  assert.match(frame, /SIMULATED/);
  assert.match(frame, /❯/);

  await press(app, '\r', 120);
  frame = app.lastFrame() ?? '';
  assert.match(frame, /You/);
  assert.match(frame, /AlphaX Agent/);
  assert.match(frame, /RESEARCH PIPELINE/);
  assert.match(frame, /Miner/);

  await tick(DRIVER_WAIT);
  frame = app.lastFrame() ?? '';
  assert.match(frame, /12 candidates/);
  assert.match(frame, /4 selected/);
  assert.match(frame, /2 passed/);
  assert.match(frame, /FACTOR EVALUATION/);
  assert.match(frame, /Volatility_20d/);
  assert.match(frame, /0\.042/);
  assert.match(frame, /RESEARCH RESULT/);
  assert.match(frame, /OOS annualized/);
  assert.match(frame, /样本内/);
  assert.match(frame, /样本外/);
  assert.match(frame, /-16\.7%/);
  assert.match(frame, /EQUITY CURVE/);
  assert.match(frame, /ARTIFACTS/);
  assert.match(frame, /factors\.csv/);
  assert.match(frame, /backtest\.py/);
  assert.match(frame, /SIMULATED/);
  assert.match(frame, /Done/);
});

test('prototype demonstrates failure, permission approval and cancellation states', async () => {
  const app = render(<PrototypeScreen columns={140} rows={50} theme={getTheme('quiet-quant')} />);
  await tick();

  await write(app, '/fail');
  await press(app, '\r', 100);
  await tick(FAIL_WAIT);
  let frame = app.lastFrame() ?? '';
  assert.match(frame, /研究中断/);
  assert.match(frame, /字段缺失|缺少 turnover_20d/);
  assert.match(frame, /Failed/);
  assert.match(frame, /✕/);

  await write(app, '/permission');
  await press(app, '\r', 60);
  frame = app.lastFrame() ?? '';
  assert.match(frame, /WRITE APPROVAL/);
  assert.match(frame, /y.*允许写入/);
  await press(app, 'y', 60);
  frame = app.lastFrame() ?? '';
  assert.match(frame, /已允许写入工作区（演示）/);

  await write(app, '/clear');
  await press(app, '\r', 80);
  frame = app.lastFrame() ?? '';
  assert.match(frame, /RESEARCH WORKSPACE/);

  // Start a run and cancel with Ctrl+C; partial state stays and status flips.
  await press(app, '\r', 280);
  await press(app, '\u0003', 80);
  frame = app.lastFrame() ?? '';
  assert.match(frame, /已取消/);
  assert.match(frame, /Cancelled/);
});

test('prototype supports inspector, help, history, diff, artifact preview and tool expansion', async () => {
  const app = render(<PrototypeScreen columns={160} rows={60} theme={getTheme('quiet-quant')} />);
  await tick();

  await press(app, '?', 50);
  let frame = app.lastFrame() ?? '';
  assert.match(frame, /KEYBOARD & COMMANDS/);
  assert.match(frame, /Ctrl\+R/);
  await press(app, '\u001b', 50);
  assert.doesNotMatch(app.lastFrame() ?? '', /KEYBOARD & COMMANDS/);

  // Run to completion.
  await press(app, '\r', 80);
  await tick(DRIVER_WAIT);

  // Ctrl+B hides and restores the Inspector on wide terminals.
  await press(app, '\u0002', 50);
  frame = app.lastFrame() ?? '';
  assert.doesNotMatch(frame, /INSPECTOR/);
  await press(app, '\u0002', 50);
  frame = app.lastFrame() ?? '';
  assert.match(frame, /INSPECTOR/);

  // Tab moves focus to transcript; s changes factor sorting; Enter expands details.
  await press(app, '\t', 50);
  await press(app, 's', 50);
  frame = app.lastFrame() ?? '';
  assert.match(frame, /ICIR ↓/);
  await press(app, '\r', 50);
  frame = app.lastFrame() ?? '';
  assert.match(frame, /表达式/);
  assert.match(frame, /ts_std/);
  await press(app, 's', 40);
  frame = app.lastFrame() ?? '';
  assert.match(frame, /Coverage ↓/);

  // Ctrl+O expands tool arguments and outputs.
  await press(app, '\u000f', 50);
  frame = app.lastFrame() ?? '';
  assert.match(frame, /args\s+--scope csi300/);
  assert.match(frame, /out\s+499 names/);
  await press(app, '\u000f', 50);

  // Ctrl+R opens experiment history with diff.
  await press(app, '\u0012', 60);
  frame = app.lastFrame() ?? '';
  assert.match(frame, /EXPERIMENT HISTORY/);
  assert.match(frame, /exp-014/);
  assert.match(frame, /EXPERIMENT DIFF/);
  assert.match(frame, /OOS annualized/);
  await press(app, '\u000f', 50);
  frame = app.lastFrame() ?? '';
  assert.match(frame, /Base factors/);
  await press(app, '\u001b', 60);

  // History closes back to transcript focus; Tab moves to Inspector.
  await press(app, '\t', 40);
  await press(app, '\r', 60);
  frame = app.lastFrame() ?? '';
  assert.match(frame, /ARTIFACT PREVIEW/);
  assert.match(frame, /factors\.csv/);
  assert.match(frame, /rank_ic,icir/);
  await press(app, '\u001b', 50);
});

test('prototype handles slash completion, artifact mentions and narrow inspector view', async () => {
  const app = render(<PrototypeScreen columns={140} rows={50} theme={getTheme('quiet-quant')} />);
  await tick();

  await write(app, '/his');
  let frame = app.lastFrame() ?? '';
  assert.match(frame, /\/history/);
  assert.match(frame, /查看研究实验历史/);
  await press(app, '\t', 40);
  await press(app, '\r', 60);
  frame = app.lastFrame() ?? '';
  assert.match(frame, /EXPERIMENT HISTORY/);
  await press(app, '\u001b', 50);

  await write(app, '/run');
  await press(app, '\r', 80);
  await tick(DRIVER_WAIT);
  await write(app, '@fac');
  frame = app.lastFrame() ?? '';
  assert.match(frame, /CSV factors\.csv/);
  await press(app, '\t', 50);
  frame = app.lastFrame() ?? '';
  assert.match(frame, /@factors\.csv/);
  await press(app, '\u0003', 40);
  await press(app, '\u0003', 40);
  cleanup();

  const narrow = render(<PrototypeScreen columns={80} rows={40} theme={getTheme('quiet-quant')} />);
  await tick();
  let narrowFrame = narrow.lastFrame() ?? '';
  assert.doesNotMatch(narrowFrame, /INSPECTOR/);
  await press(narrow, '\u0002', 60);
  narrowFrame = narrow.lastFrame() ?? '';
  assert.match(narrowFrame, /INSPECTOR\s+Standalone/);
  assert.match(narrowFrame, /AGENT STATUS/);
  assert.match(narrowFrame, /PROGRESS/);
  await press(narrow, '\u0002', 60);
  narrowFrame = narrow.lastFrame() ?? '';
  assert.match(narrowFrame, /RESEARCH WORKSPACE/);
});

test('prototype shows an explicit small-terminal state below 32 columns', async () => {
  const app = render(<PrototypeScreen columns={24} theme={getTheme('quiet-quant')} />);
  await tick();
  const frame = app.lastFrame() ?? '';
  assert.match(frame, /终端过小/);
});
