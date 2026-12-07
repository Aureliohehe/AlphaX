import {useLayoutEffect, useRef} from "react";

export const pages = {
  overview: "研究总览", miner: "因子挖掘", factors: "因子库", backtest: "策略回测",
  workflow: "研究工作流", results: "实验对照", runs: "运行中心", history: "运行记录",
  data: "数据管理", settings: "系统设置",
};
export const conditions = {
  demo: "离线流程演示", smoke: "核心功能诊断", preflight: "美股数据完整性检查",
  miner: "因子挖掘", backtest: "独立回测",
};
export const statusNames = {running: "运行中", stopping: "正在停止", passed: "已完成", failed: "运行失败",
  cancelled: "已停止", interrupted: "未归档终态"};
export const jobStatus = (job) => job.status === "running" && job.cancel_requested ? "stopping" : job.status;
export const grades = {strict: "通过筛选", research: "研究候选", unadmitted: "未通过筛选", unknown: "暂无评估"};

export const format = (value, digits = 2) => Number.isFinite(value) ? value.toFixed(digits) : "—";
export const pct = (value) => Number.isFinite(value) ? format(value * 100) + "%" : "—";
export const integer = (value) => Number.isFinite(value) ? value.toLocaleString("zh-CN") : "—";
export const delta = (value) => Number.isFinite(value) ? (value >= 0 ? "+" : "") + format(value * 100) : "—";

export async function request(path, options) {
  const response = await fetch(path, options);
  const payload = await response.json();
  if (!response.ok) throw new Error(payload.error ?? "本地服务请求失败。");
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

export function Missing() {
  return <p className="empty">本机暂无这项实验的结果。</p>;
}

export function Source({directory}) {
  return <p className="technical">本地产物 <code>{directory}</code></p>;
}

export function Table({headers, rows, label = headers.join("、")}) {
  return (
    <div className="table-wrap" tabIndex={0} role="region" aria-label={label}>
      <table>
        <thead><tr>{headers.map((header) => <th key={header} scope="col">{header}</th>)}</tr></thead>
        <tbody>{rows.map(([name, ...cells], index) => (
          <tr key={index}>
            <th scope="row">{name}</th>
            {cells.map((cell, column) => <td key={headers[column + 1]}>{cell}</td>)}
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
          <strong className={value.startsWith("-") || value === "—" ? undefined : tone}>{value}</strong>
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
