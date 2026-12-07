import {useEffect, useRef, useState} from "react";
import MinerResults from "./miner-results";
import {topicBrief, topics} from "./miner-topics";
import {integer, jobStatus, Log, PageHeading, PageState, postJson, request, ResearchStages, statusNames} from "./shared";

const draftKey = "alphax-miner-draft";
const stages = [
  ["prepare", "准备研究数据", "读取特征面板、交易日历和已兑现的收益标签。"],
  ["generate", "生成候选因子", "Agent 根据假设和可用字段提出表达式。"],
  ["evaluate", "评估与准入", "计算两种预测周期的指标并执行严格筛选。"],
  ["publish", "保存研究产物", "归档候选统计、因子库和运行记录。"],
];
const advanced = [
  ["admission_sessions", "准入交易日", 6, 5000],
  ["min_train_sessions", "最低训练交易日", 6, 5000],
  ["agents", "Agent 数量", 1, 12],
  ["candidates", "每轮候选上限", 1, 100],
  ["rounds", "搜索轮数", 1, 10],
];
const allowed = ["train_start", "initial_as_of", ...advanced.map(([key]) => key)];

function getDraft() {
  try {
    const saved = JSON.parse(localStorage.getItem(draftKey));
    const selected = Object.hasOwn(topics, saved?.topic) || saved?.topic === "custom" ? saved.topic : "momentum";
    return {topic: selected, brief: typeof saved?.brief === "string" ? saved.brief.slice(0, 4000) : "",
      controls: Object.fromEntries(allowed.filter((key) => Object.hasOwn(saved?.controls ?? {}, key)).map((key) => [key, saved.controls[key]]))};
  } catch {
    return {topic: "momentum", brief: "", controls: {}};
  }
}

function useRequest(path, revision) {
  const [state, setState] = useState(null);
  useEffect(() => {
    if (!path) return;
    const controller = new AbortController();
    request(path, {signal: controller.signal}).then((data) => setState({path, data})).catch((error) => {
      if (!controller.signal.aborted) setState({path, error: error.message});
    });
    return () => controller.abort();
  }, [path, revision]);
  return path && state?.path === path ? state : null;
}

function usePlan(settings, controls, enabled) {
  const [state, setState] = useState(null);
  const key = JSON.stringify(controls);
  useEffect(() => {
    if (!settings || !enabled) return;
    const controller = new AbortController();
    const timer = setTimeout(() => {
      postJson("/api/miner-plan", {controls: JSON.parse(key)}, {signal: controller.signal}).then((data) => {
        setState({settings, key, data});
      }).catch((error) => {
        if (!controller.signal.aborted) setState({settings, key, error: error.message});
      });
    }, 220);
    return () => { clearTimeout(timer); controller.abort(); };
  }, [settings, key, enabled]);
  return state?.settings === settings && state.key === key ? state : null;
}

function StageList({job}) {
  const progress = job?.miner_progress;
  return <ResearchStages stages={stages} phase={progress?.phase} status={job?.status} stopping={job?.cancel_requested}
    detail={(phase, state) => phase === "evaluate" && state === "running" && Number.isInteger(progress?.total) &&
      <div className="miner-progress"><progress aria-label="已评估候选" value={progress.evaluated} max={Math.max(1, progress.total)} />
        <span>{progress.evaluated} / {progress.total} 个候选</span></div>} />;
}

function PlanFacts({plan, fallback}) {
  const dates = plan ? [["训练窗口", plan.train], ["准入窗口", plan.validation]] : [];
  return <dl className="miner-plan-facts">
    {dates.map(([title, days]) => <div key={title}><dt>{title}</dt><dd>{days.join(" 至 ")}</dd></div>)}
    <div><dt>预测周期</dt><dd>1 / 5 个交易日</dd></div>
    <div><dt>行情频率</dt><dd>日频特征面板</dd></div>
    {plan && <div><dt>候选预算</dt><dd>{plan.candidate_budget} 个提案槽位</dd></div>}
    <div><dt>模型</dt><dd>{plan?.model ?? fallback?.model ?? "—"}</dd></div>
  </dl>;
}

function PlanConfiguration({settings, preview, controls, update, reset}) {
  const values = settings?.values;
  const plan = preview?.data;
  return <div className="miner-panel miner-config">
    <div className="panel-head"><div><h2>研究配置</h2><p>核对本次使用的样本与标签。</p></div>
      <a className="text-link" href="#data">核对数据源</a></div>
    <div className="miner-source"><span>股票池随面板定义</span>
      <code title={values?.panel}>{values?.panel ?? "正在读取特征面板设置…"}</code></div>
    <div className="miner-basic">
      <label>训练起始日<input type="date" value={controls.train_start ?? values?.train_start ?? ""} required
        onChange={(event) => update("train_start", event.target.value)} /></label>
      <label>首次准入截点<input type="date" value={controls.initial_as_of ?? values?.initial_as_of ?? ""} required
        onChange={(event) => update("initial_as_of", event.target.value)} /></label>
    </div>
    {preview?.error && <p className="form-error" role="alert">{preview.error}</p>}
    {settings && !preview && <p className="form-hint" role="status">正在核对交易日历…</p>}
    <PlanFacts plan={plan} fallback={values} />
    <details className="disclosure miner-advanced">
      <summary>高级研究配置</summary>
      <div className="miner-basic">{advanced.map(([key, title, min, max]) =>
        <label key={key}>{title}<input type="number" min={min} max={max} value={controls[key] ?? values?.[key] ?? ""}
          required onChange={(event) => update(key, Number(event.target.value))} /></label>)}</div>
      <button type="button" className="button secondary" onClick={reset}>恢复系统默认</button>
    </details>
    <p className="form-hint">股票池和行情来自当前面板。样本外窗口由后续的策略回测独立配置。</p>
  </div>;
}

function CandidatePreview({topic, fields}) {
  return <article className="panel miner-panel miner-preview">
    <div className="panel-head"><div><h2>候选因子预览</h2><p>{topic ? "由假设关联到本项目的可用表达式字段。" : "自定义假设将由 Agent 结合实际面板字段转化为候选表达式。"}</p></div></div>
    {topic && <div className="miner-preview-grid">{topic.factors.map(([name, field, formula, description]) =>
      <div key={field} className="miner-factor-preview">
        <div className="panel-head"><h3>{name}</h3>{fields && <span className="run-state" data-state={fields.includes(field) ? "passed" : "failed"}>
          {fields.includes(field) ? "面板包含" : "面板缺少"}</span>}</div>
        <code className="miner-expression">{formula}</code><code className="miner-feature">{field}</code><p>{description}</p>
      </div>)}</div>}
  </article>;
}

function RunPanel({job, study, error, restore}) {
  const [cancelError, setCancelError] = useState("");
  const [waiting, setWaiting] = useState(false);
  const running = job?.status === "running";
  const lines = job?.lines ?? [];
  const latest = [...lines].reverse().find((line) => line.trim());
  async function cancel() {
    setWaiting(true);
    setCancelError("");
    try {
      await postJson("/api/miner-cancel", {id: job.id});
    } catch (failure) {
      setCancelError(failure.message);
      setWaiting(false);
    }
  }

  return <>
    <div className="miner-split miner-run">
      <article className="panel miner-panel">
        <div className="panel-head"><div><h2>研究执行流程</h2><p>{job ? `任务 ${job.id}` : "正在读取研究记录…"}</p></div>
          {job && <span className="run-state" role="status" data-state={jobStatus(job)}>{statusNames[jobStatus(job)]}</span>}</div>
        {error && <p className="form-error" role="alert">{error}</p>}
        {job && <StageList job={job} />}
        {job?.status === "failed" && <p className="note warning">退出码 {job.exit_code ?? "—"}{latest ? " · " + latest : ""}</p>}
        <div className="miner-actions">
          {running && <button className="button secondary" type="button" disabled={waiting || job.cancel_requested}
            onClick={cancel}>{waiting || job.cancel_requested ? "正在停止…" : "停止任务"}</button>}
          {study && !running && <button type="button" className="button secondary" onClick={restore}>
            {job?.status === "failed" || job?.status === "cancelled" ? "使用原配置重试" : "基于此研究新建"}</button>}
        </div>
        {cancelError && <p className="form-error" role="alert">{cancelError}</p>}
      </article>
      <article className="panel miner-panel miner-run-context">
        <h2>本次研究</h2>
        {study ? <><p className="miner-run-brief">{study.brief}</p><PlanFacts plan={study.plan} />
          <p className="form-hint miner-path" title={study.plan.panel}>{study.plan.panel}</p></> :
          <p className="empty">{error ? "研究配置不可用。" : "正在读取研究配置…"}</p>}
      </article>
    </div>
    {job && <details className="panel miner-panel disclosure miner-log" open={running || job.status === "failed" ? true : undefined}>
      <summary>运行日志</summary><Log value={lines.join("\n") || "等待进程输出。"} aria-label="挖掘运行日志" />
    </details>}
  </>;
}

const showJob = (id) => { location.hash = id ? "miner?run=" + encodeURIComponent(id) : "miner"; };

export default function Miner({active, jobs, jobError, launch, busy, settings, settingsError, onLibrary, requestedJob}) {
  const [draft, setDraft] = useState(getDraft);
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [historyOpen, setHistoryOpen] = useState(false);
  const customField = useRef(null);
  const topic = topics[draft.topic];
  const brief = topic ? topicBrief(topic) : draft.brief.trim();
  const runId = requestedJob;
  const minerJobs = jobs.filter(({kind}) => kind === "miner");
  const live = minerJobs.find(({id}) => id === runId);
  const runningJob = minerJobs.find(({status}) => status === "running");
  const latestEnd = minerJobs.find(({status}) => status !== "running")?.id;
  const history = useRequest(active ? "/api/miner-history" : null, latestEnd);
  const study = useRequest(active && runId ? `/api/miner-study?id=${encodeURIComponent(runId)}` : null, live?.status);
  const archived = new Map((history?.data ?? []).map((job) => [job.id, job]));
  for (const job of minerJobs) archived.set(job.id, job);
  const entries = [...archived.values()].sort((a, b) => (b.started ?? b.finished ?? 0) - (a.started ?? a.finished ?? 0));
  const job = live ?? study?.data?.job;
  const preview = usePlan(settings, draft.controls, active && !runId);

  function selectTopic(id, keepCurrent = false) {
    setDraft((current) => ({...current, topic: id, brief: keepCurrent ? brief : current.brief}));
    setError("");
    setNotice("");
    if (id === "custom") requestAnimationFrame(() => customField.current?.focus());
  }

  function update(key, value) {
    setDraft((current) => ({...current, controls: {...current.controls, [key]: value}}));
    setError("");
    setNotice("");
  }

  function save() {
    try {
      localStorage.setItem(draftKey, JSON.stringify(draft));
      setNotice("本浏览器已保存研究配置");
    } catch {
      setNotice("无法保存到本浏览器");
    }
  }

  function restore() {
    const saved = study?.data;
    if (!saved) return;
    setDraft({topic: "custom", brief: saved.brief, controls: saved.plan.controls});
    setNotice("已加载该任务的假设和参数");
    setError("");
    showJob(null);
  }

  async function submit(event) {
    event.preventDefault();
    if (!brief || busy || submitting || !settings?.has_key || !settings.has_langgraph || !preview?.data) return;
    setError("");
    setSubmitting(true);
    try {
      const id = await launch("miner", {kind: "miner", brief, controls: draft.controls});
      if (id) showJob(id);
    } catch (failure) {
      setError(failure.message);
    } finally {
      setSubmitting(false);
    }
  }

  const runPanel = runId && <RunPanel key={runId} job={job} study={study?.data?.plan ? study.data : null}
    error={study?.error || jobError} restore={restore} />;
  const completed = job?.status === "passed";

  return <section id="miner" data-view>
    <PageHeading title="因子挖掘" description="从研究假设出发，生成并评估可验证的因子表达式。">
        <button type="button" className="button secondary" aria-expanded={historyOpen} aria-controls="miner-history"
          onClick={() => setHistoryOpen(!historyOpen)}>历史研究{entries.length ? ` · ${entries.length}` : ""}</button>
        {runId && <a className="button secondary" href="#miner">新建研究</a>}
        {!runId && runningJob && <a className="button secondary" href={`#miner?run=${runningJob.id}`}>查看运行中任务</a>}
    </PageHeading>
    <div id="miner-history" className="panel miner-panel miner-history" hidden={!historyOpen}>
      <div className="panel-head"><h2>历史研究</h2><a className="text-link" href="#history">查看全部运行记录</a></div>
      {entries.length ? <div className="table-wrap" role="region" aria-label="历史挖掘任务" tabIndex={0}><table>
        <thead><tr><th scope="col">任务</th><th scope="col">状态</th><th scope="col">启动时间</th></tr></thead>
        <tbody>{entries.map((entry) => <tr key={entry.id}>
          <th scope="row"><a className="text-link" href={`#miner?run=${encodeURIComponent(entry.id)}`} onClick={() => setHistoryOpen(false)}>{entry.id}</a></th>
          <td><span className="run-state" data-state={jobStatus(entry)}>{statusNames[jobStatus(entry)]}</span></td>
          <td>{entry.started ? new Date(entry.started * 1000).toLocaleString("zh-CN", {hour12: false}) : "—"}</td>
        </tr>)}</tbody>
      </table></div> : <PageState kind={history?.error ? "error" : history ? "empty" : "loading"}
        title={history?.error ? "无法读取历史研究" : history ? "暂无挖掘记录" : "正在读取历史研究…"}
        description={history?.error || (history ? "提交因子挖掘后，可从此处回看研究配置和结果。" : undefined)} />}
    </div>
    {runId && completed && <>
      <MinerResults key={runId} id={runId} onLibrary={onLibrary} />
      <details className="disclosure miner-completed-trace"><summary>查看执行过程与研究配置</summary>{runPanel}</details>
    </>}
    {runId && !completed && runPanel}
    {!runId && <form id="miner-form" className="research-form miner-form" onSubmit={submit}>
      <div className="miner-split">
        <div className="miner-draft">
          <article className="panel miner-panel">
            <div className="panel-head"><div><h2>研究假设</h2><p>选择研究模板，或提出自己的可检验问题。</p></div>
              <div className="segmented" role="group" aria-label="研究方式">
                <button type="button" aria-pressed={Boolean(topic)} onClick={() => selectTopic(topic ? draft.topic : "momentum")}>研究模板</button>
                <button type="button" aria-pressed={!topic} onClick={() => selectTopic("custom")}>自定义问题</button>
              </div></div>
            {topic ? <>
              <div className="miner-template-grid" role="group" aria-label="研究模板">
                {Object.entries(topics).map(([id, entry]) => <button key={id} type="button" className="miner-template"
                  aria-pressed={draft.topic === id} onClick={() => selectTopic(id)}>
                  <span className="miner-template-title">{entry.label}<small>{entry.english}</small></span>
                  <span>{entry.question}</span><small>{entry.category}</small>
                </button>)}</div>
              <div className="miner-hypothesis"><div><span>当前研究假设</span><b>{topic.question}</b></div>
                <button className="button secondary" type="button" onClick={() => selectTopic("custom", true)}>基于此假设编辑</button></div>
            </> : <label className="miner-custom">你的研究问题
              <textarea ref={customField} rows={5} maxLength={4000} required value={draft.brief} aria-describedby="miner-brief-count"
                placeholder="例如，成交量持续高于近期均值时，未来相对收益是否发生变化？"
                onChange={(event) => { setDraft({...draft, brief: event.target.value}); setError(""); setNotice(""); }} />
              <small id="miner-brief-count" className="field-count">{integer(draft.brief.length)} / 4,000 字符</small>
            </label>}
          </article>
          <CandidatePreview topic={topic} fields={preview?.data?.features} />
        </div>
        <div className="miner-draft">
          <article className="panel"><PlanConfiguration settings={settings} preview={preview}
            controls={draft.controls} update={update} reset={() => { setDraft({...draft, controls: {}}); setNotice(""); }} /></article>
          <article className="panel miner-panel miner-plan">
            <h2>研究执行流程</h2><StageList />
            <details className="disclosure miner-gates"><summary>查看严格筛选口径</summary>
              <p>用训练期 Rank IC 确定方向，训练和准入阶段都检查方向调整后的 IC、Rank IC、ICIR 和 Rank ICIR。</p>
              <p>1 日相关性须大于 0.015，ICIR 与 Rank ICIR 须大于 0.20。5 日对应门槛为 0.025 与 0.25。</p>
              <p>两种周期均要求日度方向命中率大于 60%、覆盖率大于 90%、排名换手小于 40%。</p>
            </details>
          </article>
        </div>
      </div>
      <div className="panel miner-panel miner-submit">
        <div className="miner-submit-status" id="miner-start-status">
          {settingsError && <p className="form-error" role="alert">{settingsError}</p>}
          {settings && !settings.has_langgraph && <p>当前服务缺少 LangGraph。使用项目的 LLM 环境启动工作台后即可挖掘。</p>}
          {!settingsError && settings && !settings.has_key && <p>配置模型密钥后即可运行。<a className="text-link" href="#settings">配置密钥</a> · <a className="text-link" href="#runs">离线演示</a></p>}
          {busy && !submitting && <p role="status">已有任务在运行。<a className="text-link" href="#runs">查看运行状态</a></p>}
          {!busy && !settingsError && settings?.has_key && settings.has_langgraph && (!brief || !preview?.data) &&
            <p>{!brief ? "请填写研究问题。" : preview?.error ? "请先修正研究配置。" : "正在核对研究窗口…"}</p>}
          {!settings && !settingsError && <p>正在读取模型及研究设置…</p>}
          {error && <p className="form-error" role="alert">{error}</p>}
          {notice && <p role="status">{notice}</p>}
        </div>
        <div className="miner-actions">
          <button className="button secondary" type="button" onClick={save}>保存配置</button>
          <button className="button primary" aria-describedby="miner-start-status"
            disabled={busy || submitting || !settings?.has_key || !settings.has_langgraph || !brief || !preview?.data}>
            {submitting ? "正在提交…" : "开始因子挖掘"}</button>
        </div>
      </div>
    </form>}
  </section>;
}
