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
          `${SYMBOLS.brand} AlphaX  quant research`,
          `workspace ${store}`,
        ]}
        theme={theme}
      />
      <Box flexDirection="column" paddingX={1} flexGrow={1}>
        <Text color={theme.colors.muted}>
          筛选：{query || '（输入即筛选）'}
        </Text>
        <Text color={theme.colors.muted}> </Text>
        <Text color={theme.colors.muted} bold>
          SESSIONS {SYMBOLS.separator} {rows.length}
        </Text>
        {rows.length === 0 ? (
          <Box flexDirection="column">
            <Text color={theme.colors.foreground}>暂无研究会话</Text>
            <Text color={theme.colors.muted}>按 Enter 或 n 使用默认数据快速新建会话，创建后即可开始研究。</Text>
          </Box>
        ) : (
          rows.map((row, index) => (
            <Box key={row.sessionId} flexDirection="column">
              <Text color={index === safeSelected ? theme.colors.accent : theme.colors.foreground} bold={index === safeSelected}>
                {index === safeSelected ? `${SYMBOLS.selected} ` : '  '}
                {row.label}
              </Text>
              <Text color={theme.colors.muted}>    {row.detail}</Text>
            </Box>
          ))
        )}
        {message ? <Text color={theme.colors.warning}>{message}</Text> : null}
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
