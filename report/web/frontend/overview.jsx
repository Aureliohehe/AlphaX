import {useEffect, useMemo, useRef, useState} from "react";
import Chart, {Sparkline} from "./chart";
import {BestPair, holdoutTrials} from "./dashboard";
import {useBacktestIds} from "./resources";
import {conditions, format, jobStatus, PageHeading, PageState, pct, pp, signedPct, statusNames} from "./shared";

const empty = [];
const modes = {nav: "净值", drawdown: "回撤", excess: "超额收益"};
const seriesNames = {standard: "标准成本", stress: "双倍成本", benchmark: "标准成本匹配指数"};
const strategyKeys = ["standard", "stress"];

function ChartDisclosure({className, children}) {
  const details = useRef(null);
  const [open, setOpen] = useState(false);
  useEffect(() => {
    if (!open) return;
    function dismiss(event) {
      const element = details.current;
      if (element && !element.contains(event.target)) element.open = false;
    }
    document.addEventListener("pointerdown", dismiss);
    return () => document.removeEventListener("pointerdown", dismiss);
  }, [open]);

  return <details ref={details} className={className} onToggle={(event) => setOpen(event.currentTarget.open)}
    onBlur={(event) => {
      if (event.relatedTarget && !event.currentTarget.contains(event.relatedTarget)) event.currentTarget.open = false;
    }}
    onKeyDown={(event) => {
      if (event.key !== "Escape" || !event.currentTarget.open) return;
      event.preventDefault();
      event.currentTarget.open = false;
      event.currentTarget.querySelector("summary").focus();
    }}>{children}</details>;
}

function deriveSeries(series) {
  const max = {standard: 1, stress: 1, benchmark: 1};
  const drawdown = [], excess = [], sharpe = [];
  let previous = 1, mean = 0, variance = 0;
  const hasStressBenchmark = series.every(({stressBenchmark}) => Number.isFinite(stressBenchmark));
  series.forEach((point, index) => {
    const {date, standard, stress, benchmark, stressBenchmark} = point;
    const draw = {date};
    for (const key of Object.keys(max)) {
      max[key] = Math.max(max[key], point[key]);
      draw[key] = point[key] / max[key] - 1;
    }
    drawdown.push(draw);
    excess.push({date, standard: standard - benchmark, stress: hasStressBenchmark ? stress - stressBenchmark : null});
    const ret = standard / previous - 1;
    const change = ret - mean;
    mean += change / (index + 1);
    variance += change * (ret - mean);
    const sd = index > 0 ? Math.sqrt(variance / index) : 0;
    if (index >= 19 && sd > 1e-12) sharpe.push(mean / sd * Math.sqrt(252));
    previous = standard;
  });
  return {nav: series, drawdown, excess, sharpe, hasStressBenchmark};
}

function saveCsv(points, keys, mode) {
  const header = ["交易日", ...keys.map((key) => seriesNames[key] + modes[mode])];
  const lines = [header, ...points.map((point) => [point.date, ...keys.map((key) => point[key])])];
  const blob = new Blob(["\uFEFF", lines.map((line) => line.join(",")).join("\r\n"), "\r\n"],
    {type: "text/csv;charset=utf-8"});
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = `alphax-${mode}-${points[0].date}-${points.at(-1).date}.csv`;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function OverviewChart({series}) {
  const [mode, setMode] = useState("nav");
  const [range, setRange] = useState("all");
  const [custom, setCustom] = useState(null);
  const [pointer, setPointer] = useState(null);
  const [log, setLog] = useState(false);
  const [hidden, setHidden] = useState({});
  const available = useMemo(() => mode === "excess" ? strategyKeys.filter((key) => key !== "stress" || series.hasStressBenchmark) :
    Object.keys(seriesNames), [mode, series.hasStressBenchmark]);
  const keys = useMemo(() => available.filter((key) => !hidden[mode]?.includes(key)), [available, hidden, mode]);
  const data = series[mode];
  const first = data[0]?.date, last = data.at(-1)?.date;
  const years = useMemo(() => [...new Set(data.map(({date}) => date.slice(0, 4)))], [data]);
  const points = useMemo(() => {
    if (custom) return data.filter(({date}) => date >= custom.start && date <= custom.end);
    if (range === "recent") return data.slice(-63);
    return range === "all" ? data : data.filter(({date}) => date.startsWith(range));
  }, [custom, data, range]);
  const point = points[pointer ?? points.length - 1];
  const values = (key) => mode === "drawdown" ? pct(point[key]) : mode === "excess" ?
    pp(point[key]) : format(point[key], 3);
  const canLog = points.length > 0 && points.every((row) => keys.every((key) => row[key] > 0));
  const isLog = mode === "nav" && log && canLog;

  function changeRange(id) {
    setRange(id);
    setCustom(null);
    setPointer(null);
  }

  function changeDate(field, value) {
    if (!value || value < first || value > last) return;
    const next = {...(custom ?? {start: points[0]?.date ?? first, end: points.at(-1)?.date ?? last}), [field]: value};
    if (next.start > next.end) next[field === "start" ? "end" : "start"] = value;
    setCustom(next);
    setPointer(null);
  }

  function toggle(key) {
    if (keys.length === 1 && keys[0] === key) return;
    setHidden({...hidden, [mode]: keys.includes(key) ? [...(hidden[mode] ?? []), key] :
      hidden[mode].filter((value) => value !== key)});
  }

  return <article className="panel chart-panel" aria-labelledby="chart-title">
    <div className="panel-head chart-panel-head">
      <div><h2 id="chart-title">策略与基准</h2><p>沪深 300 冻结四因子 · {data.length ? `${data.length} 个交易日` : "历史检验"}</p></div>
      {data.length > 0 && <button className="button secondary chart-control" type="button" disabled={!points.length}
        onClick={() => saveCsv(points, keys, mode)}>导出 CSV</button>}
    </div>
    {data.length > 0 && <>
      <div className="chart-toolbar">
        <div className="segmented" role="group" aria-label="指标视图">
          {Object.entries(modes).map(([id, name]) => <button type="button" key={id} aria-pressed={mode === id}
            onClick={() => { setMode(id); setPointer(null); }}>{name}</button>)}
        </div>
        <div className="chart-tools">
          <div className="segmented" role="group" aria-label="图表时间范围">
            {[["all", "全部"], ["recent", "近 63 日"], ...years.map((year) => [year, year])].map(([id, name]) =>
              <button type="button" key={id} aria-pressed={!custom && range === id} onClick={() => changeRange(id)}>{name}</button>)}
          </div>
          <ChartDisclosure className="chart-range">
            <summary className="chart-control" aria-label="自定义时间范围">日期{custom ? " · 自定义" : ""}</summary>
            <div className="chart-range-fields">
              <label>起始日期<input type="date" min={first} max={last} value={custom?.start ?? points[0]?.date ?? first}
                onChange={(event) => changeDate("start", event.target.value)} /></label>
              <label>结束日期<input type="date" min={first} max={last} value={custom?.end ?? points.at(-1)?.date ?? last}
                onChange={(event) => changeDate("end", event.target.value)} /></label>
              <button className="button secondary chart-control" type="button" onClick={() => changeRange("all")}>重置范围</button>
            </div>
          </ChartDisclosure>
          {mode === "nav" && <button className="button secondary chart-control" type="button" aria-pressed={isLog}
            disabled={!canLog}
            onClick={() => setLog(!log)}>对数</button>}
        </div>
      </div>
      <div className="chart-caption chart-readings">
        {point && <time dateTime={point.date}>{point.date}</time>}
        <div className="chart-legend" role="group" aria-label="切换曲线">
          {available.map((key) => <button type="button" key={key} data-series={key} aria-pressed={keys.includes(key)}
            aria-disabled={keys.length === 1 && keys[0] === key} title={keys.length === 1 && keys[0] === key ? "至少保留一条曲线" : undefined}
            onClick={() => toggle(key)}>
            <i aria-hidden="true" />{seriesNames[key]}{point && keys.includes(key) && <strong>{values(key)}</strong>}
          </button>)}
        </div>
      </div>
    </>}
    <div className="chart-body">
      {point ? <Chart id="nav-chart" points={points} keys={keys} selected={pointer} onSelect={setPointer} mode={mode}
        logScale={isLog} label={`${modes[mode]}图表，使用方向键或 Home 和 End 查看交易日`} /> :
        <PageState title={data.length ? "所选区间内没有交易日" : "缺少逐日收益数据"}
          description={data.length ? "可重置日期范围，查看完整净值历史。" : "需要本地冻结检验产物中的逐日收益文件。"}>
          {data.length > 0 && <button className="button secondary" type="button" onClick={() => changeRange("all")}>重置范围</button>}
        </PageState>}
      {point && pointer !== null && <div className="chart-hint" data-side={pointer > (points.length - 1) / 2 ? "left" : "right"} aria-hidden="true">
        <time dateTime={point.date}>{point.date}</time>
        {keys.map((key) => <div key={key}><span>{seriesNames[key]}</span><strong>{values(key)}</strong></div>)}
      </div>}
    </div>
    {point && <div className="visually-hidden" role="status">{[point.date, ...keys.map((key) => seriesNames[key] + " " + values(key))].join(" · ")}</div>}
    {mode === "excess" && <p className="chart-footnote">策略累计收益减同档成本下的匹配指数累计收益，单位为百分点。</p>}
  </article>;
}

function MetricCard({label, value, date, comparison, detail, values, tone}) {
  return <article className="metric overview-metric">
    <div className="metric-top"><h2>{label}</h2><ChartDisclosure className="metric-help">
      <summary aria-label={`解释${label}`}>?</summary><p>{detail}</p>
    </ChartDisclosure></div>
    <div className="metric-value">
      <strong className={tone}>{value}</strong>
      {values.length > 1 && <Sparkline values={values} tone={tone} />}
    </div>
    <div className="metric-meta"><span>{comparison}</span><span>{date}</span></div>
  </article>;
}

function ResearchWorkflow({jobs, onLibrary}) {
  const active = jobs.find((job) => job.status === "running");
  const research = jobs.find((job) => ["miner", "backtest"].includes(job.kind));
  const {ids} = useBacktestIds(research?.kind === "backtest" && research.status === "passed" ? research.id : null);
  const latest = active ?? research ?? jobs[0];
  let href, action;
  if (latest?.kind === "miner" && latest.status === "passed" && latest.library) {
    href = "#factors"; action = "查看因子库";
  } else if (latest?.kind === "backtest" && latest.status === "passed") {
    href = `#backtest?run=${latest.id}`; action = "查看回测结果";
  } else if (latest) {
    href = `#runs?job=${latest.id}`; action = "查看运行进度";
  } else if (ids.length) {
    href = `#backtest?run=${ids[0]}`; action = "查看最近回测";
  }
  return <article className="panel workflow-panel">
    <div className="panel-head"><h2>研究工作流</h2><a className="text-link" href="#workflow">查看研究工作流</a></div>
    {href ? <div className="workflow-recent">
      <div><p className="workflow-context">最近研究</p><h3>{latest ? conditions[latest.kind] : "策略回测"}</h3>
        <span className="run-state" data-state={latest ? jobStatus(latest) : "passed"}>{latest ? statusNames[jobStatus(latest)] : "已完成"}</span></div>
      <a className="button primary" href={href} onClick={() => { if (href === "#factors") onLibrary(latest.library); }}>{action}</a>
    </div> : <>
      <p className="workflow-context">从可检验的假设出发。例如，低波动率股票是否带来更好的风险调整后收益？</p>
      <ol className="workflow-steps">
        <li><a href="#miner"><b>提出假设</b><span>挖掘可检验的因子</span></a></li>
        <li><a href="#factors"><b>筛选因子</b><span>核对统计指标和入池状态</span></a></li>
        <li><a href="#backtest"><b>模拟策略</b><span>评估扣费收益和风险</span></a></li>
        <li><a href="#results"><b>复核结果</b><span>比较基准与留出表现</span></a></li>
      </ol>
      <a className="button primary" href="#miner">开始因子研究</a>
    </>}
  </article>;
}

export default function Overview({data, error, reload, jobs, onLibrary}) {
  const [standard, stress] = holdoutTrials(data?.holdout);
  const raw = data?.holdout?.series ?? empty;
  const series = useMemo(() => deriveSeries(raw), [raw]);
  const date = standard?.start && standard?.end ? `${standard.start.slice(0, 4)}–${standard.end.slice(0, 4)}` : "—";
  const baseline = (trial) => Number.isFinite(trial?.matched_excess_cumulative_pp) ?
    `较匹配指数 ${pp(trial.matched_excess_cumulative_pp / 100)}` : "匹配指数暂无数据";
  const limit = data?.holdout?.cost_impact?.drawdown_limit ?? .08;
  const breached = Number.isFinite(standard?.max_drawdown) && standard.max_drawdown <= -limit;

  return <section id="overview" data-view>
    <PageHeading title="研究总览" description="沪深 300 四因子策略 · 冻结检验结果">
      {breached && <span className="run-state" data-state="risk">回撤阈值未通过</span>}
      {standard && <div className="period-label"><time dateTime={standard.start}>{standard.start}</time><span>—</span>
        <time dateTime={standard.end}>{standard.end}</time></div>}
    </PageHeading>
    {!data ? <PageState kind={error ? "error" : "loading"} title={error ? "无法读取研究归档" : "正在读取研究归档…"} description={error}>
      {error && <button className="button secondary" type="button" onClick={reload}>重试</button>}
    </PageState> : <>
    {standard ? <div className="cards overview-cards" aria-label="冻结四因子关键指标">
      <MetricCard label="累计净收益" value={signedPct(standard?.cumulative_return)} date={date} comparison={baseline(standard)}
        detail="标准交易成本下，从期初到期末的累计净收益。匹配指数使用同一仓位路径与费用。" values={raw.map((row) => row.standard)} tone={standard?.cumulative_return >= 0 ? "good" : "risk"} />
      <MetricCard label="双倍成本净收益" value={signedPct(stress?.cumulative_return)} date={date} comparison={baseline(stress)}
        detail="佣金与滑点加倍后重新执行的累计净收益，卖出税费沿用原口径。" values={raw.map((row) => row.stress)} tone={stress?.cumulative_return >= 0 ? "good" : "risk"} />
      <MetricCard label="夏普比率" value={format(standard?.sharpe)} date={date} comparison="无风险利率 0%"
        detail="标准成本下的超额日均收益除以日收益样本标准差，再按 252 个交易日年化。趋势从第 20 个交易日起计算。"
        values={series.sharpe} tone="neutral" />
      <MetricCard label="最大回撤" value={pct(standard?.max_drawdown)} date={date}
        comparison={breached ? `触及 ${format(limit * 100, 0)}% 策略准入上限` : "标准交易成本"} detail="净值相对历史峰值的最大跌幅，期初净值计入峰值。"
        values={series.drawdown.map((row) => row.standard)} tone={breached ? "risk" : "neutral"} />
    </div> : <PageState title="暂无冻结策略指标" description="本机缺少可读取的两档成本检验归档。" />}
    <div className="overview-grid">
      <OverviewChart series={series} />
      <article className="panel best-panel">
        <h2>因子增量实验</h2>
        <div id="best"><BestPair pair={data.paired} /></div>
        {data.paired && <a className="button secondary full" href="#results?experiment=increment">查看完整实验对照</a>}
      </article>
    </div></>}
    <ResearchWorkflow jobs={jobs} onLibrary={onLibrary} />
  </section>;
}
