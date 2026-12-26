import React from 'react';
import { Box, Text } from 'ink';
import { Overlay } from '../components/Chrome.js';
import type { Theme } from '../theme.js';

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
  return (
    <Overlay
      title="新建研究会话"
      width={columns}
      theme={theme}
      footer="Enter 保存 · Esc 取消 · Tab 切换字段"
    >
      {NEW_SESSION_FIELDS.map((field, index) => (
        <Box key={field.key} flexDirection="column">
          <Text color={index === fieldIndex ? theme.colors.accent : theme.colors.muted}>
            {index === fieldIndex ? '› ' : '  '}
            {field.label}
          </Text>
          <Text color={theme.colors.foreground}>  {values[field.key] || ' '}</Text>
        </Box>
      ))}
      {error ? <Text color={theme.colors.error}>{error}</Text> : null}
    </Overlay>
  );
}
