import assert from 'node:assert/strict';
import test from 'node:test';
import {
  THEMES,
  backgroundForPalette,
  getTheme,
  interactiveSupported,
  parseBackgroundResponse,
  resolveTheme,
} from '../src/theme.js';

const REQUIRED_ROLES = [
  'paper', 'surface', 'line', 'ink', 'muted', 'subtle', 'accent', 'on_accent',
  'success', 'warning', 'error', 'info', 'tool', 'selected', 'prompt', 'user',
];

test('builtin themes define all semantic roles and mist-blue night paper', () => {
  for (const name of ['alpha-night', 'alpha-day', 'ansi'] as const) {
    const selected = getTheme(name);
    for (const role of REQUIRED_ROLES) {
      assert.ok(role in selected.colors, `${name} missing ${role}`);
    }
    assert.equal(selected.name, name);
  }
  assert.notEqual(getTheme('alpha-night').colors.paper, getTheme('alpha-day').colors.paper);
  assert.equal(getTheme('alpha-night').colors.paper, '#151a23');
  assert.equal(getTheme('ansi').ansi, true);
  assert.deepEqual(Object.keys(THEMES).sort(), ['alpha-day', 'alpha-night', 'ansi']);
});

test('resolveTheme applies precedence and auto background fallback', () => {
  assert.equal(resolveTheme('alpha-day').name, 'alpha-day');
  const env = { ALPHAX_TUI_THEME: 'ansi' };
  assert.equal(resolveTheme(undefined, { env, persisted: 'alpha-day' }).name, 'ansi');
  assert.equal(resolveTheme('alpha-night', { env, persisted: 'alpha-day' }).name, 'alpha-night');
  assert.equal(resolveTheme(undefined, { persisted: 'alpha-day' }).name, 'alpha-day');
  assert.equal(resolveTheme(undefined).name, 'alpha-night');
  assert.equal(resolveTheme('auto', { background: 'light' }).name, 'alpha-day');
  assert.equal(resolveTheme('auto', { background: 'dark' }).name, 'alpha-night');
  assert.equal(resolveTheme('auto', { background: null }).name, 'alpha-night');
  assert.throws(() => resolveTheme('missing-theme'), /Unknown TUI theme/);
});

test('NO_COLOR and TERM=dumb are refused and plain theme has no palette', () => {
  const plain = resolveTheme('alpha-night', { env: { NO_COLOR: '1' } });
  assert.equal(plain.noColor, true);
  assert.deepEqual(plain.colors, {});
  assert.equal(interactiveSupported({ NO_COLOR: '1' }), false);
  assert.equal(interactiveSupported({ TERM: 'dumb' }), false);
  assert.equal(interactiveSupported({ TERM: 'xterm-256color' }), true);
  assert.equal(interactiveSupported({ TERM: 'screen-256color', TMUX: '/tmp/tmux' }), true);
});

test('OSC 11 background responses map to light/dark', () => {
  assert.equal(parseBackgroundResponse('\x1b]11;rgb:ffff/ffff/ffff\x1b\\'), 'light');
  assert.equal(parseBackgroundResponse('\x1b]11;rgb:0000/0000/0000\x07'), 'dark');
  assert.equal(parseBackgroundResponse('\x1b]11;rgb:8080/8080/8080\x1b\\'), 'dark');
  assert.equal(parseBackgroundResponse('not a terminal response'), null);
  assert.equal(backgroundForPalette(255, 255, 255), 'light');
  assert.equal(backgroundForPalette(0, 0, 0), 'dark');
});
