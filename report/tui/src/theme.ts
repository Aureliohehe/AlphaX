/**
 * Quiet Quant semantic theme tokens and terminal color-capability degradation.
 *
 * All component colors must come from this module's semantic tokens; components
 * must never embed raw color literals. The wireframe palette is dark-first and
 * intentionally low-chroma so quantitative risk signals remain legible.
 */
export type ThemeName = 'quiet-quant' | 'ansi';
export type ThemePreference = ThemeName | 'auto';
export type ColorMode = 'truecolor' | 'ansi256' | 'ansi16' | 'none';

export interface ThemeColors {
  background: string;
  surface: string;
  border: string;
  foreground: string;
  muted: string;
  accent: string;
  success: string;
  warning: string;
  error: string;
  /** Derived hierarchy roles; the nine Quiet Quant tokens remain the source. */
  strong: string;
  heading: string;
  secondary: string;
  onAccent: string;
  selected: string;
  prompt: string;
  tool: string;
  user: string;
  info: string;
  subtle: string;
}

export interface Theme {
  name: string;
  colors: ThemeColors;
  /** True when the palette is degraded to the 16-color terminal palette. */
  ansi: boolean;
  noColor: boolean;
  colorMode: ColorMode;
}

/**
 * The fixed Quiet Quant palette from the design brief. These nine tokens are
 * the source of truth; every other semantic role below aliases one of them.
 */
export const QUIET_QUANT_TOKENS = {
  background: '#101715',
  surface: '#19231E',
  border: '#303C35',
  foreground: '#D6DED5',
  muted: '#84958B',
  accent: '#B5CBA9',
  success: '#91B99B',
  warning: '#D3B77C',
  error: '#D18C8C',
} as const;

const TRUE_COLOR: ThemeColors = {
  ...QUIET_QUANT_TOKENS,
  strong: '#EFF4EE',
  heading: '#E4ECE4',
  secondary: '#ADBCB1',
  onAccent: QUIET_QUANT_TOKENS.background,
  selected: QUIET_QUANT_TOKENS.surface,
  prompt: QUIET_QUANT_TOKENS.surface,
  tool: QUIET_QUANT_TOKENS.surface,
  user: QUIET_QUANT_TOKENS.foreground,
  info: QUIET_QUANT_TOKENS.accent,
  subtle: QUIET_QUANT_TOKENS.muted,
};

/** xterm-256 approximations of the Quiet Quant palette. */
const ANSI256_COLORS: ThemeColors = {
  background: '#121212',
  surface: '#1C1C1C',
  border: '#444444',
  foreground: '#D7D7D7',
  muted: '#8A8A8A',
  accent: '#AFD7AF',
  success: '#87AF87',
  warning: '#D7AF87',
  error: '#D78787',
  strong: '#FFFFFF',
  heading: '#EEEEEE',
  secondary: '#B2BEB5',
  onAccent: '#121212',
  selected: '#1C1C1C',
  prompt: '#1C1C1C',
  tool: '#1C1C1C',
  user: '#D7D7D7',
  info: '#AFD7AF',
  subtle: '#8A8A8A',
};

/** 16-color named fallbacks. Relies on the user's terminal palette. */
const ANSI16_COLORS: ThemeColors = {
  background: 'black',
  surface: 'black',
  border: 'gray',
  foreground: 'white',
  muted: 'gray',
  accent: 'green',
  success: 'green',
  warning: 'yellow',
  error: 'red',
  strong: 'whiteBright',
  heading: 'whiteBright',
  secondary: 'white',
  onAccent: 'black',
  selected: 'black',
  prompt: 'black',
  tool: 'black',
  user: 'white',
  info: 'green',
  subtle: 'gray',
};

const EMPTY_COLORS = {} as ThemeColors;

function normalizeName(name: string): ThemeName | null {
  if (name === 'quiet-quant' || name === 'alpha-night' || name === 'alpha-day') {
    return 'quiet-quant';
  }
  if (name === 'ansi') {
    return 'ansi';
  }
  return null;
}

export function isValidThemeName(name: string): boolean {
  return name === 'auto' || normalizeName(name) !== null;
}

function buildTheme(canonical: ThemeName, mode: ColorMode): Theme {
  if (mode === 'none') {
    return {
      name: canonical,
      colors: EMPTY_COLORS,
      ansi: true,
      noColor: true,
      colorMode: 'none',
    };
  }
  if (canonical === 'ansi' || mode === 'ansi16') {
    return {
      name: canonical,
      colors: ANSI16_COLORS,
      ansi: true,
      noColor: false,
      colorMode: 'ansi16',
    };
  }
  if (mode === 'ansi256') {
    return {
      name: canonical,
      colors: ANSI256_COLORS,
      ansi: false,
      noColor: false,
      colorMode: 'ansi256',
    };
  }
  return {
    name: canonical,
    colors: TRUE_COLOR,
    ansi: false,
    noColor: false,
    colorMode: 'truecolor',
  };
}

export function getTheme(
  name: string,
  options: { colorMode?: ColorMode } = {},
): Theme {
  const canonical = normalizeName(name);
  if (!canonical) {
    throw new Error(`Unknown TUI theme: ${name}`);
  }
  if (canonical === 'ansi') {
    return buildTheme('ansi', 'ansi16');
  }
  return buildTheme(canonical, options.colorMode ?? 'truecolor');
}

export const THEMES: Record<ThemeName, Theme> = {
  'quiet-quant': getTheme('quiet-quant'),
  ansi: getTheme('ansi'),
};

export const THEME_ORDER: ThemeName[] = ['quiet-quant', 'ansi'];

export function noColorActive(env: NodeJS.ProcessEnv = process.env): boolean {
  return Boolean(env.NO_COLOR) && env.NO_COLOR !== '0';
}

/**
 * Determine terminal color depth from standard environment variables.
 * `ALPHAX_TUI_COLOR` may force one of truecolor|ansi256|ansi16|none.
 */
export function detectColorMode(env: NodeJS.ProcessEnv = process.env): ColorMode {
  const override = (env.ALPHAX_TUI_COLOR ?? '').toLowerCase();
  if (override === 'truecolor' || override === 'ansi256' || override === 'ansi16' || override === 'none') {
    return override;
  }
  if (noColorActive(env)) {
    return 'none';
  }
  const force = env.FORCE_COLOR;
  if (force === '0' || force === 'false') {
    return 'none';
  }
  if (force === '3' || force === 'true') {
    return 'truecolor';
  }
  if (force === '2') {
    return 'ansi256';
  }
  if (force === '1') {
    return 'ansi16';
  }
  const colorterm = (env.COLORTERM ?? '').toLowerCase();
  if (colorterm === 'truecolor' || colorterm === '24bit') {
    return 'truecolor';
  }
  const term = (env.TERM ?? '').toLowerCase();
  if (term.includes('direct') || term.includes('truecolor')) {
    return 'truecolor';
  }
  if (term.includes('256')) {
    return 'ansi256';
  }
  return 'ansi16';
}

export function interactiveSupported(env: NodeJS.ProcessEnv = process.env): boolean {
  return !noColorActive(env) && (env.TERM ?? '').toLowerCase() !== 'dumb';
}

export function resolveTheme(
  preference?: string | null,
  options: {
    env?: NodeJS.ProcessEnv;
    background?: 'light' | 'dark' | null;
    persisted?: string | null;
  } = {},
): Theme {
  const env = options.env ?? process.env;
  let chosen = preference || env.ALPHAX_TUI_THEME || options.persisted || 'quiet-quant';
  if (chosen === 'auto') {
    chosen = 'quiet-quant';
  }
  const canonical = normalizeName(chosen);
  if (!canonical) {
    throw new Error(`Unknown TUI theme: ${chosen}`);
  }
  const mode = detectColorMode(env);
  if (canonical === 'ansi') {
    return buildTheme('ansi', mode === 'none' ? 'none' : 'ansi16');
  }
  return buildTheme('quiet-quant', mode);
}

export function backgroundForPalette(red: number, green: number, blue: number): 'light' | 'dark' {
  const luminance = (0.299 * red + 0.587 * green + 0.114 * blue) / 255;
  return luminance >= 0.6 ? 'light' : 'dark';
}

const BACKGROUND_PATTERN = /\x1b\]11;rgb:([0-9a-fA-F]{1,4})\/([0-9a-fA-F]{1,4})\/([0-9a-fA-F]{1,4})(?:\x07|\x1b\\)/;

export function parseBackgroundResponse(text: string): 'light' | 'dark' | null {
  const match = BACKGROUND_PATTERN.exec(text);
  if (!match) {
    return null;
  }
  const channels = match.slice(1).map((part) => Math.floor(parseInt(part, 16) * 255 / (16 ** part.length - 1)));
  return backgroundForPalette(channels[0], channels[1], channels[2]);
}

/** Kept for terminals that want to query OSC 11 before selecting light/dark surfaces. */
export function detectBackground(timeoutMs = 150): Promise<'light' | 'dark' | null> {
  if (!process.stdin.isTTY || !process.stdout.isTTY) {
    return Promise.resolve(null);
  }
  return new Promise((resolve) => {
    let rawWasSet = false;
    let finished = false;
    let data = '';
    const finish = (value: 'light' | 'dark' | null) => {
      if (finished) {
        return;
      }
      finished = true;
      clearTimeout(timer);
      process.stdin.off('data', onData);
      if (rawWasSet) {
        try {
          process.stdin.setRawMode(false);
        } catch {
          /* ignore */
        }
        process.stdin.pause();
      }
      resolve(value);
    };
    const onData = (chunk: Buffer | string) => {
      data += chunk.toString();
      const parsed = parseBackgroundResponse(data);
      if (parsed) {
        finish(parsed);
      } else if (data.includes('\x07') || data.includes('\x1b\\')) {
        finish(null);
      }
    };
    const timer = setTimeout(() => finish(null), timeoutMs);
    try {
      process.stdin.setRawMode(true);
      rawWasSet = true;
      process.stdin.resume();
      process.stdin.on('data', onData);
      process.stdout.write('\x1b]11;?\x1b\\');
    } catch {
      finish(null);
    }
  });
}
