import {useEffect, useState} from "react";
import {request} from "./shared";
import {ExecutionTable, useExecutionHistory} from "./execution-ui";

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
  return <section id="history" data-view>
    <div className="page-heading"><div><h1>运行记录</h1><p>回看已归档的本地任务、执行日志和研究产物。</p></div>
      <a className="button secondary" href="#runs">运行中心</a></div>
    <article className="panel section-panel">
      {(jobError || history.error) && <p className="error" role="alert">{jobError || history.error}</p>}
      {history.jobs.length ? <ExecutionTable jobs={history.jobs} /> :
        <p className="empty" role="status">{history.data ? "暂无运行记录。" : "正在读取运行记录…"}</p>}
    </article>
  </section>;
}

const resources = {panel: "特征面板", calendar: "交易日历", library_root: "因子库扫描目录"};

export function DataResources() {
  const [files, setFiles] = useState(null);
  const [error, setError] = useState("");
  const [revision, setRevision] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    request("/api/data-status", {signal: controller.signal}).then((status) => {
      setFiles(status);
      setError("");
    }).catch((error) => {
      if (!controller.signal.aborted) setError(error.message);
    });
    return () => controller.abort();
  }, [revision]);

  return <section id="data" data-view>
    <div className="page-heading"><div><h1>数据管理</h1><p>检查当前研究设置引用的本机数据。</p></div>
      <a className="button secondary" href="#settings?section=data">编辑数据路径</a></div>
    <article className="panel section-panel">
      <div className="panel-head"><h2>已配置数据源</h2><button type="button" className="button secondary"
        onClick={() => { setFiles(null); setRevision((value) => value + 1); }}>重新检查</button></div>
      {error && <p className="error" role="alert">{error}</p>}
      {files ? <Table headers={["数据源", "路径", "本机状态"]} rows={Object.entries(resources).map(([key, label]) => [
        label, <code className="resource-path">{files[key].path}</code>,
        <span className="run-state" data-state={files[key].available ? "passed" : "failed"}>
          {files[key].available ? "路径可用" : "路径不可用"}</span>,
      ])} /> : !error && <p className="empty" role="status">正在检查本机路径…</p>}
      <div className="form-actions"><a className="button secondary" href="#runs?kind=preflight">打开数据预检</a>
        <p className="form-hint">预检核对交易日历、标签日期字段和配置的实验窗口。</p></div>
    </article>
  </section>;
}
