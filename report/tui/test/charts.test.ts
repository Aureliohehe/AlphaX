import assert from 'node:assert/strict';
import test from 'node:test';
import { buildBrailleChart, progressBar, sparkline } from '../src/charts.js';
import { buildDemoEquitySeries } from '../src/prototype/demoData.js';

test('braille chart refuses to fabricate curves from insufficient data', () => {
  assert.equal(buildBrailleChart([], 40, 6), null);
  assert.equal(buildBrailleChart([{ values: [], role: 'primary' }], 40, 6), null);
  assert.equal(buildBrailleChart([{ values: [100], role: 'primary' }], 40, 6), null);
  assert.equal(buildBrailleChart([{ values: [100, Number.NaN], role: 'primary' }], 40, 6), null);
  assert.equal(buildBrailleChart([{ values: [100, 101], role: 'primary' }], 1, 6), null);
});

test('braille chart renders exact grid dimensions and compares two series', () => {
  const strategy = Array.from({ length: 32 }, (_, index) => 100 + index * 0.4);
  const benchmark = Array.from({ length: 32 }, (_, index) => 100 + Math.sin(index / 4) * 2);
  const chart = buildBrailleChart(
    [
      { values: strategy, role: 'primary' },
      { values: benchmark, role: 'secondary' },
    ],
    48,
    7,
  );
  assert.ok(chart);
  assert.equal(chart!.rows.length, 7);
  for (const row of chart!.rows) {
    assert.equal(row.length, 48);
    for (const cell of row) {
      if (cell.role !== 'blank') {
        const code = cell.char.codePointAt(0)!;
        assert.ok(code >= 0x2801 && code <= 0x28ff);
      }
    }
  }
  const roles = new Set(chart!.rows.flat().map((cell) => cell.role));
  assert.ok(roles.has('primary'));
  assert.ok(roles.has('secondary'));
  assert.equal(chart!.min, Math.min(...strategy, ...benchmark));
  assert.equal(chart!.max, Math.max(...strategy, ...benchmark));
});

test('sparkline and progress bar stay stable and width-1', () => {
  assert.equal(sparkline([]), '');
  assert.equal(sparkline([1, 2, 3]).length, 3);
  assert.equal(sparkline([1, 2, 3, 4, 5, 6], 4).length, 4);
  assert.equal(sparkline([5, 5, 5]), '▄▄▄');
  assert.equal(progressBar(0.29, 10), '███░░░░░░░');
  assert.equal(progressBar(2, 4), '████');
  assert.equal(progressBar(-1, 4), '░░░░');
  assert.equal(progressBar(0.5, 0), '');
});

test('demo equity series are deterministic simulated data with honest endpoints', () => {
  const first = buildDemoEquitySeries(96);
  const second = buildDemoEquitySeries(96);
  assert.deepEqual(first, second);
  assert.equal(first.strategy.length, 96);
  assert.equal(first.benchmark.length, 96);
  assert.ok(first.strategy.every((value) => Number.isFinite(value)));
  assert.ok(first.benchmark.every((value) => Number.isFinite(value)));
  assert.ok(Math.abs(first.strategy[0]! - 100) < 0.5);
  assert.ok(Math.abs(first.benchmark[0]! - 100) < 0.5);
  assert.ok(first.strategy[95]! > first.strategy[0]!);
  assert.ok(first.strategy[95]! > first.benchmark[95]!);
});
