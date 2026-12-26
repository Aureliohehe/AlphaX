import React from 'react';
import { Box, Text } from 'ink';
import { Header, StatusBar } from '../components/Chrome.js';
import { displayWidth, layoutInfo, truncateDisplay } from '../layout.js';
import type { Theme } from '../theme.js';
import { evaluationCards, liveText, projectTurns, statusLine } from '../view.js';
import type { TuiController } from '../controller.js';

function detailText(value: string, limit = 1200): string {
  const clipped = value.length <= limit ? value : `${value.slice(0, limit)}…（已折叠）`;
  return clipped.replaceAll('\n', '\n      ');
}

export function SessionScreen({
  controller,
  theme,
  columns,
  draft,
  message,
  visibleTurns,
  expandedTools,
  sidebarOpen,
  selectedEval,
  evalFocused = false,
  overlayOpen,
}: {
  controller: TuiController;
  theme: Theme;
  columns: number;
  draft: string;
  message: string | null;
  visibleTurns: number;
  expandedTools: boolean;
  sidebarOpen: boolean;
  selectedEval: number;
  evalFocused?: boolean;
  overlayOpen: boolean;
}) {
  const info = layoutInfo(columns, { panelOpen: sidebarOpen });
  if (info.tooSmall) {
    return (
      <Box width={columns} padding={1}>
        <Text color={theme.colors.warning}>终端窗口过小，请放大窗口（至少 32 列）</Text>
      </Box>
    );
  }
  const show = controller.show;
  const scope = show?.scope ?? {};
  const model = show?.model ?? {};
  const branch = show?.branch?.name ?? 'main';
  const contentWidth = Math.max(8, columns - 4);
  const headerLines = info.showSecondary
    ? [
        `α AlphaX · ${scope.universe ?? ''} · as_of ${scope.as_of ?? ''}`,
        `分支 ${branch} · 模型 ${model.name ?? ''} · 会话 ${String(show?.id ?? '').slice(0, 12)}`,
      ]
    : [`${scope.universe ?? ''} · ${scope.as_of ?? ''}`, `分支 ${branch}`];
  const truncatedHeader = headerLines.map((line) => truncateDisplay(line, contentWidth));

  const turns = projectTurns(show);
  const hidden = Math.max(0, turns.length - visibleTurns);
  const visible = turns.slice(hidden);
  const live = controller.live;
  const liveStatus = live && controller.cancelling ? '正在取消…' : live?.status;
  const evaluations = evaluationCards(show);
  const evalWidth = info.split?.panel ?? 0;
  const chatWidth = info.split?.chat ?? Math.max(8, columns - 2);

  return (
    <Box flexDirection="column" width={columns}>
      <Header lines={truncatedHeader} theme={theme} />
      <Box flexDirection="row" width={columns}>
        <Box flexDirection="column" width={chatWidth}>
          <Box
            flexDirection="column"
            borderStyle="single"
            borderColor={theme.colors.border}
            paddingX={1}
            width={chatWidth}
          >
            {turns.length === 0 && !live ? (
              <Text color={theme.colors.muted}>还没有研究轮次。输入问题后按 Enter 发送。</Text>
            ) : null}
            {hidden > 0 ? (
              <Text color={theme.colors.warning}>… 已折叠 {hidden} 个更早轮次，按 Ctrl+E 加载更早轮次 …</Text>
            ) : null}
            {visible.map((turn) => (
              <Box key={String(turn.turnId)} flexDirection="column">
                <Text color={theme.colors.accent} bold>
                  # 轮次 {turn.turnId} · {turn.status}
                </Text>
                {turn.reason ? <Text color={theme.colors.warning}>  原因：{turn.reason}</Text> : null}
                <Text color={theme.colors.user}>用户：{turn.prompt}</Text>
                {turn.answer !== null ? (
                  <Text color={theme.colors.foreground}>助手：{turn.answer}</Text>
                ) : turn.status !== 'completed' ? (
                  <Text color={theme.colors.muted}>助手：（无完整回复）</Text>
                ) : null}
                {turn.tools.map((tool) => (
                  <Box key={tool.id} flexDirection="column">
                    <Text color={theme.colors.muted}>  [工具] {tool.name} · {tool.status}</Text>
                    {expandedTools && tool.arguments ? (
                      <Text color={theme.colors.muted}>    参数：{detailText(tool.arguments)}</Text>
                    ) : null}
                    {expandedTools && tool.output ? (
                      <Text color={theme.colors.muted}>    输出：{detailText(tool.output)}</Text>
                    ) : null}
                  </Box>
                ))}
                {turn.compactions.map((compaction, index) => (
                  <Text key={index} color={theme.colors.muted}>
                    {'  [上下文压缩] 覆盖 '}{String(compaction.covered_turns)}{' 轮 · '}{String(compaction.mode)}
                  </Text>
                ))}
              </Box>
            ))}
            {live ? (
              <Box flexDirection="column">
                <Text color={theme.colors.accent} bold>
                  # 当前轮次 · {liveStatus}
                </Text>
                {live.reason ? <Text color={theme.colors.warning}>原因：{live.reason}</Text> : null}
                <Text color={theme.colors.user}>用户：{live.prompt}</Text>
                {liveText(live) ? <Text color={theme.colors.foreground}>助手：{liveText(live)}</Text> : null}
                {live.tools.map((tool) => (
                  <Box key={tool.id} flexDirection="column">
                    <Text color={theme.colors.muted}>  [工具] {tool.name} · {tool.status}</Text>
                    {expandedTools && tool.arguments ? (
                      <Text color={theme.colors.muted}>    参数：{detailText(tool.arguments)}</Text>
                    ) : null}
                    {expandedTools && tool.output ? (
                      <Text color={theme.colors.muted}>    输出：{detailText(tool.output)}</Text>
                    ) : null}
                  </Box>
                ))}
                {live.compactions.map((compaction, index) => (
                  <Text key={index} color={theme.colors.muted}>
                    {'  [上下文压缩] 覆盖 '}{String(compaction.covered_turns)}{' 轮 · '}{String(compaction.mode)}
                  </Text>
                ))}
              </Box>
            ) : null}
          </Box>
          {message || controller.lastError ? (
            <Text color={theme.colors.warning}>{message || controller.lastError}</Text>
          ) : null}
          <Box borderStyle="round" borderColor={theme.colors.border} paddingX={1} width={chatWidth}>
            {draft.length > 0 ? (
              <Text color={theme.colors.foreground}>❯ {draft}</Text>
            ) : (
              <Text color={theme.colors.muted}>❯ 输入研究问题；Enter 发送，Shift+Enter / Ctrl+J 换行</Text>
            )}
          </Box>
          <Text color={theme.colors.muted}>
            ? 帮助 · Enter 发送 · Tab 分支 · Ctrl+B 评估 · Ctrl+C 取消/清空
          </Text>
        </Box>
        {info.split ? (
          <Box flexDirection="row">
            <Box width={1} />
            <Box
              flexDirection="column"
              width={evalWidth}
              borderStyle="single"
              borderColor={theme.colors.border}
              paddingX={1}
            >
              <Text color={theme.colors.accent} bold>{evalFocused ? '› ' : ''}配对评估 ({evaluations.length}){evalFocused ? ' · 焦点' : ''}</Text>
              {evaluations.length === 0 ? (
                <Text color={theme.colors.muted}>暂无配对评估</Text>
              ) : (
                evaluations.map((card, index) => (
                  <Box key={card.evaluationId} flexDirection="column">
                    <Text color={index === selectedEval ? theme.colors.accent : theme.colors.foreground}>
                      {index === selectedEval ? '› ' : '  '}
                      {card.evaluationId.slice(0, 12)} · {card.status} · 尝试 {card.attempts}
                    </Text>
                    {card.unavailable ? (
                      <Text color={theme.colors.warning}>   结果不可用：{card.reason ?? '评估产物缺失'}</Text>
                    ) : card.reason ? (
                      <Text color={theme.colors.warning}>   原因：{card.reason}</Text>
                    ) : null}
                    <Text color={theme.colors.muted}>   对照：{card.control}</Text>
                    <Text color={theme.colors.muted}>   变体：{card.variant}</Text>
                    {(['1d', '5d'] as const).map((horizon) => {
                      const item = card.horizons[horizon];
                      if (item.pairedRows === null) {
                        return (
                          <Text key={horizon} color={theme.colors.muted}>
                            {'   '}{horizon}：无结果{item.reason ? `（${item.reason}）` : ''}
                          </Text>
                        );
                      }
                      const control = Number(item.control?.rank_ic ?? NaN);
                      const variant = Number(item.variant?.rank_ic ?? NaN);
                      const delta = Number(item.delta?.rank_ic ?? NaN);
                      const format = (value: number) => (Number.isFinite(value) ? value.toFixed(4) : '不可用');
                      return (
                        <Text key={horizon} color={theme.colors.muted}>
                          {'   '}{horizon}：对照 IC {format(control)} · 变体 IC {format(variant)} · 差 {format(delta)} · 配对 {item.pairedRows}
                          {item.reason ? ` · ${item.reason}` : ''}
                        </Text>
                      );
                    })}
                  </Box>
                ))
              )}
            </Box>
          </Box>
        ) : null}
      </Box>
      <StatusBar
        left={statusLine(show, {
          running: controller.running,
          cancelling: controller.cancelling,
          live,
          sidebarOpen: info.split !== null,
          columns,
        })}
        right={overlayOpen ? 'Overlay' : 'Session'}
        theme={theme}
      />
    </Box>
  );
}
