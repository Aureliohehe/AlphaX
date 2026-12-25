import assert from 'node:assert/strict';
import { cleanup, render } from 'ink-testing-library';
import React from 'react';
import test from 'node:test';
import { PrototypeScreen } from '../src/prototype/PrototypeScreen.js';
import { getTheme } from '../src/theme.js';

const tick = (ms = 0) => new Promise<void>((resolve) => setTimeout(resolve, ms));

async function write(instance: ReturnType<typeof render>, text: string) {
  for (const char of text) {
    instance.stdin.write(char);
    await tick(1);
  }
}

async function press(instance: ReturnType<typeof render>, value: string, wait = 20) {
  instance.stdin.write(value);
  await tick(wait);
}

test.afterEach(() => cleanup());

test('prototype renders workspace chrome and runs demo commands', async () => {
  const app = render(<PrototypeScreen columns={120} theme={getTheme('alpha-night')} />);
  await tick();
  let frame = app.lastFrame() ?? '';
  assert.match(frame, /AlphaX/);
  assert.match(frame, /执行工作区|执行日志/);
  assert.match(frame, /\/run/);

  await write(app, '/run');
  await press(app, '\r');
  frame = app.lastFrame() ?? '';
  assert.match(frame, /启动因子验证/);
  assert.match(frame, /完成/);
  assert.match(frame, /退出码 0/);

  await write(app, '/fail');
  await press(app, '\r');
  frame = app.lastFrame() ?? '';
  assert.match(frame, /失败/);
  assert.match(frame, /退出码 1/);

  await write(app, '/permission');
  await press(app, '\r');
  frame = app.lastFrame() ?? '';
  assert.match(frame, /写入审批/);
  await press(app, 'y');
  assert.match(app.lastFrame() ?? '', /已允许写入/);
});

test('prototype switches focus, sidebar and help panels', async () => {
  const app = render(<PrototypeScreen columns={120} theme={getTheme('alpha-night')} />);
  await tick();
  await press(app, '\u001bOP'); // F1
  let frame = app.lastFrame() ?? '';
  assert.match(frame, /快捷键/);
  assert.match(frame, /F6/);
  await press(app, '\u001b', 80);
  assert.doesNotMatch(app.lastFrame() ?? '', /快捷键/);

  await press(app, '\u001b[17~'); // F6
  assert.match(app.lastFrame() ?? '', /焦点：执行日志/);
  await press(app, '\u0002'); // Ctrl+B closes sidebar
  assert.doesNotMatch(app.lastFrame() ?? '', /研究任务 · 指标/);
  await press(app, '\u0002'); // Ctrl+B opens sidebar
  frame = app.lastFrame() ?? '';
  assert.match(frame, /研究任务 · 指标/);
});
