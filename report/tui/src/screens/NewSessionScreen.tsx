import React from 'react';
import { Box, Text } from 'ink';
import { Overlay } from '../components/Chrome.js';
import { alignCell, displayWidth, truncateDisplay } from '../layout.js';
import type { Theme } from '../theme.js';
import { SYMBOLS } from '../symbols.js';

export const NEW_SESSION_FIELDS: Array<{ key: string; label: string; defaultValue: string }> = [
  { key: 'market', label: '市场 (us/cn)', defaultValue: 'us' },
  { key: 'universe', label: '股票池标识', defaultValue: '' },
  { key: 'panel', label: '面板 CSV 路径', defaultValue: '' },
  { key: 'calendar', label: '交易日历 CSV 路径', defaultValue: '' },
  { key: 'as_of', label: '信息截止日 YYYY-MM-DD', defaultValue: '' },
  { key: 'train_start', label: '训练开始日 YYYY-MM-DD', defaultValue: '' },
  { key: 'train_end', label: '训练结束日 YYYY-MM-DD', defaultValue: '' },
  { key: 'memory_db', label: '研究记忆 SQLite（可选）', defaultValue: '' },
  { key: 'model', label: '模型名称', defaultValue: 'deepseek-flash' },
  { key: 'base_url', label: '模型基础地址（可选）', defaultValue: '' },
];

export function NewSessionScreen({
  values,
  fieldIndex,
  error,
  columns,
  theme,
}: {
  values: Record<string, string>;
  fieldIndex: number;
  error: string;
  columns: number;
  theme: Theme;
}) {
  const overlayWidth = Math.min(Math.max(36, columns - 4), 86);
  const innerWidth = Math.max(18, overlayWidth - 6);
  const labelWidth = Math.min(24, Math.max(12, Math.floor(innerWidth * 0.5)));
  const valueWidth = Math.max(6, innerWidth - labelWidth - 4);
  return (
    <Overlay
      title="新建研究会话"
      width={columns}
      theme={theme}
      footer={columns < 52 ? 'Enter 保存 · Esc 取消' : 'Enter 保存 · Esc 取消 · Tab 切换字段'}
    >
      {NEW_SESSION_FIELDS.map((field, index) => {
        const focused = index === fieldIndex;
        const value = values[field.key] ?? '';
        const label = truncateDisplay(field.label, labelWidth);
        const shownValue = value === '' ? '（空）' : truncateDisplay(value, valueWidth);
        return (
          <Box key={field.key} flexDirection="row" width={innerWidth}>
            <Text color={focused ? theme.colors.accent : theme.colors.muted} bold={focused}>
              {focused ? `${SYMBOLS.selected} ` : '  '}
            </Text>
            <Text color={focused ? theme.colors.accent : theme.colors.muted}>
              {alignCell(label, labelWidth, 'left')}
            </Text>
            <Text color={theme.colors.muted}>  </Text>
            <Text color={value === '' ? theme.colors.muted : focused ? theme.colors.foreground : theme.colors.foreground} bold={focused}>
              {shownValue}
            </Text>
          </Box>
        );
      })}
      {error ? (
        <Box marginTop={1} width={innerWidth}>
          <Text color={theme.colors.error}>{truncateDisplay(error, innerWidth)}</Text>
        </Box>
      ) : null}
      <Text color={theme.colors.muted}>{' '.repeat(innerWidth)}</Text>
    </Overlay>
  );
}

export function newSessionFieldWidth(label: string): number {
  return displayWidth(label);
}
