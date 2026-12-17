import {useEffect, useLayoutEffect, useRef, useState} from "react";
import {paths, recipes} from "./recipes";
import {conditions, format, integer, jobStatus, PageHeading, PageState, postJson, statusNames} from "./shared";
import {Console, CopyButton, ExecutionTable, jobDuration, jobName, jobTime, RunState,
  useExecutionData, useExecutionHistory} from "./execution-ui";

const launchers = [
  ["demo", "使用示例数据运行因子筛选与历史交易模拟。", "内置示例数据", "研究报告、模拟产物和执行日志"],
  ["smoke", "运行流水线集成测试，检查执行、中断和恢复行为。", "核心 Python 依赖与 make", "集成测试结果和执行日志"],
  ["preflight", "校验特征面板、交易日历、显式标签日期及实验窗口。", "已配置特征面板与交易日历", "预检计划、异常原因和执行日志"],
];

const minerStages = {prepare: "准备数据", generate: "候选生成与搜索", evaluate: "候选评估", publish: "归档因子结果"};
const pipelineStages = {prepare: "准备流水线", admission: "滚动准入", selection: "策略选择", holdout: "留出回测", report: "生成报告"};

function phase(job) {
  if (job.status === "running" && job.cancel_requested) return "等待进程退出";
  if (job.status === "interrupted") return "服务未记录终态";
  if (job.status !== "running") return statusNames[job.status] ?? job.status;
  if (!job.pid) return "正在启动进程";
  if (job.kind === "miner") return minerStages[job.miner_progress?.phase];
  if (job.kind === "backtest") return pipelineStages[job.backtest_progress?.phase];
  if (job.kind === "demo") return pipelineStages[job.demo_progress];
  if (job.kind === "pair-evaluation") return "计算同样本因子指标";
  return job.kind === "smoke" ? "执行集成诊断" : "检查本地数据与配置";
}

function RuntimeStrip({running, jobError, health, launcherInfo}) {
  return <dl className="execution-strip">
    <div><dt>执行引擎</dt><dd><i data-active={Boolean(running)} aria-hidden="true" />{jobError ? "连接中断" :
      running ? running.cancel_requested ? "正在停止" : "正在执行" : launcherInfo ? "空闲" : "正在连接"}</dd></div>
    <div><dt>并发占用</dt><dd>{jobError ? "—" : `${running ? 1 : 0} / ${launcherInfo?.limit ?? 1}`}</dd></div>
    <div><dt>最近核心诊断</dt><dd>{health ? statusNames[health.status] : "未检查"}</dd>
      {health && <dd className="metric-context">{jobTime(health.finished ?? health.started)}</dd>}</div>
    <div><dt>执行环境</dt><dd>{launcherInfo?.platform?.startsWith("linux") ? "本地 Linux · Python" : "本地 Python"}</dd></div>
  </dl>;
}

function CommandLine({info, infoError, kind}) {
  const [recipe, setRecipe] = useState("miner");
  const task = info?.tasks?.[kind];
  return <details className="disclosure execution-cli">
    <summary>命令行运行（CLI）</summary>
    {task ? <>
      <p>在工作区根目录的 Shell 中运行。当前任务无需 API 密钥。</p>
      <p className="technical">执行目录 <code>{info.cwd}</code></p>
      {task.output && <p className="technical">演示输出 <code>{task.output}</code>，目录须为新目录。</p>}
      <pre tabIndex={0}>{task.command}</pre>
      <CopyButton key={kind} value={task.command}>复制命令</CopyButton>
    </> : <p role="status">{infoError || "正在读取运行命令。"}</p>}
    <details className="disclosure">
      <summary>研究任务命令示例</summary>
      <label>研究命令<select value={recipe} onChange={(event) => setRecipe(event.target.value)}>
        <option value="miner">DeepSeek 因子挖掘</option><option value="paired">周频 XGBoost 配对</option>
        <option value="feedback">导入 XGBoost 反馈</option>
      </select></label>
      <p>{recipes[recipe].hint}</p>
      <pre tabIndex={0}>{[...paths, "", ...recipes[recipe].lines].join("\n")}</pre>
      <CopyButton key={recipe} value={[...paths, "", ...recipes[recipe].lines].join("\n")}>复制研究命令</CopyButton>
    </details>
  </details>;
}

function Launcher({kind, setKind, info, infoError, busy, submit, error}) {
  const preflight = info?.preflight;
  const missingData = kind === "preflight" && preflight && (!preflight.panel.available || !preflight.calendar.available);
  const launch = launchers.find(([key]) => key === kind);
  return <article className="panel section-panel execution-launcher">
    <div className="panel-head"><div><h2>任务启动器</h2><p>本地串行执行 · 无需联网</p></div></div>
    <form onSubmit={submit}>
      <fieldset><legend>选择执行任务</legend>
        {launchers.map(([key, description, requirement]) => <label className="option execution-option" key={key}>
          <input type="radio" name="kind" value={key} checked={key === kind} onChange={() => setKind(key)} />
          <span><b>{conditions[key]}</b><small>{description}</small><small className="execution-requirement">{requirement} · 无需密钥</small></span>
        </label>)}
      </fieldset>
      <p className="execution-output"><strong>预计输出</strong> <span>{launch[3]}</span></p>
      {missingData && <p className="execution-prereq">配置的面板或日历路径不可用。<a className="text-link" href="#data">检查数据路径</a></p>}
      {kind === "preflight" && !missingData && !preflight && <p className="execution-prereq">{infoError || "正在核对数据路径…"}</p>}
      <button type="submit" className="button primary" disabled={busy || Boolean(missingData) || kind === "preflight" && !preflight}>启动任务</button>
      {busy && <p className="form-hint">执行槽位已占用，任务退出后可再次启动。</p>}
      {error && <p className="error" role="alert">{error}</p>}
    </form>
    <CommandLine info={info} infoError={infoError} kind={kind} />
  </article>;
}

function RunFacts({job, now, confirm, setConfirm, stop, stopping}) {
  const confirmationOpen = confirm === job.id && !stopping && !job.cancel_requested && job.status === "running";
  const container = useRef(null);
  const stopControl = useRef(null);
  const keepRunning = useRef(null);
  const restoreFocus = useRef(false);
  useLayoutEffect(() => {
    if (!restoreFocus.current) return;
    const target = confirmationOpen ? keepRunning.current :
      stopControl.current && !stopControl.current.disabled ? stopControl.current : container.current;
    target?.focus();
    restoreFocus.current = false;
  }, [confirmationOpen]);

  function changeConfirmation(id) {
    restoreFocus.current = true;
    setConfirm(id);
  }

  return <div className="execution-current" ref={container} tabIndex={-1}>
    <div className="panel-head"><div><h3>{jobName(job)}</h3><p>任务 ID <code>{job.id}</code></p></div><RunState job={job} /></div>
    <dl className="execution-facts">
      <div><dt>当前阶段</dt><dd>{phase(job) ?? "等待执行阶段"}</dd></div>
      <div><dt>耗时</dt><dd>{jobDuration(job, now)}</dd></div>
      <div><dt>{job.status === "running" ? "进程号" : "退出码"}</dt><dd>{job.status === "running" ? job.pid ?? "—" : job.exit_code ?? "—"}</dd></div>
      <div><dt>错误日志</dt><dd>{integer(job.error_count)}</dd></div>
    </dl>
    {job.status === "running" && <div className="execution-stop" onKeyDown={(event) => {
      if (event.key === "Escape" && confirmationOpen) {
        event.preventDefault();
        changeConfirmation(null);
      }
    }}>
      {confirmationOpen ? <>
        <p>确认停止此任务？已生成的日志和产物会保留。</p>
        <button className="button secondary" type="button" onClick={() => { restoreFocus.current = true; stop(job.id); }}>确认停止</button>
        <button className="button secondary" type="button" ref={keepRunning} onClick={() => changeConfirmation(null)}>继续运行</button>
      </> : <button className="button secondary" type="button" ref={stopControl} disabled={stopping || job.cancel_requested}
        onClick={() => changeConfirmation(job.id)}>
        {stopping || job.cancel_requested ? "正在停止…" : "停止任务"}</button>}
    </div>}
  </div>;
}

const gib = (value) => `${format(value / 2 ** 30, 1)} GiB`;
function resourceText(value) {
  return value ? `${gib(value.used)} / ${gib(value.total)}` : "本机未提供";
}

function Resources({system}) {
  return <section className="panel section-panel execution-resources">
    <div className="panel-head"><div><h2>本地运行环境</h2><p>{system?.data ? `系统采样 · 工作区所在磁盘 · ${jobTime(system.data.sampled_at)}` : system?.error || "等待系统采样"}</p></div></div>
    <dl className="execution-facts">
      <div><dt>CPU 使用率</dt><dd>{Number.isFinite(system?.data?.cpu) ? `${format(system.data.cpu * 100, 1)}%` : "等待有效采样"}</dd></div>
      <div><dt>内存占用</dt><dd>{system?.data ? resourceText(system.data.memory) : "—"}</dd></div>
      <div><dt>磁盘占用</dt><dd>{system?.data ? resourceText(system.data.disk) : "—"}</dd></div>
    </dl>
  </section>;
}

export default function Runs({active, jobs, selected, select, refresh, busy, launch, jobError, requestedJob, defaultKind}) {
  const [choice, setChoice] = useState(null);
  const [error, setError] = useState("");
  const [confirm, setConfirm] = useState(null);
  const [stopRequested, setStopRequested] = useState(null);
  const [stopError, setStopError] = useState(null);
  const [now, setNow] = useState(() => Date.now() / 1000);
  useEffect(() => {
    if (!active) return;
    const timer = setInterval(() => setNow(Date.now() / 1000), 1000);
    return () => clearInterval(timer);
  }, [active]);

  const kind = choice?.defaultKind === defaultKind ? choice.kind : defaultKind;
  const history = useExecutionHistory(jobs, active);
  const system = useExecutionData(active ? "/api/execution/system" : null, null, 5000);
  const info = useExecutionData(active ? "/api/execution/launchers" : null, null, 10000);
  const running = jobs.find(({status}) => status === "running");
  const health = history.jobs.find(({kind, status}) => kind === "smoke" && status !== "running" && status !== "interrupted");
  const jobId = requestedJob ?? running?.id ?? selected.runs ?? history.jobs[0]?.id;
  const cached = history.jobs.find(({id}) => id === jobId);
  const job = useExecutionData(active && jobId ? `/api/jobs/detail?id=${encodeURIComponent(jobId)}` : null,
    `${cached?.status}:${cached?.log_count}:${cached?.cancel_requested}`, cached?.status === "running" ? 1100 : null);
  const current = job?.data && cached ? {...cached, ...job.data,
    status: cached.status === "running" ? job.data.status : cached.status,
    cancel_requested: cached.cancel_requested || job.data.cancel_requested} : job?.data ?? cached;
  const recent = history.jobs.filter(({status}) => status !== "running").slice(0, 5);
  const diagnostic = current?.status === "failed" && current.records?.findLast(({level, message}) =>
    level === "ERROR" && !message.startsWith("进程退出（退出码"));

  async function submit(event) {
    event.preventDefault();
    setError("");
    try {
      const id = await launch("runs", {kind});
      if (id) location.hash = `runs?job=${id}&kind=${kind}`;
    } catch (error) {
      setError(error.message);
    }
  }

  async function stop(id) {
    setConfirm(null);
    setStopRequested(id);
    setStopError(null);
    try {
      await postJson("/api/jobs/cancel", {id});
      await refresh();
    } catch (error) {
      setStopError({id, message: error.message});
    } finally {
      setStopRequested(null);
    }
  }

  return <section id="runs" data-view>
    <PageHeading title="运行中心" description="启动本地任务，监控执行进程并排查异常。">
      <a className="button secondary" href="#history">运行记录</a></PageHeading>
    <RuntimeStrip running={running} jobError={jobError} health={health} launcherInfo={info?.data} />
    <div className="runs-grid">
      <Launcher kind={kind} setKind={(kind) => {setChoice({defaultKind, kind}); setError("");}}
        busy={busy} info={info?.data} infoError={info?.error} submit={submit} error={error} />
      <article className="panel section-panel jobs-panel">
        <div className="panel-head"><div><h2>实时执行日志</h2><p role="status">{jobError ||
          (current ? statusNames[jobStatus(current)] : jobId ? "正在读取任务记录" : "等待任务启动")}</p></div>
          {running && running.id !== jobId && <a className="button secondary" href={`#runs?job=${running.id}`}>查看运行中任务</a>}</div>
        {history.jobs.length > 0 && <label className="execution-picker">查看任务<select value={current?.id ?? ""}
          onChange={(event) => {
            select("runs", event.target.value);
            location.hash = `runs?job=${event.target.value}&kind=${kind}`;
          }}>
          {!current && <option value="">选择任务记录</option>}
          {current && !cached && <option value={current.id}>{jobName(current)} · {jobTime(current.started)}</option>}
          {history.jobs.map((job) => <option key={job.id} value={job.id}>{jobName(job)} · {jobTime(job.started)}</option>)}
        </select></label>}
        {current && <RunFacts job={current} now={now} confirm={confirm} setConfirm={setConfirm} stop={stop} stopping={stopRequested === current.id} />}
        {diagnostic && <p className="note error execution-diagnostic">异常输出 · {diagnostic.message}</p>}
        {(job?.error || (stopError?.id === current?.id && stopError?.message) || current?.archive_error) &&
          <p className="error" role="alert">{job?.error || stopError?.message || current.archive_error}</p>}
        <Console key={jobId || "idle"} active={active} job={current} loading={Boolean(jobId && !job && !current)} />
        {current?.output && <p className="technical">{current.output_available || current.status === "passed" ? "产物目录" : "计划产物目录"} <code>{current.output}</code></p>}
      </article>
    </div>
    <Resources system={system} />
    <section className="panel section-panel execution-recent">
      <div className="panel-head"><h2>最近运行</h2><a className="text-link" href="#history">查看全部记录</a></div>
      {history.error && <p role="status" className="error">{history.error}</p>}
      {recent.length ? <ExecutionTable jobs={recent} label="最近运行" /> :
        !history.error && <PageState kind={history.data ? "empty" : "loading"}
          title={history.data ? "暂无已结束的任务" : "正在读取最近运行记录…"}
          description={history.data ? "任务退出后，完整日志和运行结果将出现在这里。" : undefined} />}
    </section>
  </section>;
}
