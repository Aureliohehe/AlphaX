import React from 'react';
import { Text } from 'ink';
import { Overlay } from '../components/Chrome.js';
import type { Theme } from '../theme.js';

export const HELP_TEXT = `AlphaX 研究终端帮助 · Quiet Quant

全局
  ?              打开帮助（输入框为空时）
  Esc            关闭浮层 / 取消运行 / 返回 Composer
  /              命令面板（Tab 补全，↑↓ 选择）
  @              引用已完成的评估产物
  Ctrl+B         Inspector 开关（宽屏侧栏；窄屏独立视图）
  Ctrl+R         研究实验历史与差异对比
  Ctrl+O         展开/折叠工具与执行详情
  Ctrl+T         保留给未来模式切换（原型支持 Research / Review）
  Ctrl+C         取消运行 / 清空草稿 / 空输入双按退出
  Ctrl+D         空输入双按退出
  Tab            切换焦点：Composer → Transcript → Inspector
  ↑/↓ PgUp/PgDn  Transcript 聚焦时滚动；Inspector 聚焦时选择实验

会话页
  Enter          发送消息
  Shift+Enter / Ctrl+J  插入换行
  运行中 Esc / Ctrl+C    取消当前轮次
  Ctrl+E         加载更早轮次
  Inspector      聚焦后 ↑↓ 选择配对评估，Enter 启动/重试或查看详情
  /sessions      返回会话首页
  /new           新建会话
  /branch        打开分支选择器（↑↓ 选择，c 从完成轮次创建）
  /evals         聚焦配对评估（Inspector）
  /history       打开实验历史与差异
  /artifacts     聚焦评估产物
  /refresh       重新读取会话并恢复 interrupted / 占用状态
  /cancel        取消当前运行
  /theme         选择主题（quiet-quant、ansi、auto）
  /help          打开帮助
  /quit          退出 TUI
  未知 / 命令仍按普通消息发送

首页
  ↑/↓            选择会话
  Enter          打开选中会话
  n              新建会话（筛选为空时）
  输入文字        即时筛选会话
  q              退出（筛选为空时）

所有指标来自当前研究会话的真实训练期配对评估；界面不会生成虚构的样本外回测或净值曲线。`;

export function HelpScreen({ columns, theme }: { columns: number; theme: Theme }) {
  return (
    <Overlay title="帮助" width={columns} theme={theme} footer="Esc / ? / Enter 关闭帮助">
      <Text color={theme.colors.foreground}>{HELP_TEXT}</Text>
    </Overlay>
  );
}
