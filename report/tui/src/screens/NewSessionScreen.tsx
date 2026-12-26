import React from 'react';
import { Box, Text } from 'ink';
import { Overlay } from '../components/Chrome.js';
import { alignCell, truncateDisplay } from '../layout.js';
import type { Theme } from '../theme.js';
import { SYMBOLS } from '../symbols.js';
import type { SessionPreset } from '../session/presets.js';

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

export type NewSessionMode = 'quick' | 'advanced';

export function NewSessionScreen({
  values,
  fieldIndex,
  error,
  columns,
  theme,
  mode = 'quick',
  preset,
  creating = false,
}: {
  values: Record<string, string>;
  fieldIndex: number;
  error: string;
  columns: number;
  theme: Theme;
  mode?: NewSessionMode;
  preset?: SessionPreset;
  creating?: boolean;
}) {
  const overlayWidth = Math.min(Math.max(36, columns - 4), 86);
  const innerWidth = Math.max(18, overlayWidth - 6);
  const footer = creating
    ? '◉ 正在创建会话并校验数据指纹…'
    : mode === 'quick'
      ? 'Enter 直接创建 · a 高级设置 · Esc 取消'
      : columns < 52
        ? 'Enter 创建 · Esc 返回'
        : 'Enter 创建 · Tab 切换字段 · Esc 返回';
  const title = mode === 'quick' ? '新建研究会话 · 快速开始' : '新建研究会话 · 高级设置';

  const quickRow = (label: string, value: string) => (
    <Box key={label} flexDirection="row" width={innerWidth}>
      <Text color={theme.colors.muted}>{`  ${alignCell(label, 8, 'left')}  `}</Text>
      <Text color={theme.colors.foreground}>{truncateDisplay(value, Math.max(8, innerWidth - 12))}</Text>
    </Box>
  );

  if (mode === 'quick') {
    const available = preset?.available ?? false;
    return (
      <Overlay title={title} width={columns} theme={theme} footer={footer}>
        <Box flexDirection="column" width={innerWidth}>
          {available && preset ? (
            <>
              <Text color={theme.colors.accent} bold>QUICK START</Text>
              {quickRow('数据集', preset.display.dataset)}
              {quickRow('研究区间', preset.display.trainWindow)}
              {quickRow('信息截止', preset.display.asOf)}
              {quickRow('模型', `${preset.display.model}（默认）`)}
              <Text color={theme.colors.muted}> </Text>
              <Text color={theme.colors.foreground}>
                {truncateDisplay('无需填写参数，按 Enter 直接创建并开始研究。', innerWidth)}
              </Text>
              <Text color={theme.colors.muted}>
                {truncateDisplay('需要自定义市场、路径、日期或记忆库时按 a 进入高级设置。', innerWidth)}
              </Text>
            </>
          ) : (
            <>
              <Text color={theme.colors.warning} bold>未检测到内置数据</Text>
              <Text color={theme.colors.foreground}>
                {truncateDisplay(preset?.reason ?? '未检测到内置研究数据', innerWidth)}
              </Text>
              <Text color={theme.colors.muted}>
                {truncateDisplay('按 a 打开高级设置，填写本地面板 CSV 与交易日历路径。', innerWidth)}
              </Text>
            </>
          )}
          {creating ? (
            <Text color={theme.colors.accent}>
              {truncateDisplay(`${SYMBOLS.running} 正在创建会话并校验数据指纹…`, innerWidth)}
            </Text>
          ) : null}
          {error ? (
            <Box marginTop={1} width={innerWidth}>
              <Text color={theme.colors.error}>{truncateDisplay(error, innerWidth)}</Text>
            </Box>
          ) : null}
          <Text color={theme.colors.muted}>{' '.repeat(innerWidth)}</Text>
        </Box>
      </Overlay>
    );
  }

  const labelWidth = Math.min(24, Math.max(12, Math.floor(innerWidth * 0.5)));
  const valueWidth = Math.max(6, innerWidth - labelWidth - 4);
  return (
    <Overlay title={title} width={columns} theme={theme} footer={footer}>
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
            <Text color={value === '' ? theme.colors.muted : theme.colors.foreground} bold={focused}>
              {shownValue}
            </Text>
          </Box>
        );
      })}
      {creating ? (
        <Text color={theme.colors.accent}>
          {truncateDisplay(`${SYMBOLS.running} 正在创建会话并校验数据指纹…`, innerWidth)}
        </Text>
      ) : null}
      {error ? (
        <Box marginTop={1} width={innerWidth}>
          <Text color={theme.colors.error}>{truncateDisplay(error, innerWidth)}</Text>
        </Box>
      ) : null}
      <Text color={theme.colors.muted}>{' '.repeat(innerWidth)}</Text>
    </Overlay>
  );
}
