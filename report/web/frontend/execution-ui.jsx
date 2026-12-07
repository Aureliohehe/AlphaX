import {useEffect, useLayoutEffect, useRef, useState} from "react";
import {conditions, integer, jobStatus, request, statusNames, Table} from "./shared";

export const jobName = (job) => job.name || conditions[job.kind] || job.kind;
export const jobTime = (seconds) => Number.isFinite(seconds) ? new Date(seconds * 1000).toLocaleString("zh-CN", {hour12: false}) : "—";

export function jobDuration(job, now) {
  const end = job.finished ?? (job.status === "running" ? now : null);
  if (!Number.isFinite(job.started) || !Number.isFinite(end)) return "—";
  const seconds = Math.max(0, end - job.started);
  return seconds < 60 ? `${seconds.toFixed(1)} 秒` : `${Math.floor(seconds / 60)} 分 ${Math.floor(seconds % 60)} 秒`;
}

export function RunState({job}) {
  const state = jobStatus(job);
  return <span className="run-state" data-state={state}>{statusNames[state] ?? state}</span>;
}

export function useExecutionData(path, revision, interval) {
  const [result, setResult] = useState(null);
  useEffect(() => {
    if (!path) return;
    const controller = new AbortController();
    let pending = false;
    const refresh = async () => {
      if (pending) return;
      pending = true;
      try {
        const data = await request(path, {signal: controller.signal});
        if (!controller.signal.aborted) setResult({path, data});
      } catch (error) {
        if (!controller.signal.aborted) setResult((previous) => ({path, error: error.message,
          data: previous?.path === path ? previous.data : null}));
      } finally {
        pending = false;
      }
    };
    refresh();
    const timer = interval ? setInterval(() => { if (!document.hidden) refresh(); }, interval) : null;
    return () => { controller.abort(); clearInterval(timer); };
  }, [path, revision, interval]);
  return path && result?.path === path ? result : null;
}

export function useExecutionHistory(jobs, active = true) {
  const revision = jobs.map(({id, status}) => `${id}:${status}`).join(",");
  const result = useExecutionData(active ? "/api/jobs/history" : null, revision);
  const merged = new Map((result?.data ?? []).map((job) => [job.id, job]));
  for (const job of jobs) merged.set(job.id, job);
  return {...result, jobs: [...merged.values()].sort((a, b) => (b.started ?? b.finished ?? 0) - (a.started ?? a.finished ?? 0))};
}

export function ExecutionTable({jobs, label = "运行记录"}) {
  return <Table label={label} numeric={[2]} className="execution-table" headers={["任务", "状态", "耗时", "启动时间", "查看"]}
    rows={jobs.map((job) => [jobName(job), <RunState job={job} />, jobDuration(job), jobTime(job.started),
      <div className="row-actions">
        <a className="text-link" href={`#runs?job=${encodeURIComponent(job.id)}`} aria-label={`查看 ${jobName(job)} 日志`}>日志</a>
        {job.kind === "backtest" && job.status === "passed" && <a className="text-link" href={`#backtest?run=${job.id}`}>结果</a>}
        {job.kind === "miner" && job.status === "passed" && <a className="text-link" href={`#miner?run=${job.id}`}>结果</a>}
      </div>])} />;
}

export function CopyButton({value, children}) {
  const [feedback, setFeedback] = useState("");
  const [manual, setManual] = useState(null);
  const output = useRef(null);
  const button = useRef(null);
  useLayoutEffect(() => {
    if (manual === null) return;
    output.current.focus();
    output.current.select();
  }, [manual]);

  async function copy() {
    try {
      await navigator.clipboard.writeText(value);
      setManual(null);
      setFeedback("已复制");
    } catch {
      setManual({text: value});
      setFeedback("已选中文本，请使用系统复制快捷键");
    }
  }
  return <><button ref={button} className="button secondary" type="button" disabled={!value} onClick={copy}>{children}</button>
    <span className="execution-feedback" role="status">{feedback}</span>
    {manual && <textarea className="execution-copy-fallback" aria-label="待复制内容" value={manual.text} ref={output} readOnly
      onKeyDown={(event) => {
        if (event.key !== "Escape") return;
        event.preventDefault();
        event.stopPropagation();
        setManual(null);
        setFeedback("");
        button.current.focus();
      }} />}</>;
}

const levels = ["ERROR", "WARN", "INFO", "DEBUG", "OUTPUT"];
const consoleTime = (value) => Number.isFinite(value)
  ? new Date(value * 1000).toLocaleTimeString("zh-CN", {hour12: false}) : "—";

export function Console({active, job, loading}) {
  const [query, setQuery] = useState("");
  const [search, setSearch] = useState("");
  const [level, setLevel] = useState("");
  const [follow, setFollow] = useState(true);
  const [expand, setExpand] = useState(false);
  const dialog = useRef(null);
  const viewport = useRef(null);
  const last = useRef(null);
  const expandButton = useRef(null);
  useEffect(() => {
    const timer = setTimeout(() => setSearch(query.trim()), 200);
    return () => clearTimeout(timer);
  }, [query]);
  const records = job?.records?.length ? job.records : (job?.lines ?? []).map((message) => ({message, level: "OUTPUT"}));
  const filters = job && (search || level)
    ? "/api/jobs/log-query?" + new URLSearchParams({id: job.id, q: search, level}) : null;
  const filtered = useExecutionData(filters, job?.log_count);
  const visible = filters ? filtered?.data?.records ?? [] : records;
  const total = filtered?.data?.total ?? job?.log_count ?? records.length;
  const matched = filtered?.data?.matched ?? visible.length;
  const display = (job?.command ? `$ ${job.command}\n` : "") +
    visible.map(({time, level, message}) => `${consoleTime(time)} ${level} ${message}`).join("\n");
  const tailKey = visible.at(-1)?.time ?? visible.at(-1)?.message;

  useLayoutEffect(() => {
    if (!active) {
      if (dialog.current.open) dialog.current.close();
      if (expand) setExpand(false);
      return;
    }
    if (expand && !dialog.current.open) dialog.current.showModal();
    if (follow) {
      const box = expand ? last.current : viewport.current;
      if (box) box.scrollTop = box.scrollHeight;
    }
  }, [active, expand, follow, tailKey, search, level, visible.length]);

  function close() {
    dialog.current.close();
    setExpand(false);
    expandButton.current.focus();
  }

  function terminal(ref) {
    return <div className="execution-terminal" tabIndex={0} ref={ref} role="region" aria-label="执行日志内容">
      {job?.command && <p className="terminal-command">$ {job.command}</p>}
      {visible.map(({time, level, message}, index) => <div className="terminal-line" key={`${time ?? "legacy"}-${index}`}>
        <span>{consoleTime(time)}</span><b data-level={level}>{level}</b><span>{message || "\u00a0"}</span>
      </div>)}
      {!visible.length && <p className="terminal-empty">{filtered?.error || (loading || filters && !filtered ? "正在读取日志…" :
        filters ? "没有匹配的日志。可调整筛选条件。" : job?.status === "running" ? "等待进程输出…" : job ? "此任务暂无可读日志。" : "等待任务启动")}</p>}
    </div>;
  }

  function controls() {
    return <>
      <div className="execution-log-tools">
        <label>搜索日志<input type="search" maxLength={500} value={query} onChange={(event) => setQuery(event.target.value)} placeholder="搜索任务输出" /></label>
        <label>日志级别<select value={level} onChange={(event) => setLevel(event.target.value)}>
          <option value="">全部级别</option>{levels.map((value) => <option key={value}>{value}</option>)}
        </select></label>
      </div>
      <div className="execution-log-actions">
        <label><input type="checkbox" checked={follow} onChange={(event) => setFollow(event.target.checked)} /> 自动滚动</label>
        <CopyButton key={filters || "all"} value={job && (job.command || visible.length) ? display : ""}>复制可见日志</CopyButton>
        {job && (job.download || records.length > 0) && <a className="button secondary"
          href={`/api/jobs/log?id=${encodeURIComponent(job.id)}`} download>下载{job.download ? "完整" : "已归档"}日志</a>}
      </div>
    </>;
  }

  return <>
    {!expand && controls()}
    {!expand && terminal(viewport)}
    <div className="execution-log-footer">
      <span>{integer(visible.length)} 条显示{filters ? ` · ${integer(matched)} 条匹配` : ""} · 共 {integer(total)} 条
        {matched > visible.length || !filters && total > visible.length ? "，较早日志见下载文件" : ""}</span>
      <button type="button" className="button secondary" ref={expandButton} onClick={() => setExpand(true)}>全屏日志</button>
    </div>
    <dialog className="execution-dialog" aria-label="全屏执行日志" ref={dialog} onCancel={(event) => { event.preventDefault(); close(); }}>
      {expand && <><div className="panel-head"><h2>执行日志</h2><button className="button secondary" type="button" onClick={close}>退出全屏</button></div>
        {controls()}{terminal(last)}</>}
    </dialog>
  </>;
}
