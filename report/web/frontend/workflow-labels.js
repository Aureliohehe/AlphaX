const reasons = {
  insufficient_ic: "IC 未达门槛", insufficient_rank_ic: "Rank IC 未达门槛",
  insufficient_icir: "ICIR 未达门槛", insufficient_rank_icir: "Rank ICIR 未达门槛",
  unstable_daily_direction: "日度方向命中率不足", low_coverage: "覆盖率不足",
  high_or_unknown_turnover: "排名换手偏高或不可用",
  follow_up_must_change_exactly_one_ast_field: "跟进提案须只改变一个表达式字段",
};
const checks = {
  higher_net_return: "净收益提高", no_worse_drawdown: "最大回撤未恶化", no_worse_worst_year: "最差年度收益未恶化",
};
export const gateReason = (reason) => reasons[reason] ?? reason;

export function gateLabel(key) {
  const period = /^(train|validation|backtest)_(\d+d)$/.exec(key);
  if (period) return `${{train: "训练期", validation: "准入期", backtest: "回测期"}[period[1]]} ${period[2].slice(0, -1)} 日`;
  const cost = /^cost_([12])_(.+)$/.exec(key);
  return cost ? `${cost[1] === "1" ? "标准成本" : "双倍成本"} · ${checks[cost[2]] ?? cost[2]}` : key;
}
