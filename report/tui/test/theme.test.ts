import assert from 'node:assert/strict';
import test from 'node:test';
import {
  THEMES,
  QUIET_QUANT_TOKENS,
  backgroundForPalette,
  detectColorMode,
  getTheme,
  interactiveSupported,
  isValidThemeName,
  parseBackgroundResponse,
  resolveTheme,
} from '../src/theme.js';

const REQUIRED_ROLES = [
  'background', 'surface', 'border', 'foreground', 'muted', 'accent',
  'success', 'warning', 'error', 'strong', 'heading', 'secondary',
  'onAccent', 'selected', 'prompt', 'tool', 'user', 'info', 'subtle',
];

test('Quiet Quant defines the fixed semantic palette and all roles', () => {
  assert.deepEqual(QUIET_QUANT_TOKENS, {
    background: '#101715',
    surface: '#19231E',
    border: '#303C35',
    foreground: '#D6DED5',
    muted: '#84958B',
    accent: '#B5CBA9',
    success: '#91B99B',
    warning: '#D3B77C',
    error: '#D18C8C',
  });
  const theme = getTheme('quiet-quant');
  for (const role of REQUIRED_ROLES) {
    assert.ok(role in theme.colors, `quiet-quant missing ${role}`);
  }
  assert.equal(theme.colors.background, QUIET_QUANT_TOKENS.background);
  assert.equal(theme.colors.foreground, QUIET_QUANT_TOKENS.foreground);
  assert.equal(theme.colors.strong, '#EFF4EE');
  assert.equal(theme.colors.heading, '#E4ECE4');
  assert.equal(theme.colors.secondary, '#ADBCB1');
  assert.equal(theme.colors.user, QUIET_QUANT_TOKENS.foreground);
  assert.equal(theme.colors.onAccent, QUIET_QUANT_TOKENS.background);
  assert.equal(theme.colorMode, 'truecolor');
  assert.equal(theme.ansi, false);
  assert.deepEqual(Object.keys(THEMES).sort(), ['ansi', 'quiet-quant']);
  assert.equal(isValidThemeName('alpha-night'), true);
  assert.equal(isValidThemeName('missing'), false);
});

test('non-TrueColor terminals degrade to 256-color and 16-color palettes', () => {
  const ansi256 = getTheme('quiet-quant', { colorMode: 'ansi256' });
  assert.equal(ansi256.colorMode, 'ansi256');
  assert.equal(ansi256.ansi, false);
  assert.match(ansi256.colors.background, /^#[0-9A-F]{6}$/i);
  assert.notEqual(ansi256.colors.background, QUIET_QUANT_TOKENS.background);

  const ansi16 = getTheme('quiet-quant', { colorMode: 'ansi16' });
  assert.equal(ansi16.colorMode, 'ansi16');
  assert.equal(ansi16.ansi, true);
  assert.equal(ansi16.colors.background, 'black');
  assert.equal(ansi16.colors.accent, 'green');
  assert.equal(ansi16.colors.warning, 'yellow');
  assert.equal(ansi16.colors.error, 'red');
  assert.equal(ansi16.colors.strong, 'whiteBright');
  assert.equal(ansi16.colors.secondary, 'white');

  const explicit = getTheme('ansi');
  assert.equal(explicit.name, 'ansi');
  assert.equal(explicit.colorMode, 'ansi16');
  assert.equal(explicit.colors.foreground, 'white');
});

test('detectColorMode follows env, force flags and explicit override', () => {
  assert.equal(detectColorMode({ COLORTERM: 'truecolor', TERM: 'xterm-256color' }), 'truecolor');
  assert.equal(detectColorMode({ COLORTERM: '24bit', TERM: 'xterm-256color' }), 'truecolor');
  assert.equal(detectColorMode({ TERM: 'xterm-256color' }), 'ansi256');
  assert.equal(detectColorMode({ TERM: 'xterm' }), 'ansi16');
  assert.equal(detectColorMode({ TERM: 'xterm-256color', NO_COLOR: '1' }), 'none');
  assert.equal(detectColorMode({ TERM: 'xterm-256color', FORCE_COLOR: '0' }), 'none');
  assert.equal(detectColorMode({ TERM: 'xterm', FORCE_COLOR: '3' }), 'truecolor');
  assert.equal(detectColorMode({ TERM: 'xterm', ALPHAX_TUI_COLOR: 'ansi16' }), 'ansi16');
});

test('resolveTheme applies precedence, aliases and color degradation', () => {
  const env = { COLORTERM: 'truecolor', TERM: 'xterm-256color' };
  assert.equal(resolveTheme('quiet-quant', { env }).colors.background, QUIET_QUANT_TOKENS.background);
  assert.equal(resolveTheme('alpha-night', { env }).name, 'quiet-quant');
  assert.equal(resolveTheme('alpha-day', { env }).name, 'quiet-quant');
  assert.equal(resolveTheme('auto', { env }).name, 'quiet-quant');
  assert.equal(resolveTheme(undefined, { env: { ...env } }).name, 'quiet-quant');
  assert.equal(resolveTheme(undefined, { env: { TERM: 'xterm-256color', ALPHAX_TUI_THEME: 'ansi' } }).name, 'ansi');
  assert.equal(resolveTheme(undefined, { env, persisted: 'ansi' }).name, 'ansi');
  assert.equal(resolveTheme('quiet-quant', { env: { TERM: 'xterm-256color' } }).colorMode, 'ansi256');
  assert.throws(() => resolveTheme('missing-theme'), /Unknown TUI theme/);
});

test('NO_COLOR and TERM=dumb are refused and plain theme has no palette', () => {
  const plain = resolveTheme('quiet-quant', { env: { NO_COLOR: '1' } });
  assert.equal(plain.noColor, true);
  assert.equal(plain.colorMode, 'none');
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
