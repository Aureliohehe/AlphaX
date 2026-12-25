import React from 'react';
import { resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { parseArgs } from 'node:util';
import { render } from 'ink';
import { AlphaXTuiApp } from './app.js';
import { NodeBridgeClient } from './bridge/client.js';
import { TuiController } from './controller.js';
import { loadPrefs } from './prefs.js';
import { PrototypeScreen } from './prototype/PrototypeScreen.js';
import { detectBackground, interactiveSupported, resolveTheme, THEMES } from './theme.js';

export interface CliArgs {
  store: string;
  session?: string;
  branch?: string;
  theme?: string;
  prototype: boolean;
}

export function parseCliArgs(argv: string[], env: NodeJS.ProcessEnv = process.env): CliArgs {
  const { values } = parseArgs({
    args: argv,
    options: {
      store: { type: 'string' },
      session: { type: 'string' },
      branch: { type: 'string' },
      theme: { type: 'string' },
      prototype: { type: 'boolean', default: false },
    },
    allowPositionals: false,
  });
  return {
    store: values.store ?? env.ALPHAX_TUI_STORE ?? 'research-local',
    session: values.session,
    branch: values.branch,
    theme: values.theme,
    prototype: Boolean(values.prototype),
  };
}

interface RenderInstanceLike {
  unmount: () => void;
  waitUntilExit: () => Promise<unknown>;
}

export interface CliOptions {
  env?: NodeJS.ProcessEnv;
  cwd?: string;
  stderr?: NodeJS.WritableStream;
  stdout?: NodeJS.WriteStream;
  renderFn?: (node: React.ReactElement, options: Record<string, unknown>) => RenderInstanceLike;
}

function errorLine(message: string): string {
  return `${message}\n`;
}

export async function runCli(argv: string[] = process.argv.slice(2), options: CliOptions = {}): Promise<number> {
  const env = options.env ?? process.env;
  const stderr = options.stderr ?? process.stderr;
  const cwd = options.cwd ?? process.cwd();
  let args: CliArgs;
  try {
    args = parseCliArgs(argv, env);
  } catch (error) {
    stderr.write(errorLine(error instanceof Error ? error.message : String(error)));
    return 2;
  }
  if (args.branch && !args.session) {
    stderr.write(errorLine('Use --branch together with --session.'));
    return 2;
  }
  if (!interactiveSupported(env)) {
    if (env.NO_COLOR) {
      stderr.write(errorLine(
        'Interactive TUI is unavailable when NO_COLOR is set. Unset NO_COLOR (or use the non-interactive CLI commands).',
      ));
    } else {
      stderr.write(errorLine('Interactive TUI requires an ANSI-capable terminal (TERM=dumb is not supported).'));
    }
    return 2;
  }
  const prefs = loadPrefs(undefined, env);
  const preference = args.theme || env.ALPHAX_TUI_THEME || prefs.theme || 'alpha-night';
  if (preference !== 'auto' && !(preference in THEMES)) {
    stderr.write(errorLine(`Unknown TUI theme: ${preference}`));
    return 2;
  }
  const background = preference === 'auto' ? await detectBackground() : null;
  const theme = resolveTheme(preference, { env, background });
  const renderFn = options.renderFn ?? ((node, renderOptions) => render(node, renderOptions));
  const store = resolve(cwd, args.store);
  const renderOptions: Record<string, unknown> = {
    exitOnCtrlC: false,
    patchConsole: false,
    alternateScreen: true,
    interactive: Boolean((options.stdout ?? process.stdout).isTTY),
  };
  if (options.stdout) {
    renderOptions.stdout = options.stdout;
  }

  if (args.prototype) {
    let instance: RenderInstanceLike | undefined;
    try {
      instance = renderFn(
        React.createElement(PrototypeScreen, { columns: options.stdout?.columns ?? process.stdout.columns ?? 100, theme }),
        renderOptions,
      );
      await instance.waitUntilExit();
      return 0;
    } catch (error) {
      stderr.write(errorLine(error instanceof Error ? error.message : String(error)));
      return 1;
    } finally {
      instance?.unmount();
    }
  }

  const client = new NodeBridgeClient({ store, env });
  const controller = new TuiController(client);
  if (args.session) {
    try {
      await controller.openSession(args.session, args.branch);
    } catch (error) {
      stderr.write(errorLine(error instanceof Error ? error.message : String(error)));
      await controller.close(100);
      return 2;
    }
  }
  let instance: RenderInstanceLike | undefined;
  const onSigterm = () => {
    instance?.unmount();
    void controller.close(200).finally(() => process.exit(143));
  };
  try {
    process.on('SIGTERM', onSigterm);
  } catch {
    /* signal registration optional in tests */
  }
  try {
    instance = renderFn(
      React.createElement(AlphaXTuiApp, {
        controller,
        store,
        uiTheme: theme,
        env,
      }),
      renderOptions,
    );
    await instance.waitUntilExit();
    return 0;
  } catch (error) {
    stderr.write(errorLine(error instanceof Error ? error.message : String(error)));
    return 1;
  } finally {
    process.off('SIGTERM', onSigterm);
    await controller.close(2000);
  }
}

async function main(): Promise<void> {
  const code = await runCli();
  process.exitCode = code;
}

if (process.argv[1] && fileURLToPath(import.meta.url) === resolve(process.argv[1])) {
  void main().catch((error) => {
    process.stderr.write(`${error instanceof Error ? error.message : String(error)}\n`);
    process.exitCode = 1;
  });
}
