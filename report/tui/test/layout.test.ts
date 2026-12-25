import assert from 'node:assert/strict';
import test from 'node:test';
import {
  CHAT_MIN_COLUMNS,
  DEFAULT_RATIO,
  DIVIDER_COLUMNS,
  PANEL_MIN_COLUMNS,
  RESIZE_STEP_COLUMNS,
  TOO_SMALL_COLUMNS,
  canSplit,
  clampRatio,
  displayWidth,
  layoutInfo,
  modeFor,
  nudgeRatio,
  ratioRange,
  resolveGeometry,
  resolveSplit,
  truncateDisplay,
} from '../src/layout.js';

test('split boundary uses minimum chat and panel columns', () => {
  assert.equal(CHAT_MIN_COLUMNS, 64);
  assert.equal(PANEL_MIN_COLUMNS, 28);
  assert.equal(DIVIDER_COLUMNS, 1);
  assert.equal(TOO_SMALL_COLUMNS, 32);
  assert.equal(canSplit(92), false);
  assert.equal(canSplit(93), true);
  assert.equal(canSplit(0), false);
});

test('resolveSplit preserves total columns and minimums', () => {
  const split = resolveSplit(120, DEFAULT_RATIO);
  assert.equal(split.chat, 81);
  assert.equal(split.panel, 38);
  assert.equal(split.chat + split.panel + DIVIDER_COLUMNS, 120);
  for (const columns of [93, 100, 120, 200]) {
    const value = resolveSplit(columns, 0.68);
    assert.ok(value.chat >= CHAT_MIN_COLUMNS);
    assert.ok(value.panel >= PANEL_MIN_COLUMNS);
    assert.equal(value.chat + value.panel + DIVIDER_COLUMNS, columns);
  }
});

test('ratio range clamps and nudges within feasible bounds', () => {
  const [low, high] = ratioRange(120);
  assert.ok(Math.abs(low - 64 / 120) < 1e-9);
  assert.ok(Math.abs(high - (120 - 29) / 120) < 1e-9);
  assert.equal(clampRatio(120, 0.1), low);
  assert.equal(clampRatio(120, 0.95), high);
  assert.ok(Math.abs(clampRatio(120, 0.68) - 0.68) < 1e-9);
  const nudged = nudgeRatio(120, 0.68, RESIZE_STEP_COLUMNS);
  assert.ok(nudged > 0.68);
  assert.ok(nudged <= high);
});

test('geometry requires open panel and wide terminal', () => {
  assert.equal(resolveGeometry(120, { panelOpen: false, zoom: false, ratio: 0.68 }), null);
  assert.equal(resolveGeometry(92, { panelOpen: true, zoom: false, ratio: 0.68 }), null);
  const normal = resolveGeometry(120, { panelOpen: true, zoom: false, ratio: 0.68 });
  assert.deepEqual(normal, { chat: 81, panel: 38 });
  const zoomed = resolveGeometry(120, { panelOpen: true, zoom: true, ratio: 0.68 });
  assert.equal(zoomed?.chat, 64);
  assert.equal(zoomed?.panel, 120 - 64 - 1);
});

test('terminal modes cover narrow wide and too small', () => {
  assert.equal(modeFor(20), 'too_small');
  assert.equal(modeFor(40), 'narrow');
  assert.equal(modeFor(80), 'narrow');
  assert.equal(modeFor(92), 'narrow');
  assert.equal(modeFor(93), 'wide');
  const info = layoutInfo(40);
  assert.equal(info.mode, 'narrow');
  assert.equal(info.compact, true);
  assert.equal(info.showSecondary, false);
  assert.equal(info.canSplit, false);
  assert.equal(info.tooSmall, false);
  assert.equal(layoutInfo(20).tooSmall, true);
  const wide = layoutInfo(120, { panelOpen: true });
  assert.equal(wide.mode, 'wide');
  assert.equal(wide.canSplit, true);
  assert.equal(wide.split?.chat, 81);
});

test('display width handles CJK and combining characters', () => {
  assert.equal(displayWidth('alpha'), 5);
  assert.equal(displayWidth('中文'), 4);
  assert.equal(displayWidth('a中b'), 4);
  assert.equal(displayWidth('e\u0301'), 1);
  assert.equal(truncateDisplay('中文字符', 20), '中文字符');
  assert.equal(truncateDisplay('中文字符', 5), '中文…');
  assert.equal(truncateDisplay('ab', 1), '…');
  assert.equal(truncateDisplay('中文', 0), '');
});
