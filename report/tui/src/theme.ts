/**
 * Semantic themes and terminal background detection for the AlphaX TUI.
 * Role names and the auto background rule are adapted from dsh-TUI
 * (https://github.com/ccch1mneyyy/dsh-TUI, MIT License).
 */
export type ThemeName = 'alpha-night' | 'alpha-day' | 'ansi';
export type ThemePreference = ThemeName | 'auto';

export interface Theme {
  name: string;
  colors: Record<string, string>;
  ansi: boolean;
  noColor: boolean;
}

const NIGHT: Record<string, string> = {
  paper: '#151a23',
  surface: '#1b2230',
  line: '#516078',
  ink: '#e8e6e0',
  muted: '#aab5c9',
  subtle: '#8d9ab0',
  accent: '#9bbbf2',
  on_accent: '#162133',
  success: '#92c6aa',
  warning: '#e0ba7d',
  error: '#ec9da8',
  info: '#96cbd9',
  tool: '#242e40',
  selected: '#304260',
  prompt: '#171e29',
  user: '#e9a58e',
  console: '#111310',
  console_muted: '#b9c2b5',
  console_line: '#343a32',
};

const DAY: Record<string, string> = {
  paper: '#f5f7fb',
  surface: '#ffffff',
  line: '#a0b0ca',
  ink: '#2f3849',
  muted: '#495871',
  subtle: '#596882',
  accent: '#2e56a1',
  on_accent: '#ffffff',
  success: '#28614b',
  warning: '#78531a',
  error: '#a23e52',
  info: '#216278',
  tool: '#e9eff9',
  selected: '#dce7fa',
  prompt: '#f6f3ed',
  user: '#a14930',
  console: '#111310',
  console_muted: '#b9c2b5',
  console_line: '#343a32',
};

const ANSI: Record<string, string> = {
  paper: '#000000',
  surface: '#1c1c1c',
  line: '#666666',
  ink: '#e5e5e5',
  muted: '#b2b2b2',
  subtle: '#808080',
  accent: '#29b8db',
  on_accent: '#000000',
  success: '#23d18b',
  warning: '#f5f543',
  error: '#f14c4c',
  info: '#3b8eea',
  tool: '#1c1c1c',
  selected: '#3b3b3b',
  prompt: '#000000',
  user: '#e7a16b',
  console: '#000000',
  console_muted: '#b2b2b2',
  console_line: '#666666',
};

export const THEMES: Record<ThemeName, Theme> = {
  'alpha-night': { name: 'alpha-night', colors: NIGHT, ansi: false, noColor: false },
  'alpha-day': { name: 'alpha-day', colors: DAY, ansi: false, noColor: false },
  ansi: { name: 'ansi', colors: ANSI, ansi: true, noColor: false },
};

const BACKGROUND_PATTERN = /\x1b\]11;rgb:([0-9a-fA-F]{1,4})\/([0-9a-fA-F]{1,4})\/([0-9a-fA-F]{1,4})(?:\x07|\x1b\\)/;

export function getTheme(name: string): Theme {
  if (name in THEMES) {
    return THEMES[name as ThemeName];
  }
  throw new Error(`Unknown TUI theme: ${name}`);
}

export function noColorActive(env: NodeJS.ProcessEnv = process.env): boolean {
  return Boolean(env.NO_COLOR);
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
  let chosen = preference || env.ALPHAX_TUI_THEME || options.persisted || 'alpha-night';
  if (chosen === 'auto') {
    chosen = options.background === 'light' ? 'alpha-day' : 'alpha-night';
  }
  const selected = getTheme(chosen);
  if (noColorActive(env)) {
    return { name: selected.name, colors: {}, ansi: selected.ansi, noColor: true };
  }
  return selected;
}

export function backgroundForPalette(red: number, green: number, blue: number): 'light' | 'dark' {
  const luminance = (0.299 * red + 0.587 * green + 0.114 * blue) / 255;
  return luminance >= 0.6 ? 'light' : 'dark';
}

export function parseBackgroundResponse(text: string): 'light' | 'dark' | null {
  const match = BACKGROUND_PATTERN.exec(text);
  if (!match) {
    return null;
  }
  const channels = match.slice(1).map((part) => Math.floor(parseInt(part, 16) * 255 / (16 ** part.length - 1)));
  return backgroundForPalette(channels[0], channels[1], channels[2]);
}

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
