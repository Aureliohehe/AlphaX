import React, { useEffect, useState } from 'react';
import { Box, Text, useApp, useInput, useStdin } from 'ink';
import type { Theme } from '../theme.js';

interface LogEntry {
  kind: 'user' | 'info' | 'success' | 'error' | 'approval';
  text: string;
}

const HELP_LINES = [
  '快捷键',
  'F1 / ?        打开或关闭帮助',
  'F6            切换焦点（输入区 / 执行日志）',
  'Ctrl+B        打开或关闭侧栏',
  'Esc           关闭浮层 / 退出',
  '命令：/run /permission /fail /help',
];

export function PrototypeScreen({ columns, theme }: { columns: number; theme: Theme }) {
  const app = useApp();
  const { stdin } = useStdin();
  const [input, setInput] = useState('');
  const [logs, setLogs] = useState<LogEntry[]>([
    { kind: 'info', text: '等待任务。输入 /run 启动演示执行。' },
  ]);
  const [status, setStatus] = useState('空闲');
  const [focus, setFocus] = useState<'input' | 'log'>('input');
  const [sidebarOpen, setSidebarOpen] = useState(true);
  const [helpOpen, setHelpOpen] = useState(false);
  const [approvalOpen, setApprovalOpen] = useState(false);

  useEffect(() => {
    const onData = (chunk: Buffer | string) => {
      const data = chunk.toString();
      if (data.includes('\u001bOP') || data.includes('\u001b[11~') || data.includes('\u001b[[A')) {
        setHelpOpen(true);
      }
      if (data.includes('\u001b[17~')) {
        setFocus((current) => (current === 'input' ? 'log' : 'input'));
      }
    };
    stdin.on('data', onData);
    return () => {
      stdin.off('data', onData);
    };
  }, [stdin]);

  const append = (...entries: LogEntry[]) => {
    setLogs((current) => [...current, ...entries]);
  };

  const runDemo = () => {
    append(
      { kind: 'user', text: '/run' },
      { kind: 'info', text: '[run] 启动因子验证' },
      { kind: 'info', text: '[run] 回放行情数据 · 合成示例' },
      { kind: 'success', text: '完成 · 退出码 0 · 产出 3 项' },
    );
    setStatus('已完成');
  };

  const submit = (text: string) => {
    const command = text.trim();
    if (!command) return;
    if (command === '/run') {
      runDemo();
    } else if (command === '/fail') {
      append(
        { kind: 'user', text: '/fail' },
        { kind: 'error', text: '失败 · 退出码 1 · 模拟因子校验错误' },
      );
      setStatus('失败');
    } else if (command === '/permission') {
      append({ kind: 'user', text: '/permission' });
      setApprovalOpen(true);
    } else if (command === '/help') {
      setHelpOpen(true);
    } else {
      append({ kind: 'user', text }, { kind: 'info', text: `已收到演示输入：${command}` });
    }
    setInput('');
  };

  useInput((value, key) => {
    if (key.escape) {
      if (helpOpen) {
        setHelpOpen(false);
        return;
      }
      if (approvalOpen) {
        setApprovalOpen(false);
        append({ kind: 'info', text: '已取消写入审批' });
        return;
      }
      app.exit();
      return;
    }
    if (helpOpen) {
      return;
    }
    if (approvalOpen) {
      if (value.toLowerCase() === 'y') {
        setApprovalOpen(false);
        append({ kind: 'approval', text: '已允许写入工作区' });
        setStatus('已授权');
      } else if (value.toLowerCase() === 'n') {
        setApprovalOpen(false);
        append({ kind: 'approval', text: '已拒绝写入' });
      }
      return;
    }
    if (value === '?') {
      setHelpOpen(true);
      return;
    }
    if (value === 'q' && input === '') {
      app.exit();
      return;
    }
    if (key.ctrl && value === 'b') {
      setSidebarOpen((open) => !open);
      return;
    }
    if (key.return) {
      submit(input);
      return;
    }
    if (key.backspace) {
      setInput((current) => current.slice(0, -1));
      return;
    }
    if (!key.ctrl && !key.meta && value && value !== '\r' && value !== '\n') {
      setInput((current) => current + value);
    }
  });

  const logColor = (kind: LogEntry['kind']) => {
    if (kind === 'error') return theme.colors.error;
    if (kind === 'success') return theme.colors.success;
    if (kind === 'user') return theme.colors.user;
    if (kind === 'approval') return theme.colors.warning;
    return theme.colors.ink;
  };

  return (
    <Box flexDirection="column" width={columns}>
      <Box borderStyle="round" borderColor={theme.colors.accent} paddingX={1} justifyContent="space-between">
        <Text color={theme.colors.accent} bold>α AlphaX · 执行工作区</Text>
        <Text color={theme.colors.muted}>像素鲸研究终端</Text>
      </Box>
      <Box flexDirection="row" width={columns}>
        <Box
          flexDirection="column"
          width={sidebarOpen ? Math.max(30, Math.floor(columns * 0.68)) : columns}
          borderStyle="single"
          borderColor={theme.colors.line}
          paddingX={1}
        >
          <Text color={theme.colors.accent} bold>Execution Log · {focus === 'log' ? '焦点：执行日志' : '焦点：输入区'}</Text>
          {logs.map((entry, index) => (
            <Text key={index} color={logColor(entry.kind)}>
              {entry.kind === 'user' ? '❯ ' : '  '}
              {entry.text}
            </Text>
          ))}
          <Box borderStyle="round" borderColor={theme.colors.line} paddingX={1} marginTop={1}>
            <Text color={theme.colors.muted}>❯ {input || '输入命令（/run · /permission · /fail · F1 帮助）'}</Text>
          </Box>
          <Text color={theme.colors.muted}>F1 帮助 · F6 焦点 · Ctrl+B 侧栏 · Esc 退出 · 状态：{status}</Text>
        </Box>
        {sidebarOpen ? (
          <Box flexDirection="column" width={Math.max(20, columns - Math.max(30, Math.floor(columns * 0.68)))} borderStyle="single" borderColor={theme.colors.line} paddingX={1}>
            <Text color={theme.colors.accent} bold>研究任务 · 指标</Text>
            <Text color={theme.colors.ink}>任务：因子验证演示</Text>
            <Text color={theme.colors.muted}>状态：{status}</Text>
            <Text color={theme.colors.muted}>焦点：{focus === 'log' ? '执行日志' : '输入区'}</Text>
            <Text color={theme.colors.muted}>F6 切换焦点 · Ctrl+B 开关侧栏</Text>
          </Box>
        ) : null}
      </Box>
      {approvalOpen ? (
        <Box borderStyle="round" borderColor={theme.colors.warning} paddingX={1} flexDirection="column">
          <Text color={theme.colors.warning} bold>写入审批</Text>
          <Text color={theme.colors.ink}>允许写入工作区？ y 允许 / n 拒绝</Text>
        </Box>
      ) : null}
      {helpOpen ? (
        <Box borderStyle="round" borderColor={theme.colors.accent} paddingX={1} flexDirection="column">
          {HELP_LINES.map((line) => (
            <Text key={line} color={theme.colors.ink}>{line}</Text>
          ))}
        </Box>
      ) : null}
    </Box>
  );
}
