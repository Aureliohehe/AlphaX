import {useEffect, useState} from "react";
import {format, integer, PageHeading, PageState, Pagination, request, statusNames, Table} from "./shared";
import {ExecutionTable, jobName, jobTime, useExecutionHistory} from "./execution-ui";

export function useBacktestIds(completedId) {
  const [state, setState] = useState({ids: [], loading: true, error: ""});
  useEffect(() => {
    const controller = new AbortController();
    request("/api/backtests", {signal: controller.signal}).then((ids) => {
      setState({ids, loading: false, error: ""});
    }).catch((error) => {
      if (!controller.signal.aborted) setState({ids: [], loading: false, error: error.message});
    });
    return () => controller.abort();
  }, [completedId]);
  return state;
}

export function RunHistory({jobs, jobError}) {
  const history = useExecutionHistory(jobs);
  const [query, setQuery] = useState("");
  const [status, setStatus] = useState("");
  const [page, setPage] = useState(0);
  const pageSize = 25;
  const term = query.trim().toLocaleLowerCase();
  const matches = history.jobs.filter((job) => (!status || job.status === status) &&
    [jobName(job), job.id, job.output].join(" ").toLocaleLowerCase().includes(term));
  const pages = Math.max(1, Math.ceil(matches.length / pageSize));
  const current = Math.min(page, pages - 1);
  return <section id="history" data-view>
    <PageHeading title="运行记录" description="查找本地任务的执行日志、结果与产物目录。">
      <a className="button secondary" href="#runs">运行中心</a></PageHeading>
    <article className="panel section-panel">
      {(jobError || history.error) && <PageState kind="error" title="部分运行记录不可用" description={jobError || history.error} />}
      {history.jobs.length > 0 && <>
        <div className="form-grid archive-filter">
          <label>搜索任务<input type="search" value={query} placeholder="名称、任务 ID 或产物目录"
            onChange={(event) => {setQuery(event.target.value);setPage(0);}} /></label>
          <label>任务状态<select value={status} onChange={(event) => {setStatus(event.target.value);setPage(0);}}>
            <option value="">全部状态</option>{Object.entries(statusNames).filter(([key]) => key !== "stopping").map(([key, label]) =>
              <option key={key} value={key}>{label}</option>)}</select></label>
        </div>
        <p className="table-count" role="status">{integer(matches.length)} 条运行记录</p>
        {matches.length ? <ExecutionTable jobs={matches.slice(current * pageSize, (current + 1) * pageSize)} /> :
          <PageState title="没有匹配的任务" description="可按任务名称、编号或产物目录重新搜索。">
            <button type="button" className="button secondary" onClick={() => {setQuery("");setStatus("");setPage(0);}}>清除筛选</button>
          </PageState>}
        <Pagination page={current} count={pages} onChange={setPage} label="运行记录分页" />
      </>}
      {!history.jobs.length && !history.error && (history.data ?
        <PageState title="暂无本地运行记录" description="通过运行中心启动任务后，日志和执行结果会归档在这里。">
          <a className="button secondary" href="#runs">打开运行中心</a>
        </PageState> : <PageState kind="loading" title="正在读取运行记录…" />)}
    </article>
  </section>;
}

const resources = {panel: "特征面板", calendar: "交易日历", library_root: "因子库扫描目录"};

export function DataResources() {
  const [files, setFiles] = useState(null);
  const [error, setError] = useState("");
  const [revision, setRevision] = useState(0);
  const [checked, setChecked] = useState(null);
  const [loading, setLoading] = useState(true);
  useEffect(() => {
    const controller = new AbortController();
    request("/api/data-status", {signal: controller.signal}).then((status) => {
      setFiles(status);
      setError("");
      setChecked(Date.now() / 1000);
    }).catch((error) => {
      if (!controller.signal.aborted) setError(error.message);
    }).finally(() => { if (!controller.signal.aborted) setLoading(false); });
    return () => controller.abort();
  }, [revision]);

  return <section id="data" data-view>
    <PageHeading title="数据管理" description="核对本地研究数据的来源、覆盖和可用状态。">
      <a className="button secondary" href="#settings?section=data">编辑数据路径</a></PageHeading>
    <article className="panel section-panel">
      <div className="panel-head"><div><h2>已配置数据源</h2><p role="status">{loading ? "正在检查本机路径…" :
        checked ? `最近一次成功检查 ${jobTime(checked)}` : "等待路径检查"}</p></div>
        <button type="button" className="button secondary" disabled={loading}
          onClick={() => {setLoading(true);setError("");setRevision((value) => value + 1);}}>重新检查</button></div>
      {error && <PageState kind="error" title="路径检查失败" description={error} />}
      {files ? <Table className="data-table" numeric={[3]} headers={["数据源", "路径", "本机状态", "文件大小", "最近修改"]} rows={Object.entries(resources).map(([key, label]) => [
        label, <code className="resource-path">{files[key].path}</code>,
        <span className="run-state" data-state={files[key].available ? "passed" : "failed"}>
          {files[key].available ? "路径可用" : "路径不可用"}</span>,
        Number.isFinite(files[key].bytes) ? `${format(files[key].bytes / 2 ** 20, 1)} MiB` : "—",
        jobTime(files[key].modified),
      ])} /> : !error && <PageState kind="loading" title="正在读取配置的数据源…" />}
      {files?.calendar?.coverage && <p className="form-hint">交易日历覆盖 {files.calendar.coverage.start} 至 {files.calendar.coverage.end}
        {" · "}{integer(files.calendar.coverage.sessions)} 个交易日。特征面板覆盖及标签质量由数据预检核对。</p>}
      <div className="form-actions"><a className="button secondary" href="#runs?kind=preflight">打开数据预检</a>
        <p className="form-hint">预检核对交易日历、标签日期字段和配置的实验窗口。</p></div>
    </article>
  </section>;
}
