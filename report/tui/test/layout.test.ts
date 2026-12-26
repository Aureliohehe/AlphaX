import assert from 'node:assert/strict';
import test from 'node:test';
import {
  CHAT_MIN_COLUMNS,
  DEFAULT_RATIO,
  DIVIDER_COLUMNS,
  PANEL_MIN_COLUMNS,
  RESIZE_STEP_COLUMNS,
  TOO_SMALL_COLUMNS,
  WIDE_MIN_COLUMNS,
  alignCell,
  canSplit,
  clampRatio,
  displayWidth,
  fitTwoSides,
  layoutInfo,
  modeFor,
  nudgeRatio,
  ratioRange,
  resolveGeometry,
  resolveInspectorSplit,
  resolveSplit,
  truncateDisplay,
  truncateMiddle,
  wrapDisplay,
} from '../src/layout.js';
import {
  BRAND_LOGO_COMPACT_LINES,
  BRAND_LOGO_LINES,
  BRAND_TAGLINE,
  RUNNING_FRAMES,
  SYMBOLS,
} from '../src/symbols.js';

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

test('inspector split keeps chat generous and caps panel width', () => {
  assert.deepEqual(resolveInspectorSplit(120, DEFAULT_RATIO), { chat: 81, panel: 38 });
  assert.deepEqual(resolveInspectorSplit(160, DEFAULT_RATIO), { chat: 115, panel: 44 });
  assert.deepEqual(resolveInspectorSplit(93, DEFAULT_RATIO), { chat: 64, panel: 28 });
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

test('table cells align to exact terminal-cell widths', () => {
  assert.equal(WIDE_MIN_COLUMNS, 93);
  assert.equal(alignCell('Volatility_20d', 16), 'Volatility_20d  ');
  assert.equal(alignCell('0.042', 8, 'right'), '   0.042');
  assert.equal(displayWidth(alignCell('中文', 8, 'right')), 8);
  assert.equal(displayWidth(alignCell('中文标题', 6, 'center')), 6);
  assert.equal(truncateMiddle('sessions/1234567890abcdef/artifacts/factors.csv', 24), 'sessions/123…factors.csv');
  assert.equal(displayWidth(truncateMiddle('研究产物/重要结果/factors.csv', 16)), 16);
  assert.equal(fitTwoSides('left', 'right', 20), 'left           right');
  assert.equal(displayWidth(fitTwoSides('工作区 ~/research/alphax', 'CSI 300', 30)), 30);
});

test('wrapDisplay preserves newlines, words and breaks CJK cleanly', () => {
  assert.deepEqual(wrapDisplay('abc def', 4), ['abc', 'def']);
  assert.deepEqual(wrapDisplay('中文测试', 4), ['中文', '测试']);
  assert.deepEqual(wrapDisplay('a\nb', 4), ['a', 'b']);
  assert.deepEqual(wrapDisplay('', 4), ['']);
  assert.deepEqual(wrapDisplay('AlphaX Inspector', 11), ['AlphaX', 'Inspector']);
  assert.deepEqual(wrapDisplay('short /longword', 6), ['short', '/longw', 'ord']);
});

test('symbol vocabulary stays single-cell and free of emoji', () => {
  for (const [name, glyph] of Object.entries(SYMBOLS)) {
    const expected = name === 'sparkline' ? 8 : 1;
    assert.equal(displayWidth(glyph), expected, `${name} width`);
    assert.ok(!/\p{Extended_Pictographic}/u.test(glyph), `${name} must not be emoji`);
  }
  assert.equal(SYMBOLS.brand, '◈');
  assert.equal(SYMBOLS.agent, 'α');
  assert.equal(SYMBOLS.result, '◇');
});

test('original brand emblem and pulse frames stay terminal-safe and compact', () => {
  assert.equal(BRAND_LOGO_LINES.length, 5);
  assert.equal(BRAND_LOGO_COMPACT_LINES.length, 3);
  assert.equal(BRAND_TAGLINE, 'A workspace for quantitative discovery.');
  const fullWidth = displayWidth(BRAND_LOGO_LINES[0]!);
  assert.ok(BRAND_LOGO_LINES.join('\n').includes(SYMBOLS.brand));
  for (const line of BRAND_LOGO_LINES) {
    assert.equal(displayWidth(line), fullWidth);
    assert.ok(!/\p{Extended_Pictographic}/u.test(line));
  }
  const compactWidth = displayWidth(BRAND_LOGO_COMPACT_LINES[0]!);
  assert.ok(BRAND_LOGO_COMPACT_LINES.join('\n').includes(SYMBOLS.brand));
  for (const line of BRAND_LOGO_COMPACT_LINES) {
    assert.equal(displayWidth(line), compactWidth);
  }
  for (const frame of RUNNING_FRAMES) {
    assert.equal(displayWidth(frame), 1);
    assert.ok(!/\p{Extended_Pictographic}/u.test(frame));
  }
  assert.equal(RUNNING_FRAMES[0], SYMBOLS.running);
});
