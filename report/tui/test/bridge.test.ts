import assert from 'node:assert/strict';
import { PassThrough } from 'node:stream';
import test from 'node:test';
import { BridgeError, NodeBridgeClient } from '../src/bridge/client.js';
import type { BridgeEvent } from '../src/bridge/protocol.js';

const tick = () => new Promise<void>((resolve) => setImmediate(resolve));

function fakeChild() {
  const stdin = new PassThrough();
  const stdout = new PassThrough();
  const stderr = new PassThrough();
  const listeners = new Map<string, Array<(...args: unknown[]) => void>>();
  const child = {
    stdin,
    stdout,
    stderr,
    killed: false,
    exitCode: null as number | null,
    on(event: string, listener: (...args: unknown[]) => void) {
      const list = listeners.get(event) ?? [];
      list.push(listener);
      listeners.set(event, list);
      return child;
    },
    once(event: string, listener: (...args: unknown[]) => void) {
      const wrapped = (...args: unknown[]) => {
        const list = listeners.get(event) ?? [];
        listeners.set(event, list.filter((item) => item !== wrapped));
        listener(...args);
      };
      return child.on(event, wrapped);
    },
    kill() {
      child.killed = true;
      child.exitCode = 0;
      for (const listener of listeners.get('exit') ?? []) {
        listener(0, null);
      }
      return true;
    },
    emit(event: string, ...args: unknown[]) {
      for (const listener of listeners.get(event) ?? []) {
        listener(...args);
      }
    },
  };
  return { child, stdin, stdout, stderr };
}

test('client resolves request responses and rejects structured bridge errors', async () => {
  const fake = fakeChild();
  const client = new NodeBridgeClient({
    store: '/tmp/store',
    spawnFn: (() => fake.child) as never,
  });
  client.start();
  const first = client.request<unknown[]>('list_sessions');
  fake.stdout.write(`${JSON.stringify({ id: '1', ok: true, result: [] })}\n`);
  await tick();
  assert.deepEqual(await first, []);
  const second = client.request('open_session', { sessionId: 'missing' });
  let written = '';
  for (;;) {
    const chunk = fake.stdin.read();
    if (chunk === null) {
      break;
    }
    written += chunk.toString();
  }
  const request = JSON.parse(written.trim().split('\n').pop()!) as { id: string };
  const assertion = assert.rejects(second, (error: unknown) => {
    if (!(error instanceof BridgeError)) {
      return false;
    }
    assert.equal(error.code, 'invalid_argument');
    assert.match(error.message, /Unknown research session/);
    return true;
  });
  fake.stdout.write(`${JSON.stringify({ id: request.id, ok: false, error: { code: 'invalid_argument', message: 'Unknown research session' } })}\n`);
  await tick();
  await assertion;
  await client.close(20);
});

test('client handles chunked lines, malformed lines and dispatches events', async () => {
  const fake = fakeChild();
  const client = new NodeBridgeClient({
    store: '/tmp/store',
    spawnFn: (() => fake.child) as never,
  });
  const events: BridgeEvent[] = [];
  client.onEvent((event: BridgeEvent) => events.push(event));
  client.start();
  const pending = client.request('send', { prompt: 'hello', requestId: 'req-1' });
  const request = JSON.parse(fake.stdin.read()?.toString().trim() ?? '{}') as { id: string };
  const event = JSON.stringify({ event: 'agent_event', requestId: 'req-1', kind: 'text_delta', data: { text: 'hi' } });
  fake.stdout.write('not json\n');
  fake.stdout.write(`${event.slice(0, 20)}`);
  fake.stdout.write(`${event.slice(20)}\n${JSON.stringify({ id: request.id, ok: true, result: { requestId: 'req-1' } })}\n`);
  await tick();
  assert.deepEqual(await pending, { requestId: 'req-1' });
  assert.equal(events.length, 1);
  assert.equal(events[0].event, 'agent_event');
  await client.close(20);
});

test('client rejects pending requests when child exits and close is idempotent', async () => {
  const fake = fakeChild();
  const client = new NodeBridgeClient({
    store: '/tmp/store',
    spawnFn: (() => fake.child) as never,
  });
  client.start();
  const pending = client.request('refresh', {});
  fake.child.exitCode = 1;
  fake.child.emit('exit', 1, null);
  await assert.rejects(pending, (error: unknown) => {
    if (!(error instanceof BridgeError)) {
      return false;
    }
    return error.code === 'bridge_exited';
  });
  await client.close(20);
  await client.close(20);
});
