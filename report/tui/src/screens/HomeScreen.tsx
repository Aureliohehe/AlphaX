import React from 'react';
import { Box, Text } from 'ink';
import { Header, StatusBar } from '../components/Chrome.js';
import { SYMBOLS } from '../symbols.js';
import type { Theme } from '../theme.js';
import type { SessionRow } from '../view.js';

export function HomeScreen({
  store,
  query,
  rows,
  selected,
  message,
  columns,
  heightRows = null,
  theme,
}: {
  store: string;
  query: string;
  rows: SessionRow[];
  selected: number;
  message: string;
  columns: number;
  heightRows?: number | null;
  theme: Theme;
}) {
  const safeSelected = rows.length === 0 ? 0 : Math.min(selected, rows.length - 1);
  return (
    <Box
      flexDirection="column"
      width={columns}
      height={heightRows !== null && heightRows > 0 ? heightRows : undefined}
      backgroundColor={theme.colors.background}
    >
      <Header
        lines={[
          `${SYMBOLS.brand} AlphaX  quantitative research`,
          `workspace ${store}`,
        ]}
        theme={theme}
      />
      <Box flexDirection="column" paddingX={1} flexGrow={1}>
        <Box flexDirection="row">
          <Text color={theme.colors.secondary}>筛选 </Text>
          <Text color={query ? theme.colors.strong : theme.colors.muted}>
            {query || '（输入即筛选）'}
          </Text>
        </Box>
        <Text color={theme.colors.muted}> </Text>
        <Box flexDirection="row">
          <Text color={theme.colors.heading} bold>SESSIONS</Text>
          <Text color={theme.colors.secondary}>  {rows.length}</Text>
        </Box>
        {rows.length === 0 ? (
          <Box flexDirection="column">
            <Text color={theme.colors.foreground}>没有匹配的会话</Text>
            <Text color={theme.colors.secondary}>修改筛选条件或按 Ctrl+N 新建会话。</Text>
          </Box>
        ) : (
          rows.map((row, index) => (
            <Box key={row.sessionId} flexDirection="column" marginBottom={1}>
              <Text color={index === safeSelected ? theme.colors.accent : theme.colors.foreground} bold={index === safeSelected}>
                {index === safeSelected ? `${SYMBOLS.selected} ` : '  '}
                {row.label}
              </Text>
              <Text color={theme.colors.muted}>    {row.detail}</Text>
            </Box>
          ))
        )}
        {message ? <Text color={theme.colors.accent}>{message}</Text> : null}
      </Box>
      <StatusBar
        left={rows.length === 0
          ? '暂无会话 · Enter 或 n 新建 · 输入筛选 · ? 帮助 · q 退出'
          : `${rows.length} 个会话 · Enter 打开 · n 新建 · 输入筛选 · ? 帮助 · q 退出`}
        right="Home"
        theme={theme}
      />
    </Box>
  );
}
