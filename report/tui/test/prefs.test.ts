import assert from 'node:assert/strict';
import { mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import test from 'node:test';
import { loadPrefs, prefsPath, savePrefs, updatePref } from '../src/prefs.js';

function withTempDir(run: (root: string) => void) {
  const root = mkdtempSync(join(tmpdir(), 'alphax-tui-prefs-'));
  try {
    run(root);
  } finally {
    rmSync(root, { recursive: true, force: true });
  }
}

test('prefs path respects XDG_CONFIG_HOME and HOME', () => {
  withTempDir((root) => {
    assert.equal(prefsPath({ XDG_CONFIG_HOME: root }), join(root, 'alphax', 'tui.json'));
    assert.equal(prefsPath({ HOME: join(root, 'home') }), join(root, 'home', '.config', 'alphax', 'tui.json'));
  });
});

test('missing or corrupt prefs fall back to defaults', () => {
  withTempDir((root) => {
    const path = join(root, 'tui.json');
    const defaults = loadPrefs(path);
    assert.equal(defaults.theme, 'quiet-quant');
    assert.equal(defaults.recent_session, null);
    assert.deepEqual(defaults.keymap, {});
    writeFileSync(path, '{broken', 'utf8');
    assert.deepEqual(loadPrefs(path), defaults);
    writeFileSync(path, JSON.stringify({ theme: 42, recentSession: 7, keymap: [] }), 'utf8');
    assert.deepEqual(loadPrefs(path), defaults);
  });
});

test('prefs round-trip ignores unknown and secret fields', () => {
  withTempDir((root) => {
    const path = join(root, 'nested', 'tui.json');
    savePrefs({
      theme: 'quiet-quant',
      recent_session: 'abc',
      recent_branch: 'main',
      sidebar_open: false,
      keymap: { help: 'f1' },
      api_key: 'should-never-be-written',
      base_url: 'https://secret.example',
    } as never, path);
    const raw = JSON.parse(readFileSync(path, 'utf8'));
    assert.equal('api_key' in raw, false);
    assert.equal('base_url' in raw, false);
    assert.equal(raw.theme, 'quiet-quant');
    assert.deepEqual(loadPrefs(path).keymap, { help: 'f1' });
    updatePref(path, 'theme', 'ansi');
    assert.equal(loadPrefs(path).theme, 'ansi');
    assert.equal(loadPrefs(path).recent_session, 'abc');
  });
});

test('invalid theme and keymap values are ignored on load', () => {
  withTempDir((root) => {
    const path = join(root, 'tui.json');
    mkdirSync(root, { recursive: true });
    writeFileSync(path, JSON.stringify({ theme: 'not-a-theme', keymap: { help: 1, quit: 'ctrl+q' } }), 'utf8');
    const loaded = loadPrefs(path);
    assert.equal(loaded.theme, 'quiet-quant');
    assert.deepEqual(loaded.keymap, { quit: 'ctrl+q' });
  });
});

test('legacy mist-blue theme preferences migrate to quiet-quant', () => {
  withTempDir((root) => {
    const path = join(root, 'tui.json');
    writeFileSync(path, JSON.stringify({ theme: 'alpha-day' }), 'utf8');
    assert.equal(loadPrefs(path).theme, 'quiet-quant');
  });
});
