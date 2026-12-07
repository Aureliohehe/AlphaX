export const topics = {
  momentum: {
    label: "价格动量", english: "Momentum", category: "收益率 · 趋势",
    question: "近期上涨的股票，还会继续领涨吗？",
    factors: [
      ["10 日价格强弱", "alpha158_roc10", "收盘价ₜ₋₁₀ / 收盘价ₜ", "比较当前与 10 个交易日前的价格。比值较低表示近期相对上涨。"],
      ["20 日价格强弱", "alpha158_roc20", "收盘价ₜ₋₂₀ / 收盘价ₜ", "使用更长的观察窗口，检验趋势是否持续。"],
    ],
  },
  volatility: {
    label: "波动率", english: "Volatility", category: "风险 · 稳定性",
    question: "近期低波动的股票，之后的相对收益如何？",
    factors: [
      ["10 日价格波动", "alpha158_std10", "Std(收盘价, 10) / 收盘价ₜ", "用当前价格归一化近期价格波动。"],
      ["20 日价格波动", "alpha158_std20", "Std(收盘价, 20) / 收盘价ₜ", "检验更长窗口的波动差异是否稳定。"],
    ],
  },
  volume: {
    label: "成交量", english: "Volume", category: "成交活跃度 · 量价",
    question: "相对放量是否预示后续的价格变化？",
    factors: [
      ["20 日相对成交量", "volume_ratio_20d", "成交量ₜ / Mean(成交量, 20)", "衡量当日成交量相对近期均值的变化。"],
      ["20 日量价相关性", "alpha158_corr20", "Corr(收盘价, log(1 + 成交量), 20)", "观察近期价格与成交活跃度是否同步。"],
    ],
  },
  average: {
    label: "均值回归", english: "Mean reversion", category: "均线 · 价格偏离",
    question: "价格偏离近均线之后，会向均值回归吗？",
    factors: [
      ["10 日均线比率", "alpha158_ma10", "Mean(收盘价, 10) / 收盘价ₜ", "比较现价与近期均线的相对位置。"],
      ["20 日区间位置", "alpha158_rsv20", "(收盘价ₜ − 20 日最低价) / (20 日最高价 − 20 日最低价)", "识别当前收盘价靠近近期区间高点还是低点。"],
    ],
  },
};

export function topicBrief(topic) {
  return [
    topic.question,
    "可以从以下项目字段出发：" + topic.factors.map(([label, field]) => label + "（" + field + "）").join("、") + "。",
    "仅在当前面板包含相应字段时直接引用。否则用可用字段提出可验证的近似思路，或说明数据不足。",
    "检验信号能否解释之后的相对收益，并说明什么结果会推翻假设。",
  ].join("\n");
}
