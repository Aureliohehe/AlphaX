import {useEffect, useState} from "react";
import Chart from "./chart";
import {delta, format, integer, Metrics, pct, request} from "./shared";

const tabs = [
  ["performance", "绩效总览"], ["risk", "风险分析"], ["positions", "持仓分析"],
  ["ledger", "交易账本"], ["costs", "成本分析"], ["snapshot", "策略快照"],
];
const baseKeys = ["nav", "benchmark"];
const stressKeys = ["nav", "stress", "benchmark"];
const riskKeys = ["nav"];
const months = Array.from({length: 12}, (_, index) => index + 1);
const mean = (rows) => rows.length ? rows.reduce((sum, value) => sum + value, 0) / rows.length : null;
const signedPct = (value) => Number.isFinite(value) ? delta(value) + "%" : "—";

function save(name, data, type) {
  const url = URL.createObjectURL(new Blob([data], {type}));
  const a = document.createElement("a");
  a.href = url;
  a.download = name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function downloadLedger(id, series) {
  const keys = ["date", "signal", "nav", "benchmark", "drawdown", "net", "gross_return", "transaction_cost",
    "traded_notional", "turnover", "gross_exposure", "selected_assets", "stress"];
  save(`alphax-backtest-${id}.csv`, "\uFEFF" + [keys.join(","), ...series.map((row) => keys.map((key) => row[key] ?? "").join(","))].join("\r\n"),
    "text/csv;charset=utf-8");
}

function DataTable({headers, rows, label, firstHeading = true}) {
  return <div className="table-wrap backtest-table" tabIndex={0} role="region" aria-label={label}>
    <table><thead><tr>{headers.map((name) => <th key={name} scope="col">{name}</th>)}</tr></thead>
      <tbody>{rows.map(([first, ...cells], index) => <tr key={index}>{firstHeading ? <th scope="row">{first}</th> : <td>{first}</td>}
        {cells.map((cell, column) => <td key={headers[column + 1]}>{cell}</td>)}</tr>)}</tbody>
    </table>
  </div>;
}

function MonthlyReturns({series}) {
  const total = {};
  for (const row of series) {
    const [year, month] = row.date.split("-");
    total[year] ??= {};
    const index = Number(month);
    total[year][index] = (total[year][index] ?? 1) * (1 + row.net);
  }
  const max = Math.max(.005, ...Object.values(total).flatMap((results) => Object.values(results).map((value) => Math.abs(value - 1))));
  return <article className="panel backtest-panel">
    <div className="panel-head"><div><h2>月度收益分布</h2><p>按执行日归月复利，首尾月份只覆盖报告区间内的交易日。</p></div></div>
    <DataTable label="月度策略净收益" headers={["年份", ...months.map((month) => month + " 月"), "区间合计"]}
      rows={Object.entries(total).map(([year, values]) => [year, ...months.map((month) => {
        const value = values[month];
        if (value == null) return "—";
        const ret = value - 1;
        return <span className="backtest-heat" data-direction={ret > 0 ? "up" : ret < 0 ? "down" : "flat"}
          data-level={Math.ceil(Math.abs(ret) / max * 3)}>{signedPct(ret)}</span>;
      }), signedPct(Object.values(values).reduce((product, value) => product * value, 1) - 1)])} />
  </article>;
}

function SyncedChart({series}) {
  const [index, setIndex] = useState(null);
  const [stress, setStress] = useState(false);
  const hasStress = series.every(({stress: value}) => Number.isFinite(value));
  const day = index ?? series.length - 1;
  const point = series[day];
  const drawdown = series.map(({date, drawdown}) => ({date, nav: drawdown}));
  if (!point) return <p className="empty">此报告没有逐日净值。</p>;
  return <article className="panel backtest-panel">
    <div className="panel-head">
      <div><h2>策略净值与回撤</h2><p>按执行交易日对齐 · 期初净值 1.000</p></div>
      {hasStress && <button type="button" className="button secondary" aria-pressed={stress} onClick={() => setStress(!stress)}>双倍成本复算</button>}
    </div>
    <div className="chart-legend"><span className="series-key">策略净值</span><span className="series-key benchmark-key">样本等权参考</span>
      {stress && <span className="series-key miner-ic-key">固定成交双倍费率</span>}</div>
    <p className="backtest-reading" role="status">{point.date} · 净值 {format(point.nav, 4)} · 参考 {format(point.benchmark, 4)} · 回撤 {pct(point.drawdown)}
      {stress ? ` · 双倍成本净值 ${format(point.stress, 4)}` : ""}</p>
    <div className="chart-body backtest-nav"><Chart points={series} keys={stress ? stressKeys : baseKeys}
      selected={day} onSelect={setIndex} label="策略净值与参考净值，共享回撤时间轴" /></div>
    <div className="chart-body backtest-drawdown"><Chart points={drawdown} keys={riskKeys} mode="drawdown"
      selected={day} onSelect={setIndex} label="策略回撤，共享净值时间轴" /></div>
    <label className="backtest-slider">执行日<input type="range" min={0} max={series.length - 1} value={day}
      aria-valuetext={point.date} onChange={(event) => setIndex(Number(event.target.value))} /></label>
  </article>;
}

function Risk({result}) {
  const {series, metrics} = result;
  const worst = series.reduce((min, point) => !min || point.drawdown < min.drawdown ? point : min, null);
  const calmar = metrics.max_drawdown < 0 ? metrics.annualized_return / Math.abs(metrics.max_drawdown) : null;
  return <article className="panel backtest-panel">
    <h2>风险与暴露</h2>
    <DataTable label="风险指标" headers={["指标", "数值"]} rows={[
      ["年化波动率", pct(metrics.annualized_volatility)], ["卡玛比率", format(calmar)],
      ["最大回撤执行日", worst?.date ?? "—"], ["最大回撤", pct(metrics.max_drawdown)],
      ["平均开盘总敞口", pct(mean(series.map((row) => row.gross_exposure).filter(Number.isFinite)))],
      ["持仓日正收益率", pct(result.profitable_invested_days)],
      ["持仓天数", integer(result.invested_days)], ["样本等权参考累计收益", signedPct(metrics.benchmark_cumulative_return)],
    ]} />
    <p className="form-hint">持仓日正收益率以有持仓的交易日为分母。行业及风格归因需要额外数据。</p>
  </article>;
}

function Positions({id, series}) {
  const [day, setDay] = useState(series.findLast((row) => row.selected_assets > 0)?.signal ?? series.at(-1)?.signal ?? "");
  const [data, setData] = useState(null);
  const point = series.find((row) => row.signal === day);
  useEffect(() => {
    if (!day) return;
    const controller = new AbortController();
    request("/api/backtest-positions?" + new URLSearchParams({id, signal: day}), {signal: controller.signal})
      .then((rows) => setData({day, rows})).catch((error) => {
        if (!controller.signal.aborted) setData({day, error: error.message});
      });
    return () => controller.abort();
  }, [id, day]);
  const current = data?.day === day ? data : null;
  return <article className="panel backtest-panel"><div className="panel-head">
    <div><h2>模拟持仓</h2><p>开盘建仓权重，收盘平仓。持仓账本按信号日登记。</p></div>
    <label>执行日 <select value={day} onChange={(event) => setDay(event.target.value)}>{series.map(({date, signal}) =>
      <option key={signal} value={signal}>{date}</option>)}</select></label>
  </div>
    {point && <p className="form-hint">信号日 {point.signal} · 总敞口 {pct(point.gross_exposure)} · {integer(point.selected_assets)} 只</p>}
    {current?.error ? <p className="error" role="alert">{current.error}</p> : current?.rows?.length ?
      <DataTable label="模拟持仓权重" headers={["证券代码", "方向", "开仓权重"]}
        rows={[...current.rows].sort((a, b) => Math.abs(b.weight) - Math.abs(a.weight))
          .map(({ticker, weight}) => [ticker, weight < 0 ? "空头" : "多头", pct(weight)])} /> :
      <p className="empty" role="status">{!day ? "暂无持仓数据。" : current ? "该交易日未持仓。" : "正在读取持仓账本…"}</p>}
  </article>;
}

function Ledger({series}) {
  const [page, setPage] = useState(0);
  const records = [...series].reverse();
  const limit = 24;
  return <article className="panel backtest-panel">
    <div className="panel-head"><div><h2>逐日交易账本</h2><p>显示模拟成交额、换手和扣费收益。账本粒度为交易日。</p></div>
      <div className="backtest-actions"><button type="button" className="button secondary" disabled={!page}
        onClick={() => setPage(page - 1)}>上一页</button><button type="button" className="button secondary"
        disabled={(page + 1) * limit >= records.length} onClick={() => setPage(page + 1)}>下一页</button></div></div>
    {records.length > 0 && <DataTable label="逐日交易账本" headers={["执行日", "信号日", "持仓数", "成交额 / NAV", "换手", "费用 / NAV", "净收益"]}
      rows={records.slice(page * limit, (page + 1) * limit).map((row) => [row.date, row.signal, integer(row.selected_assets),
        pct(row.traded_notional), pct(row.turnover), pct(row.transaction_cost), signedPct(row.net)])} />}
  </article>;
}

function Costs({result}) {
  let previous = 1, total = 0;
  const cash = result.frozen?.initial_cash;
  for (const row of result.series) {
    total += previous * (row.transaction_cost ?? 0);
    previous = row.nav;
  }
  const available = result.series.some((row) => Number.isFinite(row.transaction_cost));
  return <article className="panel backtest-panel">
    <h2>交易成本</h2>
    <DataTable label="成本敏感性" headers={["指标", "数值"]} rows={[
      ["每腿综合费率", pct(result.frozen?.cost_rate)], ["平均日换手", pct(result.metrics.mean_daily_turnover)],
      ["累计费用金额（账户单位）", available && Number.isFinite(cash) ? format(cash * total) : "—"],
      ["标准成本累计净收益", signedPct(result.metrics.cumulative_return)], ["同一成交路径双倍费率复算", signedPct(result.stress_return)],
    ]} />
    <p className="form-hint">双倍成本复算沿用冻结策略的持仓和成交额，只将每腿综合费率加倍。未重新筛选策略，也未分别估算佣金、滑点或借券费。</p>
  </article>;
}

function Snapshot({id, result}) {
  const {snapshot, frozen, study, source, data_audit: audit} = result;
  const selected = result.selected_config;
  const inputs = Object.entries(snapshot.inputs ?? {});
  return <article className="panel backtest-panel">
    <div className="panel-head"><div><h2>策略快照</h2><p>固定候选、数据版本与到截点冻结的交易配置。</p></div>
      <button type="button" className="button secondary" onClick={() => save(`alphax-snapshot-${id}.json`,
        JSON.stringify({snapshot, frozen, study, source, audit}, null, 2), "application/json")}>导出快照</button></div>
    <dl className="backtest-facts">
      <div><dt>冻结日期</dt><dd>{frozen.frozen_as_of ?? "—"}</dd></div>
      <div><dt>冻结参数</dt><dd>{selected ? `β ${selected.beta} · γ ${selected.gamma} · 多 ${selected.nlong} / 空 ${selected.nshort}` : "未筛出可行配置，持有现金"}</dd></div>
      <div><dt>数据审查</dt><dd>{audit?.mode === "formal_research" && audit.status === "passed" ? "通过正式数据门禁" : "探索性输入"}</dd></div>
      <div><dt>代码提交</dt><dd><code>{snapshot.code?.git_commit ?? "—"}</code></dd></div>
      <div><dt>实验指纹</dt><dd><code>{snapshot.experiment_fingerprint ?? "—"}</code></dd></div>
      <div><dt>候选因子</dt><dd>{source.factor_ids?.join("、") || (source.count ? `${source.count} 个候选` : "—")}</dd></div>
    </dl>
    {inputs.length > 0 && <DataTable label="冻结输入指纹" headers={["输入", "路径", "SHA-256"]}
      rows={inputs.map(([name, info]) => [name, <code>{info.path}</code>, <code>{info.sha256}</code>])} />}
    {frozen.validation_results?.length > 0 && <details className="disclosure"><summary>查看策略选择期试验</summary>
      <DataTable label="策略选择期" headers={["配置", "年化", "夏普", "回撤"]} rows={frozen.validation_results.map((entry) =>
        [entry.name, pct(entry.annualized_return), format(entry.sharpe), pct(entry.max_drawdown)])} /></details>}
  </article>;
}

export default function BacktestReport({id, result, edit}) {
  const [tab, setTab] = useState("performance");
  const {metrics, series} = result;
  const viewed = result.study?.provenance?.status;
  return <div className="backtest-report" id="backtest-report">
    <article className="panel backtest-panel backtest-report-head">
      <div className="panel-head"><div><h2>{result.study?.name ?? "回测绩效报告"}</h2>
        <p>执行日 {series[0]?.date ?? "—"} 至 {series.at(-1)?.date ?? "—"} · {integer(series.length)} 个交易日</p></div>
        <div className="backtest-actions">
          {series.length > 0 && <button type="button" className="button secondary" onClick={() => downloadLedger(id, series)}>导出 CSV</button>}
          <button type="button" className="button secondary" onClick={() => edit(result.study)}>基于配置新建</button>
          <a className="text-link" href="#results">实验对照</a>
        </div></div>
      <p className="note warning">{viewed === "overlap" ? "因子来源已使用留出窗口内或更晚的数据，本报告按回顾性研究解读。" :
        "流水线按冻结窗口评估。候选来源是否从未见过留出数据，仍待独立核验。"}</p>
      {!result.selected_config && <p className="form-hint">策略选择期没有配置通过准入，留出期持有现金。</p>}
      <details className="disclosure"><summary>本次运行配置</summary>
        <dl className="backtest-facts">
          <div><dt>候选来源</dt><dd>{result.source?.name ?? "—"}</dd></div>
          <div><dt>策略选择期</dt><dd>{result.snapshot.selection ? `${result.snapshot.selection.start} 至 ${result.snapshot.selection.end}` : "—"}</dd></div>
          <div><dt>冻结后留出期</dt><dd>{result.snapshot.holdout ? `${result.snapshot.holdout.start} 至 ${result.snapshot.holdout.end}` : "—"}</dd></div>
          <div><dt>初始资金</dt><dd>{format(result.frozen?.initial_cash)}（账户单位）</dd></div>
          <div><dt>单边综合费率</dt><dd>{pct(result.frozen?.cost_rate)}</dd></div>
        </dl>
      </details>
    </article>
    <Metrics aria-label="核心绩效" items={[
      ["累计净收益", signedPct(metrics.cumulative_return), "扣除综合交易费", "good"],
      ["年化净收益", signedPct(metrics.annualized_return), "252 个交易日年化", "good"],
      ["夏普比率", format(metrics.sharpe), `年化无风险利率 ${pct(result.frozen?.annual_risk_free_rate)}`],
      ["最大回撤", pct(metrics.max_drawdown), "计入期初净值"],
    ]} />
    <dl className="panel backtest-panel backtest-secondary-metrics">
      <div><dt>年化波动率</dt><dd>{pct(metrics.annualized_volatility)}</dd></div>
      <div><dt>卡玛比率</dt><dd>{format(metrics.max_drawdown < 0 ? metrics.annualized_return / Math.abs(metrics.max_drawdown) : null)}</dd></div>
      <div><dt>双倍费率复算</dt><dd>{signedPct(result.stress_return)}</dd></div>
      <div><dt>较等权参考</dt><dd>{Number.isFinite(metrics.excess_cumulative_return) ? delta(metrics.excess_cumulative_return) + " pp" : "—"}</dd></div>
      <div><dt>持仓日正收益率</dt><dd>{pct(result.profitable_invested_days)}</dd></div>
    </dl>
    <div className="backtest-tabs segmented" role="group" aria-label="回测报告视图">{tabs.map(([key, title]) =>
      <button key={key} type="button" aria-pressed={tab === key} onClick={() => setTab(key)}>{title}</button>)}</div>
    {tab === "performance" && <><SyncedChart series={series} /><MonthlyReturns series={series} /></>}
    {tab === "risk" && <Risk result={result} />}
    {tab === "positions" && <Positions id={id} series={series} />}
    {tab === "ledger" && <Ledger series={series} />}
    {tab === "costs" && <Costs result={result} />}
    {tab === "snapshot" && <Snapshot id={id} result={result} />}
  </div>;
}
