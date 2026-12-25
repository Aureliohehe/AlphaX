import React from 'react';
import { Text } from 'ink';
import { Overlay } from '../components/Chrome.js';
import type { Theme } from '../theme.js';

export const HELP_TEXT = `AlphaX 研究会话 TUI 帮助

全局
  ?              打开帮助
  Esc            关闭当前浮层 / 取消运行中的轮次
  /sessions      返回会话首页
  /new           新建会话
  /branch        打开分支选择器
  /evals         打开配对评估侧栏/浮层
  /theme         选择主题（alpha-night、alpha-day、ansi、auto）
  /help          打开帮助
  /quit          退出 TUI
  未知 / 命令按普通消息发送

首页
  ↑/↓            选择会话
  Enter          打开选中会话
  n              新建会话（筛选为空时）
  输入文字        即时筛选会话
  q              退出（筛选为空时）

会话页
  Enter          发送消息
  Shift+Enter / Ctrl+J  插入换行
  运行中 Esc / Ctrl+C    请求取消当前轮次
  空闲 Ctrl+C    清空草稿；空输入连续两次退出
  空闲 Ctrl+D    空输入连续两次退出
  Tab            打开分支选择器
  Ctrl+B         宽屏切换评估侧栏；窄屏打开/关闭评估浮层
  Ctrl+E         长会话加载更早轮次
  Ctrl+O         展开/收起工具参数与输出详情
  Ctrl+R         重新读取会话并恢复中断/被占用状态
  浮层           ↑/↓ 选择，Enter 确认，Esc 返回上一层`;

export function HelpScreen({ columns, theme }: { columns: number; theme: Theme }) {
  return (
    <Overlay title="帮助" width={columns} theme={theme} footer="Esc / ? / Enter 关闭帮助">
      <Text color={theme.colors.ink}>{HELP_TEXT}</Text>
    </Overlay>
  );
}
