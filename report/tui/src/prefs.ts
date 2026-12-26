/** Persistent TUI preferences; never stores secrets. */
import { mkdirSync, readFileSync, renameSync, writeFileSync, unlinkSync } from 'node:fs';
import { homedir } from 'node:os';
import { dirname, join } from 'node:path';
import { randomUUID } from 'node:crypto';

export interface Prefs {
  theme: string;
  recent_session: string | null;
  recent_branch: string | null;
  sidebar_open: boolean;
  keymap: Record<string, string>;
}

export const DEFAULT_PREFS: Prefs = {
  theme: 'quiet-quant',
  recent_session: null,
  recent_branch: null,
  sidebar_open: true,
  keymap: {},
};

const VALID_THEMES = new Set(['quiet-quant', 'ansi', 'auto', 'alpha-night', 'alpha-day']);
const ALLOWED_KEYS = new Set(Object.keys(DEFAULT_PREFS));

export function prefsPath(env: NodeJS.ProcessEnv = process.env): string {
  const configHome = env.XDG_CONFIG_HOME;
  if (configHome) {
    return join(configHome, 'alphax', 'tui.json');
  }
  const base = env.HOME || homedir();
  return join(base, '.config', 'alphax', 'tui.json');
}

function clean(value: unknown): Prefs {
  const cleaned: Prefs = { ...DEFAULT_PREFS, keymap: {} };
  if (typeof value !== 'object' || value === null || Array.isArray(value)) {
    return cleaned;
  }
  const source = value as Record<string, unknown>;
  if (typeof source.theme === 'string' && VALID_THEMES.has(source.theme)) {
    cleaned.theme = source.theme === 'alpha-night' || source.theme === 'alpha-day'
      ? 'quiet-quant'
      : source.theme;
  }
  for (const key of ['recent_session', 'recent_branch'] as const) {
    if (source[key] === null || typeof source[key] === 'string') {
      cleaned[key] = source[key] as string | null;
    }
  }
  if (typeof source.sidebar_open === 'boolean') {
    cleaned.sidebar_open = source.sidebar_open;
  }
  if (typeof source.keymap === 'object' && source.keymap !== null && !Array.isArray(source.keymap)) {
    const keymap: Record<string, string> = {};
    for (const [action, binding] of Object.entries(source.keymap as Record<string, unknown>)) {
      if (action && typeof binding === 'string' && binding) {
        keymap[action] = binding;
      }
    }
    cleaned.keymap = keymap;
  }
  return cleaned;
}

export function loadPrefs(path?: string, env: NodeJS.ProcessEnv = process.env): Prefs {
  const target = path ?? prefsPath(env);
  try {
    return clean(JSON.parse(readFileSync(target, 'utf8')));
  } catch {
    return clean({});
  }
}

export function savePrefs(preferences: unknown, path?: string, env: NodeJS.ProcessEnv = process.env): Prefs {
  const target = path ?? prefsPath(env);
  const cleaned = clean(preferences);
  mkdirSync(dirname(target), { recursive: true });
  const temporary = join(dirname(target), `.${target.split('/').pop()}.${randomUUID()}.tmp`);
  try {
    writeFileSync(temporary, `${JSON.stringify(cleaned, null, 2)}\n`, 'utf8');
    renameSync(temporary, target);
  } finally {
    try {
      unlinkSync(temporary);
    } catch {
      /* already renamed */
    }
  }
  return cleaned;
}

export function updatePref(path: string | undefined, key: string, value: unknown, env: NodeJS.ProcessEnv = process.env): Prefs {
  if (!ALLOWED_KEYS.has(key)) {
    throw new Error(`Unknown TUI preference: ${key}`);
  }
  const current = loadPrefs(path, env) as unknown as Record<string, unknown>;
  current[key] = value;
  return savePrefs(current, path, env);
}
