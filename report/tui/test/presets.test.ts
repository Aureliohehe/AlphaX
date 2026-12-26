import assert from 'node:assert/strict';
import { mkdtempSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import test from 'node:test';
import { detectDefaultPreset } from '../src/session/presets.js';

test('default preset detects built-in S&P 500 data and dates', () => {
  const preset = detectDefaultPreset();
  assert.equal(preset.available, true);
  assert.equal(preset.name, 'S&P 500');
  assert.equal(preset.config.market, 'us');
  assert.equal(preset.config.universe, 'S&P 500');
  assert.equal(preset.config.as_of, '2022-12-30');
  assert.equal(preset.config.train_start, '2016-01-04');
  assert.equal(preset.config.train_end, '2022-12-30');
  assert.equal(preset.config.model, 'deepseek-flash');
  assert.match(preset.config.panel, /sp500_features_label_dates\.csv\.gz$/);
  assert.match(preset.config.calendar, /sp500_xnys_xcal_4_13_3\.csv$/);
  assert.equal(preset.display.dataset, 'S&P 500 · 本地默认数据');
});

test('default preset degrades gracefully when built-in data is missing', () => {
  const root = mkdtempSync(join(tmpdir(), 'alphax-no-preset-'));
  try {
    const preset = detectDefaultPreset(root);
    assert.equal(preset.available, false);
    assert.match(preset.reason ?? '', /未检测到内置 S&P 500 数据/);
    assert.equal(preset.config.universe, 'S&P 500');
  } finally {
    rmSync(root, { recursive: true, force: true });
  }
});
