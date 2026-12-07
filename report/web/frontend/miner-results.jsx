import {useEffect, useRef, useState} from "react";
import Chart from "./chart";
import {format, integer, PageState, Pagination, pct, request, SortButton} from "./shared";

const labels = {strict: "严格准入", research: "研究候选", unadmitted: "未通过", unknown: "暂无评估"};
const reasons = {
  insufficient_ic: "IC 未达门槛", insufficient_rank_ic: "Rank IC 未达门槛",
  insufficient_icir: "ICIR 未达门槛", insufficient_rank_icir: "Rank ICIR 未达门槛",
  unstable_daily_direction: "日度方向命中率不足", low_coverage: "覆盖率不足",
  high_or_unknown_turnover: "排名换手偏高或不可用",
};
const columns = [
  ["id", "候选因子"], ["mean_daily_rank_ic", "Rank IC"], ["icir", "ICIR"],
  ["rank_icir", "Rank ICIR"], ["coverage", "覆盖率"], ["grade", "筛选结果"],
];
const grades = ["strict", "research", "unadmitted", "unknown"];
const title = {standard: "Rank IC", stress: "IC"};
const keys = ["standard", "stress"];
const groupKeys = ["standard", "stress", "benchmark"];

function FactorCorrelation({id, factor, peers}) {
  const [peer, setPeer] = useState("");
  const [reading, setReading] = useState(null);
  useEffect(() => {
    if (!peer) return;
    const controller = new AbortController();
    const query = new URLSearchParams({id, candidate: factor, peer});
    request("/api/miner-correlation?" + query, {signal: controller.signal})
      .then((data) => setReading({peer, data})).catch((error) => {
        if (!controller.signal.aborted) setReading({peer, error: error.message});
      });
    return () => controller.abort();
  }, [id, factor, peer]);
  if (!peers.length) return null;
  const result = reading?.peer === peer ? reading : null;
  return <div className="miner-correlation">
    <label>与同批因子比较<select value={peer} onChange={(event) => setPeer(event.target.value)}>
      <option value="">选择另一个因子</option>{peers.map((name) => <option key={name} value={name}>{name}</option>)}
    </select></label>
    <p className="form-hint">准入窗口最后最多 60 个交易日，按日计算共同有值股票的 Spearman 相关性，再对有效日期取平均。</p>
    {peer && <p className="form-hint" role="status" data-invalid={Boolean(result?.error)}>{result?.error || (!result ? "正在读取相关性…" :
      result.data ? `${result.data.start} 至 ${result.data.end} · ${result.data.sessions} 个有效交易日 · 平均相关性 ${format(result.data.correlation, 4)}` :
        "此记录没有可用的相关性产物。")}</p>}
  </div>;
}

function FactorDetails({factor, id, horizon, peers}) {
  const [daily, setDaily] = useState(null);
  const [error, setError] = useState("");
  const [mode, setMode] = useState("ic");
  const [pointer, setPointer] = useState(null);
  useEffect(() => {
    const controller = new AbortController();
    request(`/api/miner-daily?id=${encodeURIComponent(id)}&candidate=${encodeURIComponent(factor.id)}`,
      {signal: controller.signal}).then(setDaily).catch((failure) => {
      if (!controller.signal.aborted) setError(failure.message);
    });
    return () => controller.abort();
  }, [factor.id, id]);
  const points = (daily?.[horizon] ?? []).filter(({ic, rank_ic, spread, top, bottom}) => mode === "ic" ?
    Number.isFinite(ic) && Number.isFinite(rank_ic) : [spread, top, bottom].every(Number.isFinite))
    .map(({date, ic, rank_ic, spread, top, bottom}) => mode === "ic" ? {date, standard: rank_ic, stress: ic} :
      {date, standard: top, stress: bottom, benchmark: spread});
  const point = points[pointer ?? points.length - 1];
  const metric = factor.metrics[horizon] ?? {};
  return <div className="miner-factor-detail">
    <div className="panel-head"><div><h3>{factor.id}</h3>{factor.hypothesis && <p>{factor.hypothesis}</p>}</div>
      <span className="run-state" data-state={factor.grade === "strict" ? "passed" : undefined}>{labels[factor.grade]}</span></div>
    <code className="miner-expression">{factor.expression}</code>
    <dl className="miner-stat-grid">
      <div><dt>训练方向</dt><dd>{factor.direction === 1 ? "正向" : factor.direction === -1 ? "反向" : "—"}</dd></div>
      <div><dt>准入覆盖率</dt><dd>{pct(metric.coverage)}</dd></div>
      <div><dt>排名换手</dt><dd>{pct(metric.turnover)}</dd></div>
      <div><dt>高低十分组平均标签差</dt><dd>{pct(metric.mean_top_bottom_decile_spread)}</dd></div>
    </dl>
    {["train", "validation"].map((split) => {
      const failures = factor.failures?.[`${split}_${horizon}d`];
      return failures && <p key={split} className={failures.length ? "form-hint miner-warning" : "form-hint"}>
        {split === "train" ? "训练期" : "准入期"} · {failures.map((reason) => reasons[reason] ?? reason).join("、") || "通过全部严格门槛"}</p>;
    })}
    {error ? <p className="error" role="alert">{error}</p> : !daily ? <p className="empty" role="status">正在读取逐日统计…</p> :
      daily[horizon]?.length ? <>
        <div className="miner-detail-tools">
          <div className="segmented" role="group" aria-label="因子统计图表">{[["ic", "逐日 IC"], ["spread", "分组收益"]].map(([key, label]) =>
            <button key={key} type="button" aria-pressed={mode === key} onClick={() => { setMode(key); setPointer(null); }}>{label}</button>)}</div>
          {point && <span className="miner-reading" role="status">{point.date} · {mode === "ic" ?
            keys.map((key) => title[key] + " " + format(point[key], 4)).join(" · ") :
            `高分组 ${pct(point.standard)} · 低分组 ${pct(point.stress)} · 差 ${pct(point.benchmark)}`}</span>}
        </div>
        {point ? <div className="chart-body miner-daily-chart">
          <Chart points={points} keys={mode === "ic" ? keys : groupKeys} mode={mode} selected={pointer}
            onSelect={setPointer} label={mode === "ic" ? "准入期逐日 Rank IC 和 IC" : "准入期高低十分组标签差"} />
        </div> : <p className="empty">此记录没有保存逐日分组数据。</p>}
        {mode === "ic" && <div className="chart-legend"><span className="series-key">Rank IC</span><span className="series-key miner-ic-key">IC</span></div>}
        {mode === "spread" && <><div className="chart-legend"><span className="series-key">高分组</span><span className="series-key miner-ic-key">低分组</span>
          <span className="series-key benchmark-key">高低组差</span></div><p className="form-hint">按因子值取最高和最低各 10% 股票，展示平均未来收益标签及其差值。未扣交易成本。</p></>}
      </> : <p className="empty">此候选在该窗口没有可用的逐日统计。</p>}
    <FactorCorrelation id={id} factor={factor.id} peers={peers} />
  </div>;
}

export default function MinerResults({id, onLibrary}) {
  const [state, setState] = useState(null);
  const [error, setError] = useState("");
  const [filter, setFilter] = useState("all");
  const [horizon, setHorizon] = useState("1");
  const [order, setOrder] = useState({key: "grade", desc: false});
  const [expanded, setExpanded] = useState("");
  const [page, setPage] = useState(0);
  const trigger = useRef(null);
  const details = useRef(null);
  const pageSize = 24;
  useEffect(() => {
    const controller = new AbortController();
    request(`/api/miner-result?id=${encodeURIComponent(id)}`, {signal: controller.signal})
      .then(setState).catch((failure) => { if (!controller.signal.aborted) setError(failure.message); });
    return () => controller.abort();
  }, [id]);
  const all = state?.factors ?? [];
  const count = Object.fromEntries(grades.map((grade) => [grade, all.filter((factor) => factor.grade === grade).length]));
  const factors = all.filter(({grade}) => filter === "all" || filter === grade).sort((a, b) => {
    const value = (row) => order.key === "id" ? row.id : order.key === "grade" ? grades.indexOf(row.grade) : row.metrics[horizon]?.[order.key];
    const left = value(a), right = value(b);
    if (left == null || right == null) return Number(left == null) - Number(right == null);
    const compare = typeof left === "string" ? left.localeCompare(right) : left - right;
    return (order.desc ? -compare : compare) || a.id.localeCompare(b.id);
  });
  const pageCount = Math.max(1, Math.ceil(factors.length / pageSize));
  const currentPage = Math.min(page, pageCount - 1);
  const visible = factors.slice(currentPage * pageSize, (currentPage + 1) * pageSize);
  const activeFactor = visible.find(({id}) => id === expanded);
  function sort(key) {
    setOrder((current) => ({key, desc: current.key === key ? !current.desc : key !== "id" && key !== "grade"}));
    setPage(0);
    setExpanded("");
  }
  function openFactor(event, factor) {
    if (expanded === factor.id) {
      setExpanded("");
      return;
    }
    trigger.current = event.currentTarget;
    setExpanded(factor.id);
    requestAnimationFrame(() => details.current?.focus());
  }

  return <article className="panel miner-panel miner-results" id="miner-results">
    <div className="panel-head">
      <div><h2>候选因子评估</h2><p>表格展示准入期原始统计。严格准入同时检查训练期与准入期的 1 日及 5 日结果。</p></div>
      {all.length > 0 && <div className="miner-actions">
        <a className="button secondary" href="#factors" onClick={() => onLibrary(state.library)}>查看因子库</a>
        {count.strict > 0 && <a className="button primary" href={`#backtest?library=${encodeURIComponent(state.library)}`}>进入策略回测</a>}
      </div>}
    </div>
    {error && <PageState kind="error" title="无法读取候选因子" description={error} />}
    {!state && !error && <PageState kind="loading" title="正在读取候选因子…" />}
    {state && <>
      <dl className="miner-result-summary">
        <div><dt>已评估</dt><dd>{integer(all.length)}</dd></div>
        <div><dt>严格准入</dt><dd>{integer(count.strict)}</dd></div>
        <div><dt>研究候选</dt><dd>{integer(count.research)}</dd></div>
        <div><dt>未通过</dt><dd>{integer(count.unadmitted)}</dd></div>
      </dl>
      <div className="miner-result-toolbar">
        <div className="segmented" role="group" aria-label="预测周期">{["1", "5"].map((key) =>
          <button key={key} type="button" aria-pressed={horizon === key} onClick={() => setHorizon(key)}>{key} 日</button>)}</div>
        <label>筛选结果 <select value={filter} onChange={(event) => {
          setFilter(event.target.value);setPage(0);setExpanded("");
        }}><option value="all">全部候选</option>
          {grades.map((grade) => <option key={grade} value={grade}>{labels[grade]}</option>)}</select></label>
      </div>
      {factors.length ? <div className="table-wrap" tabIndex={0} role="region" aria-label="因子评估结果"><table>
        <thead><tr>{columns.map(([key, label], column) => {
          const direction = order.key === key ? order.desc ? "descending" : "ascending" : undefined;
          return <th key={key} scope="col" data-numeric={column > 0 && column < 5 || undefined} aria-sort={direction}>
            <SortButton order={direction} onClick={() => sort(key)}>{label}</SortButton>
          </th>;
        })}</tr></thead>
        <tbody>{visible.map((factor) => {
          const metric = factor.metrics[horizon] ?? {};
          return <tr key={factor.id}>
            <th scope="row"><button type="button" className="miner-factor-button" aria-expanded={expanded === factor.id}
              aria-controls={expanded === factor.id ? "miner-current-factor" : undefined}
              onClick={(event) => openFactor(event, factor)}>{factor.id}</button></th>
            <td data-numeric>{format(metric.mean_daily_rank_ic, 4)}</td><td data-numeric>{format(metric.icir, 3)}</td>
            <td data-numeric>{format(metric.rank_icir, 3)}</td><td data-numeric>{pct(metric.coverage)}</td>
            <td><span className="run-state" data-state={factor.grade === "strict" ? "passed" : factor.grade === "unadmitted" ? "risk" : undefined}>{labels[factor.grade]}</span></td>
          </tr>;
        })}</tbody>
      </table></div> : <PageState title={all.length ? "当前筛选条件下没有候选因子" : "本次任务没有可评估的候选因子"}
        description={all.length ? "切换筛选结果可以查看同批的其他候选。" : "可展开研究的执行过程检查候选生成和归档情况。"} />}
      <Pagination page={currentPage} count={pageCount} onChange={(next) => {setPage(next);setExpanded("");}} label="挖掘候选分页" />
      {activeFactor && <section id="miner-current-factor" ref={details} tabIndex={-1} aria-label={`候选详情 · ${activeFactor.id}`}>
        <button type="button" className="button secondary" onClick={() => {setExpanded("");trigger.current?.focus();}}>返回候选列表</button>
        <FactorDetails key={expanded + horizon} factor={activeFactor}
          peers={all.filter(({id}) => id !== expanded).map(({id}) => id)} id={id} horizon={horizon} />
      </section>}
      <p className="form-hint">严格准入的因子已保存到本次因子库。策略表现需要另行验证。</p>
    </>}
  </article>;
}
