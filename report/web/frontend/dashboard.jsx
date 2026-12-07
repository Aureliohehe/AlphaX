import {delta, format, integer, Missing, pct, Source, Table} from "./shared";

export function holdoutTrials(holdout) {
  return [1, 2].map((multiplier) => holdout?.trials.find((trial) => trial.cost_multiplier === multiplier));
}

export function HoldoutTable({holdout}) {
  const [standard, stress] = holdoutTrials(holdout);
  if (!standard || !stress) return <Missing />;
  return <>
    <Table headers={["指标", "标准成本", "双倍佣金与滑点"]} rows={[
      ["累计净收益", pct(standard.cumulative_return), pct(stress.cumulative_return)],
      ["年化净收益", pct(standard.annualized_return), pct(stress.annualized_return)],
      ["夏普比率", format(standard.sharpe), format(stress.sharpe)],
      ["最大回撤", pct(standard.max_drawdown), pct(stress.max_drawdown)],
      ["2024 年净收益", pct(standard.calendar_year_returns?.["2024"]), pct(stress.calendar_year_returns?.["2024"])],
      ["2025 年净收益", pct(standard.calendar_year_returns?.["2025"]), pct(stress.calendar_year_returns?.["2025"])],
    ]} />
    <p className="note warning">两档成本下，从高点到随后低点的最大跌幅都超过了 8% 的筛选上限。</p>
    <Source directory={holdout.source} />
  </>;
}

export function BestPair({pair}) {
  if (!pair) return <Missing />;
  const {variant, followup} = pair;
  const {core, augmented} = variant.results;
  return <>
    <ValidationStatus followup={followup} />
    <p className="best-factor">低波动平滑因子 · 120 日</p>
    <div className="best-impact">{delta(variant.return_delta["1"])} <small>百分点</small></div>
    <p className="comparison-period">{pair.window[0].slice(0, 4)}–{pair.window[1].slice(0, 4)} 年标准成本净收益变化</p>
    <table className="best-lines">
      <thead><tr><th scope="col">成本</th><th scope="col">加入前</th><th scope="col">加入后</th></tr></thead>
      <tbody>{[["1", "标准"], ["2", "双倍"]].map(([cost, label]) => <tr key={cost}>
        <th scope="row">{label}</th><td>{pct(core.costs[cost].cumulative_return)}</td>
        <td>{pct(augmented.costs[cost].cumulative_return)}</td>
      </tr>)}</tbody>
    </table>
  </>;
}

function ValidationStatus({followup}) {
  const rejected = followup?.status === "rejected_on_frozen_evaluation";
  const returns = [followup?.net_return_delta?.["1"], followup?.net_return_delta?.["2"]];
  return <div className={"validation-status" + (rejected ? " warning" : "")}>
    <strong>{rejected ? "样本外未通过" : followup ? "已有样本外复核记录" : "样本外结果待核验"}</strong>
    <p>{rejected ? "2026 年复核中，两档成本均未通过筛选。" : "历史结果来自已观察过的数据。"}</p>
    {rejected && returns.every(Number.isFinite) && <dl className="validation-deltas" aria-label="复核期净收益差">
      <div><dt>标准成本</dt><dd>{delta(returns[0])} pp</dd></div>
      <div><dt>双倍成本</dt><dd>{delta(returns[1])} pp</dd></div>
    </dl>}
  </div>;
}

export function Comparison({pair}) {
  if (!pair) return <Missing />;
  const {variant, followup} = pair;
  const {core, augmented} = variant.results;
  const fields = [
    ["累计净收益", (r) => r.cumulative_return],
    ["最大回撤", (r) => r.max_drawdown],
    ["2024 年净收益", (r) => r.calendar_year_returns?.["2024"]],
    ["2025 年净收益", (r) => r.calendar_year_returns?.["2025"]],
  ];
  const rows = fields.map(([label, get]) => [
    label, pct(get(core.costs["1"])), pct(get(augmented.costs["1"])),
    pct(get(core.costs["2"])), pct(get(augmented.costs["2"])),
  ]);
  rows.push(["累计净收益增量", "—", delta(variant.return_delta["1"]) + " 个百分点",
    "—", delta(variant.return_delta["2"]) + " 个百分点"]);
  return <>
    <ValidationStatus followup={followup} />
    <Table headers={["指标", "标准成本 · 原方案", "标准成本 · 加入后", "双倍成本 · 原方案", "双倍成本 · 加入后"]} rows={rows} />
    <details className="disclosure">
      <summary>查看指标公式和实验日期</summary>
      <p><code>{variant.expression}</code></p>
      <p className="technical">同一批评分样本 {integer(variant.signal_rows)} 条 · 训练期 {pair.training.join(" 至 ")} · 对照日期 {pair.window.join(" 至 ")}</p>
      <Source directory={pair.source} />
    </details>
  </>;
}

export function SearchRounds({search, mechanism}) {
  return <>
    {search ? <>
      <p><span className="tag">美股历史实验</span> {integer(search.candidates)} 项去重候选 · {integer(search.strict_accepted.length)} 项严格准入</p>
      <Table headers={["迭代", "提案数", "新增候选", "代表候选最差折 Rank ICIR"]}
        rows={search.rounds.map((r) => [r.round, r.requested, r.unique, format(r.best_worst_fold_rank_icir, 4)])} />
    </> : <Missing />}
    {mechanism && <p className="note">沪深 300 机制优先实验进入研究池的候选数：日频 {integer(mechanism["1"])} · 周频 {integer(mechanism["5"])} · 20 日频率 {integer(mechanism["20"])}</p>}
  </>;
}
