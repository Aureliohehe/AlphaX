import {useEffect, useState} from "react";
import {format, integer, jobStatus, PageHeading, PageState, pp, request, statusNames} from "./shared";
import {gateLabel, gateReason} from "./workflow-labels";

const stateLabels = {...statusNames, passed: "已完成", archived: "已归档", interrupted: "未归档终态"};
const steps = [
  ["generate", "候选生成", "从假设到表达式"],
  ["evaluate", "历史有效性检验", "训练诊断与准入筛选"],
  ["feedback", "研究反馈与迭代", "用历史证据修订候选"],
  ["freeze", "冻结方案", "锁定因子与策略配置"],
  ["independent", "独立样本外验证", "在留出区间复核"],
];
const minerPhase = {prepare: "准备数据", generate: "生成 / 训练搜索", evaluate: "评估候选因子", publish: "归档因子结果"};
const backtestPhase = {prepare: "准备回测", admission: "滚动准入", selection: "选择策略", holdout: "留出回测", report: "归档报告"};
const gradeNames = {strict: "严格准入", research: "研究候选", unadmitted: "未通过", unknown: "待核验", replay_pass: "历史配对通过"};

function useEvidence(path, revision) {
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

function State({task}) {
  const outcome = task.outcome;
  const state = outcome?.includes("未通过") || task.status === "interrupted" ? "risk" : jobStatus(task);
  return <span className="run-state" data-state={state}>{outcome || stateLabels[jobStatus(task)] || task.status}</span>;
}

function phaseText(task) {
  if (!task) return "";
  if (task.kind === "miner") {
    const progress = task.progress;
    const phase = minerPhase[progress?.phase];
    return phase && progress.phase === "evaluate" && Number.isInteger(progress.total)
      ? `${phase} · ${integer(progress.evaluated)} / ${integer(progress.total)}` : phase;
  }
  return backtestPhase[task.progress?.phase];
}

function Pipeline({task, evidence}) {
  const stages = {};
  const completed = task?.status === "passed" || task?.status === "archived";
  if (task?.kind === "miner") {
    const phase = task.progress?.phase;
    if (["evaluate", "publish"].includes(phase) || completed) stages.generate = "done";
    if (phase === "publish" || completed) stages.evaluate = "done";
    if (evidence?.rounds?.length > 1) stages.feedback = "done";
    const current = phase === "generate" ? "generate" : phase === "evaluate" ? "evaluate" : null;
    if (current && !completed) stages[current] = task.status === "running" ? "active" : "stopped";
  }
  if (["search", "mechanism", "paired"].includes(task?.kind) && evidence) {
    stages.generate = "done";
    if (evidence.candidates?.some(({evaluated}) => evaluated)) stages.evaluate = "done";
    if (evidence.rounds?.length > 1) stages.feedback = "done";
  }
  if (evidence?.decision || evidence?.independent_sessions) {
    stages.freeze = "done";
    stages.independent = evidence.decision?.status === "rejected_on_frozen_evaluation" ? "failed" : "done";
  }
  if (task?.kind === "backtest") {
    const phase = task.progress?.phase;
    if (completed || ["holdout", "report"].includes(phase)) stages.freeze = "done";
  }
  const status = {done: "已记录", active: "进行中", failed: "未通过", stopped: "已停止", unknown: "待记录"};
  return <section className="panel research-topology" aria-label="研究阶段拓扑">
    <div className="panel-head"><h2>研究阶段</h2>{task && <p>{task.title}</p>}</div>
    <ol className="pipeline-nodes">
      {steps.map(([key, label, text]) => <li key={key} data-state={stages[key] || "unknown"} aria-current={stages[key] === "active" ? "step" : undefined}>
        <strong>{label}</strong><span>{text}</span><small>{status[stages[key] || "unknown"]}</small>
      </li>)}
    </ol>
    <div className="pipeline-return" aria-hidden="true" />
    <div className="pipeline-loop"><span aria-hidden="true">↶</span><p>研究反馈回到候选生成，仅使用训练与开发期证据。复核窗口一旦用于调参，下一轮需预留新的独立窗口。</p></div>
  </section>;
}

function TaskList({tasks, selected, pending, error}) {
  const [query, setQuery] = useState("");
  const [status, setStatus] = useState("all");
  const search = query.trim().toLowerCase();
  const matches = tasks.filter((task) => (status === "all" || (status === "ended" ?
    !["running", "interrupted"].includes(task.status) : task.status === status)) &&
    [task.title, task.category, task.id, task.hypothesis].join(" ").toLowerCase().includes(search));
  return <section className="panel workflow-task-list">
    <h2>研究任务</h2>
    <label>搜索研究<input type="search" value={query} onChange={(event) => setQuery(event.target.value)} placeholder="假设、实验名称或 ID" /></label>
    <label>任务状态<select value={status} onChange={(event) => setStatus(event.target.value)}>
      <option value="all">全部</option><option value="running">运行中</option><option value="ended">已结束</option><option value="interrupted">未归档终态</option>
    </select></label>
    {error && <p className="error" role="status">{error}</p>}
    {!matches.length && !error && <p className="empty" role="status">{pending ? "正在读取研究…" : "没有匹配的研究。"}</p>}
    <nav aria-label="研究任务列表">
      {matches.map((task) => <a className="workflow-task" href={`#workflow?study=${encodeURIComponent(task.id)}`} key={task.id}
        aria-current={task.id === selected ? "true" : undefined}>
        <strong>{task.title}</strong>
        <span>{task.category}</span>
        <div><State task={task} />{task.status === "running" && <small>{phaseText(task)}</small>}</div>
      </a>)}
    </nav>
  </section>;
}

function funnelRows(evidence) {
  const candidates = evidence?.candidates;
  if (!candidates?.length) return [];
  const evaluated = candidates.filter(({evaluated}) => evaluated);
  const replay = evidence.funnel_kind === "replay";
  const rows = [
    ["candidates", "归档候选", candidates],
    ["evaluated", replay ? "完成历史配对" : "完成历史评估", evaluated],
    ["passed", replay ? "通过历史配对" : "严格准入", evaluated.filter(({grade}) => grade === (replay ? "replay_pass" : "strict"))],
  ];
  if (replay && evidence.decision) {
    const frozen = rows[2][2].filter(({independent}) => independent);
    rows.push(["frozen", "完成独立复核", frozen]);
    const admitted = evidence.decision.paired_checks?.replacement_admitted;
    if (typeof admitted === "boolean") rows.push(["replaced", "获准替换基准", admitted ? frozen : []]);
  }
  return rows;
}

function CandidateList({evidence, filter, setFilter}) {
  const rows = funnelRows(evidence);
  const [query, setQuery] = useState("");
  const [limit, setLimit] = useState(8);
  if (!rows.length) return null;
  const [first] = rows;
  const candidates = first[2];
  const failed = candidates.filter(({grade}) => grade === "unadmitted");
  const missing = candidates.filter(({grade}) => grade === "unknown");
  const groups = [...rows, ["rejected", "历史未通过", failed], ["unknown", "待核验", missing]];
  const selection = groups.find(([id]) => id === filter) ?? first;
  const search = query.trim().toLowerCase();
  const matches = selection[2].filter((row) => [row.id, row.expression, row.hypothesis].join(" ").toLowerCase().includes(search));
  const pick = (id) => { setFilter(id); setQuery(""); setLimit(8); };
  return <section className="panel workflow-evidence">
    <div className="panel-head"><div><h3>候选筛选漏斗</h3><p>统计范围为当前研究。</p></div></div>
    <div className="pipeline-funnel" aria-label="按阶段查看候选">
      {rows.map(([id, label, items]) => <button key={id} type="button" aria-pressed={filter === id} onClick={() => pick(id)}>
        <span>{label}</span><i aria-hidden="true"><b style={{width: `${items.length / candidates.length * 100}%`}} /></i><strong>{integer(items.length)}</strong>
      </button>)}
    </div>
    <div className="workflow-filter">
      <label>候选范围<select value={filter} onChange={(event) => pick(event.target.value)}>
        {groups.map(([id, label, items]) => <option key={id} value={id}>{label}（{items.length}）</option>)}
      </select></label>
      <label>搜索候选<input type="search" value={query} onChange={(event) => { setQuery(event.target.value); setLimit(8); }} placeholder="名称、表达式或假设" /></label>
    </div>
    {matches.length === 0 && <p className="empty" role="status">该范围没有匹配的候选。</p>}
    <div className="workflow-candidates">
      {matches.slice(0, limit).map((candidate) => <Candidate key={candidate.id} candidate={candidate} />)}
    </div>
    {limit < matches.length && <button className="button secondary workflow-more" type="button" onClick={() => setLimit(limit + 8)}>显示更多（剩余 {matches.length - limit} 项）</button>}
  </section>;
}

function Candidate({candidate}) {
  const gates = Object.entries(candidate.gates || {}).filter(([, value]) => value === false);
  const failures = Object.entries(candidate.failures || {}).filter(([, reasons]) => reasons.length);
  return <details className="workflow-candidate">
    <summary><span><strong>{candidate.id}</strong><code>{candidate.expression}</code></span>
      <span className="run-state" data-state={candidate.grade === "unadmitted" ? "failed" : undefined}>
        {candidate.independent === "rejected_on_frozen_evaluation" ? "样本外未通过" : gradeNames[candidate.grade] ?? candidate.grade}</span></summary>
    {candidate.hypothesis && <p>{candidate.hypothesis}</p>}
    {candidate.round != null && <p>研究轮次 {candidate.round}</p>}
    {candidate.parent && <p>基准候选 <code>{candidate.parent}</code></p>}
    {Number.isFinite(candidate.rank_ic) && <p>准入期 1 日 Rank IC {format(candidate.rank_ic, 4)}</p>}
    {failures.length > 0 ? <ul>{failures.map(([key, reasons]) => <li key={key}>{gateLabel(key)} · {reasons.map(gateReason).join("、")}</li>)}</ul> :
      gates.length > 0 ? <p>未通过检查：{gates.map(([key]) => gateLabel(key)).join("、")}</p> : null}
    {candidate.iteration_note && <details className="disclosure"><summary>归档迭代说明</summary>
      <pre>{JSON.stringify(candidate.iteration_note, null, 2)}</pre></details>}
  </details>;
}

function Iterations({evidence}) {
  const rounds = evidence?.rounds ?? [];
  const lineage = evidence?.candidates?.filter(({parent}) => parent) ?? [];
  if (!rounds.length && !lineage.length && !evidence?.research_pool) return null;
  return <section className="panel workflow-evidence">
    <h3>研究迭代历史</h3>
    {rounds.length > 0 && <ol className="workflow-timeline">
      {rounds.map((round) => <li key={round.round}>
        <b>{typeof round.round === "number" ? `第 ${round.round} 轮` : round.round}</b>
        <p>{round.evaluated != null ? `评估 ${round.evaluated} 项 · 历史配对通过 ${round.historical_pass} 项` :
          `请求 ${round.requested} 项 · 返回 ${round.returned} 项 · 新增 ${round.unique} 项`}</p>
        {round.best_by_worst_training_fold && <p>训练最差折表现最佳 <code>{round.best_by_worst_training_fold}</code> · Rank ICIR {format(round.best_worst_fold_rank_icir, 4)}</p>}
        {round.as_of && <p>挖掘截点 {round.as_of} · <code>{round.generator}</code></p>}
        {round.feedback_candidate_ids?.length > 0 && <details className="disclosure"><summary>反馈输入候选（{round.feedback_candidate_ids.length} 项）</summary>
          <p>{round.feedback_candidate_ids.join("、")}</p></details>}
        {round.rejected?.length > 0 && <details className="disclosure"><summary>提案淘汰原因（{round.rejected.length} 项）</summary>
          <ul>{round.rejected.map(({candidate_id, reason}, index) => <li key={`${candidate_id}-${index}`}><code>{candidate_id}</code> · {gateReason(reason)}</li>)}</ul></details>}
      </li>)}
    </ol>}
    {lineage.length > 0 && <details className="disclosure"><summary>候选演化关系（{lineage.length} 项）</summary>
      <ul className="workflow-lineage">{lineage.map(({id, parent}) => <li key={id}><code>{parent}</code> → <code>{id}</code></li>)}</ul></details>}
    {evidence?.research_pool && <details className="disclosure"><summary>分周期进入历史研究池的候选</summary>
      <ul className="workflow-lineage">{Object.entries(evidence.research_pool).map(([horizon, ids]) =>
        <li key={horizon}>{horizon} 日 · {ids.length} 项 {ids.length > 0 && <code>{ids.join("、")}</code>}</li>)}</ul></details>}
  </section>;
}

const windowNames = {train: "训练窗口", validation: "准入窗口", historical: "历史回放", feedback: "反馈取样",
  independent: "独立复核", backtest: "回测窗口"};

function Study({task, evidence, pending, error}) {
  const [filter, setFilter] = useState("candidates");
  const count = funnelRows(evidence);
  const progress = task.progress;
  const windows = Object.entries(evidence?.windows ?? {}).filter(([key, value]) => windowNames[key] && value?.length === 2 && value.every(Boolean));
  const tested = evidence?.decision?.status === "rejected_on_frozen_evaluation";
  const provenance = evidence?.provenance?.status;
  return <div className="workflow-study">
    <section className="panel workflow-evidence">
      <div className="panel-head"><h2>{task.title}</h2><State task={task} /></div>
      {task.hypothesis && <p className="workflow-hypothesis">{task.hypothesis}</p>}
      <p className="technical">研究 ID <code>{task.source ?? task.id}</code>{task.date ? ` · ${task.date.slice(0, 10)}` : ""}</p>
      {task.status === "running" && <div className="workflow-running" role="status">
        <strong>{phaseText(task) ?? "正在载入阶段"}</strong>
        {progress?.phase === "evaluate" && progress.total > 0 &&
          <progress aria-label="候选评估进度" max={progress.total} value={progress.evaluated} />}
      </div>}
      {windows.length > 0 && <dl className="workflow-windows">{windows.map(([key, value]) =>
        <div key={key}><dt>{windowNames[key]}</dt><dd>{value.join(" 至 ")}</dd></div>)}</dl>}
      {evidence?.plan?.panel && <p className="technical">特征面板 <code>{evidence.plan.panel}</code> · 交易日历 <code>{evidence.plan.calendar}</code></p>}
      {pending && <p className="empty" role="status">正在读取研究证据…</p>}
      {error && <p className="error" role="alert">{error}</p>}
      {tested && <p className="workflow-decision">冻结复核未通过。净收益变化为标准成本 {pp(evidence.decision.net_return_delta?.["1"])}、双倍成本 {pp(evidence.decision.net_return_delta?.["2"])}。</p>}
      {evidence?.formally_admitted === false && <p className="workflow-decision">冻结组合已完成 {integer(evidence.independent_sessions)} 个交易日的独立检验，未获正式策略准入。</p>}
      {provenance && <p className="workflow-decision">{provenance === "overlap" ? "回测使用了与因子来源重叠或早于已观察数据的区间，结果按回顾性研究解读。" : "已记录因子来源窗口，回测独立性仍待核验。"}</p>}
      {task.kind === "miner" && task.status === "passed" && <p>{count[2]?.[2].length > 0
        ? "严格准入候选可进入策略回测，复核时需另行核对数据独立性。" : "本次执行已完成，归档候选中暂无严格准入项。"}</p>}
      <div className="workflow-links">
        {task.kind === "miner" && <a className="button secondary" href={`#miner?run=${task.id}`}>查看挖掘详情</a>}
        {task.kind === "backtest" && <a className="button secondary" href={`#backtest?run=${task.id}`}>查看回测详情</a>}
        {evidence?.experiment && <a className="button secondary" href={`#results?experiment=${evidence.experiment}`}>查看关联实验报告</a>}
        {evidence?.library && <a className="button secondary" href={`#factors?library=${evidence.library}`}>打开来源因子库</a>}
        {task.kind === "miner" && count[2]?.[2].length > 0 &&
          <a className="button primary" href={`#backtest?library=${evidence.library}`}>使用该因子库回测</a>}
      </div>
      {evidence?.related?.length > 0 && <ul className="workflow-related">{evidence.related.map(({id, name, status}) =>
        <li key={id}><a className="text-link" href={`#backtest?run=${id}`}>{name}</a> <State task={{status}} /></li>)}</ul>}
      {evidence?.artifacts && <details className="disclosure"><summary>研究证据来源</summary>
        <ul className="workflow-lineage">{evidence.artifacts.map((name) => <li key={name}><code>{task.source}/{name}</code></li>)}</ul></details>}
    </section>
    <CandidateList evidence={evidence} filter={filter} setFilter={setFilter} />
    <Iterations evidence={evidence} />
  </div>;
}

export default function Workflow({jobs, jobError, requestedStudy}) {
  const relevant = jobs.filter(({kind}) => kind === "miner" || kind === "backtest");
  const revision = relevant.map(({id, status}) => `${id}:${status}`).join(",");
  const list = useEvidence("/api/workflow", revision);
  const archives = list?.data ?? [];
  const live = new Map(relevant.map((job) => [job.id, job]));
  const tasks = archives.map((task) => {
    const job = live.get(task.id);
    if (!job) return task;
    live.delete(task.id);
    return {...task, status: job.status, cancel_requested: job.cancel_requested, progress: job.miner_progress ?? job.backtest_progress};
  });
  for (const job of live.values()) {
    tasks.unshift({id: job.id, kind: job.kind, status: job.status, cancel_requested: job.cancel_requested, title: job.name || `因子研究 ${job.id}`,
      category: job.kind === "miner" ? "因子研究" : "固定候选策略回测", progress: job.miner_progress ?? job.backtest_progress});
  }
  const task = (requestedStudy ? tasks.find(({id}) => id === requestedStudy) :
    tasks.find(({status}) => status === "running") ?? tasks[0]);
  const active = task?.id ?? requestedStudy;
  const read = useEvidence(active ? "/api/workflow-study?id=" + encodeURIComponent(active) : null, task?.status);
  const evidence = read?.data;
  const selected = task && evidence?.task ? {...task, title: evidence.task.title,
    hypothesis: evidence.task.hypothesis ?? task.hypothesis} : task ?? evidence?.task;
  const finished = tasks.filter(({status}) => ["archived", "passed", "failed", "cancelled"].includes(status)).length;
  const candidateCount = evidence?.candidates?.length;
  const roundCount = evidence?.rounds?.length;
  return <section id="workflow" data-view>
    <PageHeading title="研究工作流" description="追踪研究假设、候选筛选、反馈迭代与独立复核。">
      <a className="button primary" href="#miner">开始因子研究</a></PageHeading>
    <dl className="pipeline-overview">
      <div><dt>运行中研究</dt><dd>{jobError ? "—" : integer(tasks.filter(({status}) => status === "running").length)}</dd><dd className="metric-context">挖掘与固定候选回测</dd></div>
      <div><dt>已结束研究</dt><dd>{list?.data ? integer(finished) : "—"}</dd><dd className="metric-context">本机会话与可读归档</dd></div>
      <div><dt>归档候选</dt><dd>{integer(candidateCount)}</dd><dd className="metric-context">当前研究</dd></div>
      <div><dt>已记录研究轮次</dt><dd>{roundCount ? integer(roundCount) : "—"}</dd><dd className="metric-context">当前研究的迭代证据</dd></div>
    </dl>
    <Pipeline task={selected} evidence={evidence} />
    <div className="workflow-workspace">
      <TaskList tasks={tasks} selected={active} pending={!list} error={list?.error || jobError} />
      {selected && <Study key={selected.id} task={selected} evidence={evidence} pending={!read} error={read?.error} />}
      {!selected && active && <PageState kind={read?.error ? "error" : "loading"}
        title={read?.error ? "无法读取研究详情" : "正在读取研究详情…"} description={read?.error}>
        {read?.error && <a className="text-link" href="#workflow">返回研究列表</a>}
      </PageState>}
      {!selected && !active && list?.data && <PageState title="暂无研究任务" description="开始一项因子研究后，可以在这里追踪假设、进度和验证证据。">
        <a className="button secondary" href="#miner">打开因子挖掘</a>
      </PageState>}
    </div>
  </section>;
}
