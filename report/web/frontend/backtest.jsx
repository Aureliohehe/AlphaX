import {useEffect, useState} from "react";
import BacktestReport from "./backtest-report";
import {format, grades, jobStatus, LibraryOptions, Log, PageHeading, PageState, pct, request, ResearchStages, statusNames, Table} from "./shared";

const stages = [
  ["prepare", "校验配置与数据", "检查候选、显式标签日期、交易日历及研究计划。"],
  ["admission", "滚动筛选因子", "按历史截点生成候选评估和因子库快照。"],
  ["selection", "验证并冻结策略", "重放筛选期信号，比较配置并按准入门槛冻结。"],
  ["holdout", "留出期模拟交易", "沿用冻结交易配置，模拟开平仓并计费。"],
  ["report", "发布绩效与研究产物", "保存持仓、扣费账本和输入指纹。"],
];
const defaults = {initial_cash: 1000000, annual_risk_free_rate: .0381};
const labels = {...statusNames, passed: "已完成", interrupted: "未归档"};
const dateKeys = ["train_start", "initial_as_of", "selection_start", "selection_end", "holdout_start", "holdout_end"];
const sourceKinds = {train: "来源训练期", validation: "来源筛选期", backtest: "来源回测期"};
const factorsByMode = {strict: "通过筛选", all: "全部因子", custom: "自定义选择"};

function useResource(path, refresh) {
  const [state, setState] = useState(null);
  useEffect(() => {
    if (!path) return;
    const controller = new AbortController();
    request(path, {signal: controller.signal}).then((data) => setState({path, data})).catch((error) => {
      if (!controller.signal.aborted) setState({path, error: error.message});
    });
    return () => controller.abort();
  }, [path, refresh]);
  return state?.path === path ? state : null;
}

function FactorPicker({catalog, catalogLoading, library, setLibrary, source, mode, setMode, chosen, flip}) {
  const [query, setQuery] = useState("");
  const [expanded, setExpanded] = useState("");
  const needle = query.trim().toLowerCase();
  const factors = source?.factors.filter((row) => [row.id, row.hypothesis].some((value) => value?.toLowerCase().includes(needle))) ?? [];
  const details = source?.factors.find((row) => row.id === expanded);
  return <article className="panel backtest-panel">
    <div className="panel-head"><div><h2>构建因子组合</h2><p>冻结本次候选。每轮准入会按训练数据重新判断方向与资格。</p></div>
      {source && <span className="run-state">已选 {chosen.length} / {source.factors.length}</span>}</div>
    <label className="backtest-field">因子来源<select name="library" value={library} required disabled={!catalog.length}
      onChange={(event) => { setLibrary(event.target.value); setQuery(""); setExpanded(""); }}>
      <option value="">{catalogLoading ? "正在读取因子库…" : "选择因子库"}</option><LibraryOptions catalog={catalog} /></select></label>
    {!catalogLoading && !catalog.length && <p className="form-hint">暂无因子库。<a className="text-link" href="#miner">前往因子挖掘</a></p>}
    {source && <>
      <div className="backtest-factor-controls">
        <div className="segmented" role="group" aria-label="因子筛选方式">
          {Object.entries(factorsByMode).map(([key, text]) => <button type="button" key={key}
            aria-pressed={mode === key} onClick={() => setMode(key)}>{text}</button>)}
        </div>
        <label>搜索因子 <input type="search" value={query} onChange={(event) => setQuery(event.target.value)} /></label>
      </div>
      <div className="table-wrap backtest-factor-table" tabIndex={0} role="region" aria-label="选择因子组合">
        <table><thead><tr><th scope="col">选择</th><th scope="col">候选因子</th><th scope="col">Rank IC</th>
          <th scope="col">ICIR</th><th scope="col">历史方向</th><th scope="col">来源状态</th></tr></thead>
          <tbody>{factors.map((factor) => <tr key={factor.id} data-selected={chosen.includes(factor.id)}>
            <td><input type="checkbox" aria-label={`选用 ${factor.id}`} checked={chosen.includes(factor.id)}
              onChange={() => flip(factor.id)} /></td>
            <th scope="row"><button type="button" className="miner-factor-button" aria-expanded={expanded === factor.id}
              onClick={() => setExpanded(expanded === factor.id ? "" : factor.id)}>{factor.id}</button></th>
            <td>{format(factor.rank_ic, 4)}</td><td>{format(factor.icir, 3)}</td>
            <td>{factor.direction < 0 ? "反向" : factor.direction > 0 ? "正向" : "—"}</td>
            <td>{grades[factor.grade] ?? "—"}</td>
          </tr>)}</tbody>
        </table>
        {!factors.length && <p className="empty">没有匹配的因子。</p>}
      </div>
      {details && <div className="backtest-factor-detail"><strong>{details.id}</strong><code className="miner-expression">{details.expression}</code>
        {details.hypothesis && <p className="form-hint">{details.hypothesis}</p>}</div>}
      <div className="backtest-combination"><strong>本次候选组合</strong><p>{chosen.length ? chosen.join(" + ") : "请勾选至少一个候选。"}</p></div>
    </>}
  </article>;
}

function Configuration({values, update, reset}) {
  const rows = values.configs?.split(";").map((row) => row.split(",")) ?? [];
  function changeConfig(index, column, value) {
    update("configs", rows.map((row, rowIndex) => row.map((cell, colIndex) =>
      rowIndex === index && colIndex === column ? value : cell).join(",")).join(";"));
  }
  const configFields = [["总敞口 β", 0, 1, "any"], ["净敞口偏向 γ", -1, 1, "any"], ["多头数", 0, undefined, 1], ["空头数", 0, undefined, 1]];
  return <article className="panel backtest-panel">
    <div className="panel-head"><div><h2>策略配置</h2><p>仅用策略选择期比较最多三组配置，随后冻结。</p></div>
      <button className="button secondary" type="button" onClick={reset}>恢复默认</button></div>
    <div className="backtest-core-controls">
      <label>初始资金（账户单位）<input type="number" min="0.01" step="any" required value={values.initial_cash}
        onChange={(event) => update("initial_cash", event.target.value)} /></label>
      <label>单边综合费用（%）<input type="number" min="0" max="100" step="any" required
        value={values.cost_rate === "" || values.cost_rate == null ? "" : Number((Number(values.cost_rate) * 100).toPrecision(12))}
        onChange={(event) => update("cost_rate", event.target.value === "" ? "" : Number(event.target.value) / 100)} /></label>
    </div>
    <div className="backtest-configs">
      {rows.map((row, index) => <fieldset key={index} className="backtest-config-row"><legend>备选配置 {index + 1}</legend>
        <div className="backtest-config-grid">{configFields.map(([title, min, max, step], column) =>
          <label key={title}>{title}<input type="number" required min={min} max={max} step={step} value={row[column] ?? ""}
            onChange={(event) => changeConfig(index, column, event.target.value)} /></label>)}</div>
        {rows.length > 1 && <button className="text-link backtest-text-button" type="button"
          onClick={() => update("configs", rows.filter((_, rowIndex) => rowIndex !== index).map((item) => item.join(",")).join(";"))}>移除这组配置</button>}
      </fieldset>)}
      {rows.length < 3 && <button type="button" className="button secondary"
        onClick={() => update("configs", [...rows.map((row) => row.join(",")), "0.8,1,30,0"].join(";"))}>新增备选配置</button>}
    </div>
    <dl className="backtest-facts backtest-model">
      <div><dt>组合权重</dt><dd>因子按方向调整后的截面百分位等权合成，多头与空头各自等权。</dd></div>
      <div><dt>交易模拟</dt><dd>交易日收盘评分，下一交易日开盘建仓、当日收盘平仓。</dd></div>
      <div><dt>参考组合</dt><dd>同日有有效执行标签的股票等权收益。</dd></div>
      <div><dt>成本模型</dt><dd>按开仓与平仓名义金额计费，使用单一费率。</dd></div>
    </dl>
    <details className="disclosure backtest-advanced">
      <summary>高级配置</summary>
      <div className="backtest-core-controls">
        {[["maintenance_days", "维护间隔（自然日）", 1, 3650], ["admission_sessions", "准入窗口（交易日）", 6, 5000],
          ["min_train_sessions", "最低训练交易日", 6, 5000], ["warmup_sessions", "面板预热上限", 0, 5000],
          ["annual_risk_free_rate", "年化无风险利率（小数）", -.999999, undefined, "any"]].map(([key, title, min, max, step = 1]) =>
          <label key={key}>{title}<input type="number" required min={min} max={max} step={step} value={values[key] ?? ""}
            onChange={(event) => update(key, event.target.value)} /></label>)}
      </div>
      <p className="form-hint">策略选择期的准入条件为年化收益大于 8%、夏普大于 0.6、最大回撤小于 8%。</p>
    </details>
  </article>;
}

function validDates(values) {
  const [train, cutoff, selection, selectionEnd, holdout, end] = dateKeys.map((key) => values[key]);
  return Boolean(train && train < cutoff && cutoff < selection && selection <= selectionEnd && selectionEnd < holdout && holdout <= end);
}
function validConfigs(spec) {
  const rows = spec?.split(";") ?? [];
  const distinct = new Set(rows.map((row) => row.split(",").map(Number).join(",")));
  return distinct.size === rows.length && rows.length > 0 && rows.length <= 3 && rows.every((row) => {
    const cells = row.split(",");
    const [beta, gamma, long, short] = cells.map(Number);
    return cells.length === 4 && cells.every((cell) => cell.trim() && Number.isFinite(Number(cell))) &&
      beta > 0 && beta <= 1 && gamma >= -1 && gamma <= 1 && Number.isInteger(long) && Number.isInteger(short) &&
      long >= 0 && short >= 0 && (gamma === -1 || long > 0) && (gamma === 1 || short > 0);
  });
}

function Windows({values, update, source, datesOk}) {
  const windows = source?.windows ?? [];
  const flags = windows.filter((span) => span.end >= values.holdout_start);
  return <article className="panel backtest-panel">
    <div className="panel-head"><div><h2>回测时间区间</h2><p>先筛选因子和配置，再评估冻结后的留出表现。</p></div></div>
    {[["首轮训练与准入", "train_start", "initial_as_of"], ["策略选择期", "selection_start", "selection_end"],
      ["冻结后留出期", "holdout_start", "holdout_end"]].map(([title, left, right]) => <fieldset key={left} className="backtest-window">
      <legend>{title}</legend><div className="backtest-core-controls">
        <label>开始<input type="date" required value={values[left] ?? ""} onChange={(event) => update(left, event.target.value)} /></label>
        <label>{left === "train_start" ? "首次准入截点" : "结束"}<input type="date" required value={values[right] ?? ""}
          onChange={(event) => update(right, event.target.value)} /></label></div>
    </fieldset>)}
    <div className="backtest-checks">
      <p className={datesOk ? "run-state" : "run-state warning"} data-state={datesOk ? "passed" : "failed"} role="status">
        {datesOk ? "配置区间已按时间分离" : "请检查起止日期及区间重叠"}</p>
      {source && <div className="note warning">
        {flags.length ? "来源记录已使用留出窗口内或更晚的数据，应按回顾性研究解读。" : windows.length ?
          "已知来源窗口早于留出期。完整独立性仍待核验。" : "来源缺少可核对的历史窗口，独立性未核验。"}
        {windows.length > 0 && <ul>{windows.map(({kind, start, end}) => <li key={kind}>{sourceKinds[kind]} {start} 至 {end}</li>)}</ul>}
      </div>}
      <p className="form-hint">工作台使用探索性数据路径。资金管理、数据审查和候选来源均应结合冻结快照复核。</p>
    </div>
  </article>;
}

function RunView({job, study, error, edit}) {
  const progress = job?.backtest_progress ?? study?.progress;
  const running = job?.status === "running";
  const lines = [...(progress?.lines ?? []), ...(job?.lines ?? [])];
  const terminal = job && !running;
  return <article className="panel backtest-panel backtest-run">
    <div className="panel-head"><div><h2>{job?.name ?? study?.name ?? "回测任务"}</h2><p>{job?.id ? `任务 ${job.id}` : "正在读取回测状态…"}</p></div>
      {job && <span className="run-state" role="status" data-state={jobStatus(job)}>{labels[jobStatus(job)]}</span>}</div>
    {error && <p className="error" role="alert">{error}</p>}
    <div className="backtest-split">
      <section>
        <h3>回测执行流程</h3>
        <ResearchStages stages={stages} phase={progress?.phase ?? "prepare"} status={job?.status} stopping={job?.cancel_requested}
          detail={(key, state) => state === "running" && ["admission", "holdout"].includes(key) && progress?.planned > 0 ?
            <p className="form-hint">已存档 {progress.rounds} / {progress.planned} 个维护轮次</p> : null} />
        {terminal && job.status !== "passed" && <p className="note warning">{progress?.stage && `阶段 ${progress.stage} · `}
          {progress?.error || job.error || (job.exit_code ? `退出码 ${job.exit_code}` : "任务结果尚未归档。")}</p>}
        {terminal && study?.controls && <button className="button secondary" type="button" onClick={() => edit(study)}>使用原配置重试</button>}
      </section>
      <section className="backtest-live-log"><h3>运行日志</h3><Log aria-label="策略回测日志" value={lines.join("\n") || "等待流程输出。"} /></section>
    </div>
  </article>;
}

export default function Backtest({active, jobs, jobError, launch, busy, settings, settingsError, catalog, catalogLoading, catalogError, requestedRun, requestedLibrary}) {
  const [library, setLibrary] = useState("");
  const [mode, setMode] = useState("strict");
  const [custom, setCustom] = useState([]);
  const [name, setName] = useState("");
  const [changes, setChanges] = useState({});
  const [error, setError] = useState("");
  const [historyOpen, setHistoryOpen] = useState(false);
  const source = catalog.find(({id}) => id === library);
  const values = {...settings?.values, ...defaults, ...changes};
  const factors = source?.factors ?? [];
  const chosen = factors.filter((factor) => mode === "all" || (mode === "strict" ? factor.grade === "strict" : custom.includes(factor.id)))
    .map(({id}) => id);
  const datesOk = validDates(values);
  const configsOk = validConfigs(values.configs);
  const runs = jobs.filter(({kind}) => kind === "backtest");
  const live = runs.find(({id}) => id === requestedRun);
  const latest = runs.find(({status}) => status === "running");
  const finished = runs.find(({status}) => status !== "running");
  const record = useResource(active && requestedRun ? "/api/backtest-study?id=" + encodeURIComponent(requestedRun) : null, live?.status);
  const history = useResource(active && historyOpen ? "/api/backtest-history" : null, finished?.id);
  const saved = record?.data;
  const job = live ?? saved?.job ?? (saved ? {status: "interrupted", id: requestedRun} : null);
  const report = useResource(active && requestedRun && job?.status === "passed" ? "/api/backtest?id=" + encodeURIComponent(requestedRun) : null);
  const merged = new Map((history?.data ?? []).map((entry) => [entry.id, entry]));
  for (const task of runs) merged.set(task.id, {...merged.get(task.id), ...task});
  const historyRows = [...merged.values()].sort((a, b) => (b.started ?? b.finished ?? 0) - (a.started ?? a.finished ?? 0));
  const showRun = (id) => { location.hash = id ? "backtest?run=" + encodeURIComponent(id) : "backtest"; };

  useEffect(() => {
    if (requestedLibrary && catalog.some(({id}) => id === requestedLibrary)) {
      setLibrary(requestedLibrary);
      setMode("strict");
    }
  }, [requestedLibrary, catalog]);

  function changeMode(next) {
    if (next === "custom" && mode !== "custom") setCustom(chosen);
    setMode(next);
  }
  function flip(id) {
    setCustom(chosen.includes(id) ? chosen.filter((key) => key !== id) : [...chosen, id]);
    setMode("custom");
  }
  function update(key, value) {
    setChanges((current) => ({...current, [key]: value}));
    setError("");
  }
  function edit(record) {
    if (record?.controls) {
      setChanges(record.controls);
      setLibrary(record.source?.id ?? "");
      setCustom(record.source?.factor_ids ?? []);
      setMode("custom");
      setName("");
    }
    showRun(null);
  }
  async function submit(event) {
    event.preventDefault();
    setError("");
    if (!chosen.length || !datesOk || !configsOk || !settings || busy) return;
    const controls = Object.fromEntries(Object.entries(changes).map(([key, value]) =>
      [key, dateKeys.includes(key) || key === "configs" ? value : Number(value)]));
    try {
      const id = await launch("backtest", {kind: "backtest", library, grade: mode === "strict" ? "strict" : "", factor_ids: chosen,
        controls, name: name.trim() || "策略回测"});
      if (id) showRun(id);
    } catch (failure) {
      setError(failure.message);
    }
  }
  const unavailable = settingsError || catalogError || (!settings ? "正在读取研究设置…" : busy ? "已有任务在运行。" :
    !source ? "请先选择因子库。" : !chosen.length ? "请勾选至少一个候选因子。" : !datesOk ? "请修正回测时间区间。" :
    !configsOk ? "请检查敞口、多空头寸数及配置是否重复。" : "");
  return <section id="backtest" data-view>
    <PageHeading title="策略回测" description="冻结候选组合与交易配置，检查策略的留出期表现。">
      <button className="button secondary" type="button" aria-expanded={historyOpen}
        aria-controls="backtest-history" onClick={() => setHistoryOpen(!historyOpen)}>历史回测记录</button>
        {requestedRun && <a className="button secondary" href="#backtest">新建回测</a>}
        {!requestedRun && latest && <a className="button secondary" href={`#backtest?run=${latest.id}`}>查看运行中任务</a>}
    </PageHeading>
    <article id="backtest-history" className="panel backtest-panel" hidden={!historyOpen}>
      <h2>历史回测记录</h2>
      {historyRows.length > 0 ? <Table numeric={[2]} headers={["策略名称", "运行时间", "累计净收益", "状态"]} rows={historyRows.map((entry) => [
        <a className="text-link" href={`#backtest?run=${entry.id}`} onClick={() => setHistoryOpen(false)}>{entry.name ?? entry.id}</a>,
        entry.started ? new Date(entry.started * 1000).toLocaleString("zh-CN", {hour12: false}) : "—",
        pct(entry.return), <span className="run-state" data-state={entry.status}>{labels[entry.status]}</span>,
      ])} /> : <PageState kind={history?.error ? "error" : history ? "empty" : "loading"}
        title={history?.error ? "无法读取回测记录" : history ? "暂无回测记录" : "正在读取回测记录…"}
        description={history?.error || (history ? "完成一次策略回测后，可从此处打开绩效报告。" : undefined)} />}
    </article>
    {requestedRun && job?.status === "passed" && report?.data && <BacktestReport key={requestedRun} id={requestedRun} result={report.data} edit={edit} />}
    {requestedRun && !report?.data && <RunView job={job} study={saved} error={record?.error || report?.error || jobError} edit={edit} />}
    {!requestedRun && <form id="backtest-form" className="research-form" onSubmit={submit} onInvalidCapture={(event) => {
      const details = event.target.closest("details");
      if (details) details.open = true;
    }}>
      <div className="backtest-split">
        <div className="backtest-stack">
          <FactorPicker catalog={catalog} catalogLoading={catalogLoading} library={library} source={source} mode={mode}
            setLibrary={(id) => { setLibrary(id); setMode("strict"); setCustom([]); setError(""); }}
            setMode={changeMode} chosen={chosen} flip={flip} />
          <Configuration values={values} update={update} reset={() => {
            setChanges((current) => Object.fromEntries(Object.entries(current).filter(([key]) => dateKeys.includes(key))));
            setError("");
          }} />
        </div>
        <div className="backtest-stack">
          <article className="panel backtest-panel">
            <h2>本次策略</h2>
            <label className="backtest-field">策略名称<input value={name} maxLength={80} placeholder="策略回测" onChange={(event) => setName(event.target.value)} /></label>
            {settings?.values?.panel && <p className="form-hint backtest-data-path" title={settings.values.panel}>面板 {settings.values.panel}</p>}
            <a className="text-link" href="#data">核对数据源</a>
          </article>
          <Windows values={values} update={update} source={source} datesOk={datesOk} />
          <article className="panel backtest-panel"><h2>回测执行流程</h2><ResearchStages stages={stages} /></article>
        </div>
      </div>
      <div className="panel backtest-panel backtest-submit">
        <div><p id="backtest-start-status" role="status">{unavailable || `将冻结 ${chosen.length} 个候选因子`}</p>{error && <p className="form-error" role="alert">{error}</p>}</div>
        <button className="button primary" disabled={Boolean(unavailable)} aria-describedby="backtest-start-status">开始策略回测</button>
      </div>
    </form>}
  </section>;
}
