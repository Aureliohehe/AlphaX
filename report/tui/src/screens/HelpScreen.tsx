import React, { useMemo, useState } from 'react';
import { Box, Text, useInput } from 'ink';
import { Overlay } from '../components/Chrome.js';
import {
  LinesView,
  line,
  span,
  type StyledLine,
} from '../components/quant/lines.js';
import { alignCell, displayWidth, wrapDisplay } from '../layout.js';
import { SYMBOLS } from '../symbols.js';
import type { Theme } from '../theme.js';

interface HelpRow {
  key: string;
  description: string;
}

interface HelpSection {
  title: string;
  rows: HelpRow[];
}

const HELP_SECTIONS: HelpSection[] = [
  {
    title: 'GLOBAL',
    rows: [
      { key: '?', description: '打开帮助；Esc / ? / Enter 关闭' },
      { key: 'Ctrl+B', description: 'Inspector 开关（宽屏侧栏；窄屏独立视图）' },
      { key: 'Ctrl+R', description: '打开全局 Experiments Registry（实验注册表）' },
      { key: 'Ctrl+O', description: '展开/折叠工具与执行详情' },
      { key: 'Ctrl+C', description: '取消运行 / 清空草稿 / 空输入双按退出' },
      { key: 'Ctrl+D', description: '空输入连续两次退出' },
      { key: 'Tab', description: '切换焦点：Composer → Transcript → Inspector' },
      { key: '↑/↓', description: '补全/历史选择；Inspector 选择实验；Transcript 滚动' },
      { key: 'PgUp/PgDn', description: 'Transcript 滚动，不强制跟随最新输出' },
    ],
  },
  {
    title: 'SESSION',
    rows: [
      { key: 'Enter', description: '发送消息；补全打开时执行选中命令' },
      { key: 'Shift+Enter', description: '插入换行（Ctrl+J 同效）' },
      { key: 'Esc', description: '关闭浮层 / 取消运行 / 返回 Composer' },
      { key: 'Ctrl+E', description: '加载更早轮次' },
      { key: '@', description: '引用已完成的评估产物 result-*.json' },
    ],
  },
  {
    title: 'COMMANDS',
    rows: [
      { key: '/sessions', description: '返回会话首页' },
      { key: '/new', description: '新建研究会话' },
      { key: '/branch', description: '切换分支；c 从完成轮次创建命名分支' },
      { key: '/evals', description: '聚焦配对评估 Inspector' },
      { key: '/history', description: '旧版会话评估历史与差异对比（legacy）' },
      { key: '/artifacts', description: '聚焦真实评估产物' },
      { key: '/refresh', description: '重新读取并恢复 interrupted / 占用状态' },
      { key: '/cancel', description: '取消当前运行轮次' },
      { key: '/theme', description: '切换 quiet-quant / ansi / auto' },
      { key: '/help · /quit', description: '打开帮助 / 退出 TUI' },
    ],
  },
  {
    title: 'EXPERIMENTS & PLAN',
    rows: [
      { key: '↑/↓ · Space', description: 'Registry 移动选择；Space 勾选最多 2 个实验用于对比' },
      { key: 'Enter · d', description: '查看只读实验详情；对比两个已选实验' },
      { key: 'r', description: '复现选中实验并打开返回的子实验待确认计划或详情' },
      { key: 'Enter · e · Esc', description: 'Research Plan 批准 · 编辑 · 拒绝；详情/对比 Esc 返回 Registry' },
    ],
  },
  {
    title: 'HOME',
    rows: [
      { key: '↑/↓ · Enter', description: '选择研究建议或会话并打开' },
      { key: '输入 · Enter', description: '输入研究问题并启动会话 / 列表即时筛选' },
      { key: 'Ctrl+N', description: '打开快速开始（a 进入高级设置）' },
      { key: 'Tab', description: 'Welcome 与已保存会话列表之间切换' },
      { key: 'q', description: '筛选为空时退出' },
    ],
  },
];

function buildHelpLines(width: number): StyledLine[] {
  const safeWidth = Math.max(16, width);
  const keyWidth = Math.min(16, Math.max(9, Math.floor(safeWidth * 0.30)));
  const descriptionWidth = Math.max(8, safeWidth - keyWidth - 1);
  const lines: StyledLine[] = [];
  HELP_SECTIONS.forEach((section, sectionIndex) => {
    if (sectionIndex > 0) lines.push({ spans: [] });
    lines.push(line(span(section.title, 'muted', true)));
    for (const row of section.rows) {
      const descLines = wrapDisplay(row.description, descriptionWidth);
      descLines.forEach((part, index) => {
        lines.push(line(
          span(index === 0 ? `${SYMBOLS.selected} ` : '  ', index === 0 ? 'accent' : 'muted', index === 0),
          span(alignCell(index === 0 ? row.key : '', keyWidth, 'left'), 'foreground', index === 0),
          span(' ', 'muted'),
          span(part, 'muted'),
        ));
      });
    }
  });
  lines.push({ spans: [] });
  for (const part of wrapDisplay('所有指标来自当前研究会话的真实训练期配对评估；界面不会生成虚构的样本外回测或净值曲线。', safeWidth)) {
    lines.push(line(span(part, 'warning')));
  }
  return lines;
}

export function HelpScreen({
  columns,
  rows = null,
  theme,
}: {
  columns: number;
  rows?: number | null;
  theme: Theme;
}) {
  const overlayWidth = Math.min(Math.max(36, columns - 4), 86);
  const innerWidth = Math.max(18, overlayWidth - 6);
  const content = useMemo(() => buildHelpLines(innerWidth), [innerWidth]);
  const maxLines = rows !== null && rows > 0 ? Math.max(4, rows - 5) : null;
  const visibleCount = maxLines === null ? content.length : Math.min(content.length, maxLines);
  const maxScroll = Math.max(0, content.length - visibleCount);
  const [scrollTop, setScrollTop] = useState(0);
  const effectiveTop = Math.min(scrollTop, maxScroll);
  const visible = content.slice(effectiveTop, effectiveTop + visibleCount);

  useInput((_input, key) => {
    if (maxLines === null) return;
    const page = Math.max(3, Math.floor(maxLines / 2));
    if (key.downArrow) {
      setScrollTop((value) => Math.min(maxScroll, value + 1));
    } else if (key.upArrow) {
      setScrollTop((value) => Math.max(0, value - 1));
    } else if (key.pageDown) {
      setScrollTop((value) => Math.min(maxScroll, value + page));
    } else if (key.pageUp) {
      setScrollTop((value) => Math.max(0, value - page));
    }
  });

  const scrollable = maxLines !== null && content.length > visibleCount;
  const footer = scrollable
    ? `Esc 关闭 · ↑↓ PgUp/PgDn 滚动 ${effectiveTop + 1}-${Math.min(content.length, effectiveTop + visibleCount)}/${content.length}`
    : 'Esc / ? / Enter 关闭';

  return (
    <Overlay title="AlphaX 研究终端帮助 · Quiet Quant" width={columns} theme={theme} footer={footer}>
      <Box flexDirection="column" width={innerWidth}>
        <LinesView lines={visible} theme={theme} />
      </Box>
    </Overlay>
  );
}

export const HELP_TEXT = HELP_SECTIONS.flatMap((section) => [
  section.title,
  ...section.rows.map((row) => `${row.key}  ${row.description}`),
]).join('\n');
