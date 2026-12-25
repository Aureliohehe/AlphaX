import { spawn, type ChildProcessWithoutNullStreams } from 'node:child_process';
import { existsSync } from 'node:fs';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import type { BridgeEvent, BridgeResponse } from './protocol.js';

export class BridgeError extends Error {
  readonly code: string;

  constructor(code: string, message: string) {
    super(message);
    this.name = 'BridgeError';
    this.code = code;
  }
}

export interface BridgeClientOptions {
  store: string;
  repoRoot?: string;
  python?: string;
  env?: NodeJS.ProcessEnv;
  spawnFn?: typeof spawn;
}

interface Pending {
  resolve: (value: unknown) => void;
  reject: (error: Error) => void;
}

export class NodeBridgeClient {
  private readonly options: BridgeClientOptions;
  private readonly repoRoot: string;
  private readonly env: NodeJS.ProcessEnv;
  private child: ChildProcessWithoutNullStreams | null = null;
  private buffer = '';
  private stderrBuffer = '';
  private nextId = 1;
  private readonly pending = new Map<string, Pending>();
  private readonly handlers = new Set<(event: BridgeEvent) => void>();
  private readonly bufferedEvents: BridgeEvent[] = [];
  private closed = false;
  private closing: Promise<void> | null = null;

  constructor(options: BridgeClientOptions) {
    this.options = options;
    this.repoRoot = options.repoRoot ?? fileURLToPath(new URL('../../../../', import.meta.url));
    this.env = { ...process.env, ...options.env };
  }

  get stderr(): string {
    return this.stderrBuffer;
  }

  onEvent(handler: (event: BridgeEvent) => void): () => void {
    this.handlers.add(handler);
    if (this.bufferedEvents.length > 0) {
      const queued = this.bufferedEvents.splice(0, this.bufferedEvents.length);
      for (const event of queued) {
        handler(event);
      }
    }
    return () => {
      this.handlers.delete(handler);
    };
  }

  start(): void {
    if (this.child !== null) {
      return;
    }
    const python = this.resolvePython();
    const spawnFn = this.options.spawnFn ?? spawn;
    const pythonPath = [join(this.repoRoot, 'quant-method', 'alphacrafter'), this.env.PYTHONPATH]
      .filter(Boolean)
      .join(':');
    const env: NodeJS.ProcessEnv = { ...this.env, PYTHONPATH: pythonPath };
    const child = spawnFn(
      python,
      ['-m', 'alphax.tui_bridge', '--store', this.options.store],
      { cwd: this.repoRoot, env, stdio: ['pipe', 'pipe', 'pipe'] },
    ) as ChildProcessWithoutNullStreams;
    this.child = child;
    child.stdout.setEncoding('utf8');
    child.stderr.setEncoding('utf8');
    child.stdout.on('data', (chunk: string | Buffer) => this.onStdout(String(chunk)));
    child.stderr.on('data', (chunk: string | Buffer) => {
      this.stderrBuffer = `${this.stderrBuffer}${String(chunk)}`.slice(-65536);
    });
    child.stdin.on('error', () => {
      /* child exited; handled by exit event */
    });
    child.on('error', (error: Error) => {
      this.rejectAll(new BridgeError('bridge_start_failed', error.message));
    });
    child.on('exit', (code: number | null, signal: NodeJS.Signals | null) => {
      this.child = null;
      const detail = this.stderrBuffer.trim();
      const suffix = detail ? `: ${detail}` : '';
      this.rejectAll(new BridgeError(
        'bridge_exited',
        `Python TUI bridge exited (${code ?? signal ?? 'unknown'})${suffix}`,
      ));
    });
  }

  private resolvePython(): string {
    if (this.options.python) {
      return this.options.python;
    }
    if (this.env.ALPHAX_PYTHON) {
      return this.env.ALPHAX_PYTHON;
    }
    if (this.env.PYTHON) {
      return this.env.PYTHON;
    }
    if (this.env.VIRTUAL_ENV) {
      const candidate = join(this.env.VIRTUAL_ENV, 'bin', 'python');
      if (existsSync(candidate)) {
        return candidate;
      }
    }
    const local = join(this.repoRoot, '.venv', 'bin', 'python');
    if (existsSync(local)) {
      return local;
    }
    return 'python3';
  }

  private onStdout(chunk: string): void {
    this.buffer += chunk;
    let newline = this.buffer.indexOf('\n');
    while (newline >= 0) {
      const line = this.buffer.slice(0, newline).trim();
      this.buffer = this.buffer.slice(newline + 1);
      if (line) {
        this.handleLine(line);
      }
      newline = this.buffer.indexOf('\n');
    }
  }

  private handleLine(line: string): void {
    let payload: unknown;
    try {
      payload = JSON.parse(line);
    } catch {
      return;
    }
    if (typeof payload !== 'object' || payload === null) {
      return;
    }
    const record = payload as Record<string, unknown>;
    if (typeof record.event === 'string') {
      const event = record as unknown as BridgeEvent;
      if (this.handlers.size === 0) {
        this.bufferedEvents.push(event);
      } else {
        for (const handler of this.handlers) {
          handler(event);
        }
      }
      return;
    }
    const id = record.id;
    if (typeof id !== 'string') {
      return;
    }
    const pending = this.pending.get(id);
    if (!pending) {
      return;
    }
    this.pending.delete(id);
    const response = record as unknown as BridgeResponse;
    if (response.ok) {
      pending.resolve(response.result);
    } else {
      const code = response.error?.code ?? 'bridge_error';
      const message = response.error?.message ?? 'Unknown bridge error';
      pending.reject(new BridgeError(code, message));
    }
  }

  private rejectAll(error: Error): void {
    const pending = [...this.pending.values()];
    this.pending.clear();
    for (const item of pending) {
      item.reject(error);
    }
  }

  request<T = unknown>(method: string, params: Record<string, unknown> = {}): Promise<T> {
    if (this.closed) {
      return Promise.reject(new BridgeError('bridge_closed', 'Bridge client is closed'));
    }
    if (!this.child) {
      this.start();
    }
    const child = this.child;
    if (!child) {
      return Promise.reject(new BridgeError('bridge_start_failed', 'Could not start Python TUI bridge'));
    }
    const id = String(this.nextId++);
    return new Promise<T>((resolve, reject) => {
      this.pending.set(id, { resolve: resolve as (value: unknown) => void, reject });
      try {
        child.stdin.write(`${JSON.stringify({ id, method, params })}\n`);
      } catch (error) {
        this.pending.delete(id);
        reject(error instanceof Error ? error : new Error(String(error)));
      }
    });
  }

  async close(timeoutMs = 2000): Promise<void> {
    if (this.closing) {
      return this.closing;
    }
    this.closed = true;
    this.closing = (async () => {
      const child = this.child;
      if (!child) {
        this.rejectAll(new BridgeError('bridge_closed', 'Bridge client closed'));
        return;
      }
      const exited = new Promise<void>((resolve) => {
        if (child.exitCode !== null) {
          resolve();
          return;
        }
        child.once('exit', () => resolve());
      });
      try {
        child.stdin.write(`${JSON.stringify({ id: `close-${this.nextId++}`, method: 'close', params: {} })}\n`);
      } catch {
        /* stdin may already be closed */
      }
      await Promise.race([exited, new Promise<void>((resolve) => setTimeout(resolve, Math.max(10, timeoutMs)))]);
      if (child.exitCode === null) {
        child.kill('SIGTERM');
        await Promise.race([exited, new Promise<void>((resolve) => setTimeout(resolve, 200))]);
      }
      if (child.exitCode === null) {
        child.kill('SIGKILL');
      }
      this.rejectAll(new BridgeError('bridge_closed', 'Bridge client closed'));
    })();
    return this.closing;
  }
}
