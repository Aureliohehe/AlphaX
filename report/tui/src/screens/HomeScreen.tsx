import React from 'react';
import { Box, Text } from 'ink';
import { Header, StatusBar } from '../components/Chrome.js';
import type { Theme } from '../theme.js';
import type { SessionRow } from '../view.js';

export function HomeScreen({
  store,
  query,
  rows,
  selected,
  message,
  columns,
  theme,
}: {
  store: string;
  query: string;
  rows: SessionRow[];
  selected: number;
  message: string;
  columns: number;
  theme: Theme;
}) {
  return (
    <Box flexDirection="column" width={columns}>
      <Header lines={['α AlphaX 研究会话', `存储：${store}`]} theme={theme} />
      <Box borderStyle="single" borderColor={theme.colors.border} paddingX={1} flexDirection="column">
        <Text color={theme.colors.muted}>筛选：{query || '（输入即筛选）'}</Text>
        {rows.length === 0 ? (
          <Text color={theme.colors.foreground}>暂无研究会话</Text>
        ) : (
          rows.map((row, index) => (
            <Box key={row.sessionId} flexDirection="column">
              <Text color={index === selected ? theme.colors.accent : theme.colors.foreground}>
                {index === selected ? '› ' : '  '}
                {row.label}
              </Text>
              <Text color={theme.colors.muted}>    {row.detail}</Text>
            </Box>
          ))
        )}
      </Box>
      {message ? <Text color={theme.colors.warning}>{message}</Text> : null}
      <StatusBar
        left={`${rows.length} 个会话 · Enter 打开 · n 新建 · 输入筛选 · ? 帮助 · q 退出`}
        right="Home"
        theme={theme}
      />
    </Box>
  );
}
