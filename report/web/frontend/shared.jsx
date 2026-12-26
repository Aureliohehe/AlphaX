import {useId, useLayoutEffect, useRef} from "react";

export const pages = {
  overview: "研究总览", agent: "研究 Agent", miner: "因子挖掘", factors: "因子库", backtest: "策略回测",
  workflow: "研究工作流", results: "实验对照", runs: "运行中心", history: "运行记录",
  data: "数据管理", settings: "系统设置",
};
export const conditions = {
  demo: "离线流程演示", smoke: "核心功能诊断", preflight: "美股数据完整性检查",
  miner: "因子挖掘", backtest: "独立回测", "pair-evaluation": "因子配对评估",
};
export const statusNames = {running: "运行中", stopping: "正在停止", passed: "已完成", failed: "运行失败",
  cancelled: "已停止", interrupted: "未归档终态"};
export const jobStatus = (job) => job.status === "running" && job.cancel_requested ? "stopping" : job.status;
export const grades = {strict: "通过筛选", research: "研究候选", unadmitted: "未通过筛选", unknown: "暂无评估"};

export function format(value, digits = 2) {
  if (!Number.isFinite(value)) return "—";
  const rounded = value.toFixed(digits);
  return Number(rounded) === 0 ? rounded.replace(/^-/, "") : rounded;
}
export const pct = (value) => Number.isFinite(value) ? format(value * 100) + "%" : "—";
export const integer = (value) => Number.isFinite(value) ? value.toLocaleString("zh-CN") : "—";
export function delta(value) {
  const scaled = format(value * 100);
  return Number(scaled) > 0 ? "+" + scaled : scaled;
}
export const signedPct = (value) => Number.isFinite(value) ? delta(value) + "%" : "—";
export const pp = (value) => Number.isFinite(value) ? delta(value) + " pp" : "—";

export async function request(path, options) {
  const response = await fetch(path, options);
  let payload;
  try {
    payload = await response.json();
  } catch (error) {
    if (error.name === "AbortError") throw error;
    throw new Error("本地服务返回了无法读取的响应。");
  }
  if (!response.ok) {
    const error = new Error(payload?.error ?? "本地服务请求失败。");
    error.status = response.status;
    throw error;
  }
  return payload;
}

export function postJson(path, payload, options) {
  return request(path, {
    ...options,
    method: "POST",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify(payload),
  });
}

export function PageHeading({title, description, children}) {
  return <header className="page-heading"><div><h1>{title}</h1>{description && <p>{description}</p>}</div>
    {children && <div className="page-actions">{children}</div>}</header>;
}

export function PageState({title, description, kind = "empty", children}) {
  return <div className="page-state" data-kind={kind} role={kind === "error" ? "alert" : "status"}>
    <strong>{title}</strong>{description && <p>{description}</p>}
    {children && <div className="state-actions">{children}</div>}
  </div>;
}

export function Missing() {
  return <PageState title="暂无实验归档" description="有可读的本地实验产物后，这里会显示结果。" />;
}

export function Source({directory}) {
  return <p className="technical">本地产物 <code>{directory}</code></p>;
}

export function SortButton({children, order, onClick}) {
  return <button type="button" className="table-sort" onClick={onClick}>{children}
    <span aria-hidden="true">{order === "descending" ? "↓" : order === "ascending" ? "↑" : "↕"}</span>
  </button>;
}

export function Pagination({page, count, onChange, label}) {
  if (count <= 1) return null;
  return <nav className="pagination" aria-label={label}>
    <button type="button" className="button secondary" disabled={page === 0} onClick={() => onChange(page - 1)}>上一页</button>
    <span>第 {page + 1} / {count} 页</span>
    <button type="button" className="button secondary" disabled={page + 1 === count} onClick={() => onChange(page + 1)}>下一页</button>
  </nav>;
}

export function ViewTabs({items, selected, onChange, label, children}) {
  const base = useId();
  const triggers = useRef([]);
  return <>
    <div className="segmented view-tabs" role="tablist" aria-label={label}>
      {items.map(([id, name], index) => <button key={id} ref={(node) => {triggers.current[index] = node;}} type="button"
        role="tab" id={base + id} aria-selected={selected === id} aria-controls={base + "panel"}
        tabIndex={selected === id ? 0 : -1} onClick={() => onChange(id)}
        onKeyDown={(event) => {
          const moves = {ArrowLeft: (index + items.length - 1) % items.length, ArrowRight: (index + 1) % items.length,
            Home: 0, End: items.length - 1};
          if (!Object.hasOwn(moves, event.key)) return;
          event.preventDefault();
          const next = moves[event.key];
          onChange(items[next][0]);
          triggers.current[next].focus();
        }}>{name}</button>)}
    </div>
    <div className="view-tab-panel" id={base + "panel"} role="tabpanel" tabIndex={0} aria-labelledby={base + selected}>{children}</div>
  </>;
}

export function Table({headers, rows, label = headers.join("、"), numeric = [], className = "", firstHeading = true, sort, onSort, rowKeys}) {
  return (
    <div className={`table-wrap ${className}`} tabIndex={0} role="region" aria-label={label}>
      <table>
        <thead><tr>{headers.map((header, column) => {
          const order = sort?.column === column ? sort.order : undefined;
          return <th key={column} data-numeric={numeric.includes(column) || undefined} aria-sort={order} scope="col">
            {onSort?.[column] ? <SortButton order={order} onClick={onSort[column]}>{header}</SortButton> : header}</th>;
        })}</tr></thead>
        <tbody>{rows.map(([name, ...cells], index) => (
          <tr key={rowKeys?.[index] ?? index}>
            {firstHeading ? <th scope="row">{name}</th> : <td>{name}</td>}
            {cells.map((cell, column) => <td key={column} data-numeric={numeric.includes(column + 1) || undefined}>{cell}</td>)}
          </tr>
        ))}</tbody>
      </table>
    </div>
  );
}

export function Metrics({items, ...props}) {
  return (
    <div className="cards" {...props}>
      {items.map(([label, value, hint, tone]) => (
        <article className="metric" key={label}>
          <span className="metric-label">{label}</span>
          <strong className={value === "—" ? undefined : tone}>{value}</strong>
          {hint && <small>{hint}</small>}
        </article>
      ))}
    </div>
  );
}

export function Log({value, ...props}) {
  const log = useRef(null);
  const follow = useRef(true);
  useLayoutEffect(() => {
    if (follow.current) log.current.scrollTop = log.current.scrollHeight;
  }, [value]);
  return (
    <pre {...props} ref={log} tabIndex={0} onScroll={(event) => {
      const el = event.currentTarget;
      follow.current = el.scrollHeight - el.scrollTop - el.clientHeight < 25;
    }}>{value}</pre>
  );
}

export function ResearchStages({stages, phase, status, stopping, detail}) {
  const current = stages.findIndex(([key]) => key === phase);
  return <ol className="miner-stages">
    {stages.map(([key, title, description], index) => {
      const complete = status === "passed" || index < current;
      const state = complete ? "passed" : index === current && status ? status : "pending";
      const label = complete ? "完成" : state === "pending" ? "待执行" :
        state === "running" && stopping ? statusNames.stopping : statusNames[state] ?? "未归档";
      return <li key={key} data-state={state} aria-current={state === "running" ? "step" : undefined}>
        <span className="miner-stage-dot" aria-hidden="true">{complete ? "✓" : state === "failed" ? "!" : ""}</span>
        <div><strong>{title}</strong><p>{description}</p>{detail?.(key, state)}</div>
        <span className="miner-stage-state">{label}</span>
      </li>;
    })}
  </ol>;
}

export function LibraryOptions({catalog}) {
  return catalog.map(({id, name, factors}) => (
    <option key={id} value={id}>{name} · {factors.length} 个</option>
  ));
}

export function JobMonitor({kind, jobs, selected, onSelect, onLibrary}) {
  const miner = kind === "miner";
  const job = jobs.find(({id}) => id === selected) ?? jobs[0];
  const elapsed = job ? Math.max(0, Math.round((job.finished ?? Date.now() / 1000) - job.started)) : 0;
  const log = job ? [...(job.progress ?? []), ...job.lines] : [];
  if (job?.output && job.status === "passed") log.push("产物目录 " + job.output);
  if (job && job.exit_code !== null) log.push("退出码 " + job.exit_code);
  const progress = {running: "任务运行中", passed: "任务已完成", failed: "任务未完成，请展开运行详情查看原因。"};
  return (
    <article className="panel section-panel research-monitor">
      <h2>{miner ? "挖掘进度" : "回测进度"}</h2>
      {job && <label className="task-picker">任务<select value={job.id} onChange={(e) => onSelect(e.target.value)}>
        {jobs.map(({id, started}) => <option key={id} value={id}>{new Date(started * 1000).toLocaleString("zh-CN")} · {id}</option>)}
      </select></label>}
      <p role="status" data-invalid={job?.status === "failed"}>{job ? progress[job.status] + " · " + elapsed + " 秒" :
        miner ? "开始挖掘后，可以在这里查看进度和结果。" : "开始回测后，可以在这里查看进度。"}</p>
      {miner && job?.status === "passed" && (
        <a className="button secondary" href="#factors" onClick={() => onLibrary(job.library)}>查看挖掘结果</a>
      )}
      {job && <details className="disclosure">
        <summary>运行详情</summary>
        <Log aria-label={miner ? "挖掘日志" : "回测日志"} value={log.join("\n") || "正在准备任务…"} />
      </details>}
    </article>
  );
}
