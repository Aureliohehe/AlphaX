import {useCallback, useEffect, useRef, useState} from "react";
import {format, integer, PageHeading, PageState, postJson, pct, request} from "./shared";

const api = "/api/research/sessions";
const statuses = {
  running: "运行中", completed: "已完成", failed: "运行失败", interrupted: "已中断", unavailable: "结果不可用",
  queued: "待评估", cancelled: "已取消", timed_out: "已超时", budget_exhausted: "已用完本轮预算",
};
const toolNames = {
  list_features: "查询可用字段", validate_expression: "校验因子", recall_evidence: "查询历史证据",
  submit_pair_evaluation: "登记配对实验", get_pair_evaluation: "读取实验结果",
};
function sessionLink(id, branch = "main") {
  const query = new URLSearchParams({session: id});
  if (branch !== "main") query.set("branch", branch);
  return `#agent?${query}`;
}
const period = (days) => days.join(" 至 ");
function signedDifference(value) {
  const text = format(value, 3);
  return Number(text) > 0 ? `+${text}` : text;
}

function CreateSession({settings, onCreate}) {
  const {values} = settings;
  const [scope, setScope] = useState({
    market: "us", universe: "", train_start: values.train_start,
    train_end: values.initial_as_of, as_of: values.initial_as_of,
  });
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const change = (key) => (event) => setScope({...scope, [key]: event.target.value});
  async function submit(event) {
    event.preventDefault();
    setBusy(true);
    setError("");
    try {
      const result = await postJson(api, scope);
      onCreate(result.session_id);
    } catch (failure) {
      setError(failure.message);
    } finally {
      setBusy(false);
    }
  }
  return <form className="panel agent-create" onSubmit={submit}>
    <h2>新建研究会话</h2>
    <dl className="agent-source">
      <div><dt>模型</dt><dd>{values.model}</dd></div>
      <div><dt>面板</dt><dd>{values.panel}</dd></div>
      <div><dt>日历</dt><dd>{values.calendar}</dd></div>
    </dl>
    <a className="text-link" href="#settings">更改模型或数据源</a>
    <div className="agent-form-grid">
      <label>市场<select value={scope.market} onChange={change("market")}>
        <option value="us">美国</option><option value="cn">中国</option>
      </select></label>
      <label>股票池标识<input required value={scope.universe} onChange={change("universe")} placeholder="例如 sp500-membership" /></label>
      <label>训练起始日<input required type="date" value={scope.train_start} onChange={change("train_start")} /></label>
      <label>训练结束日<input required type="date" value={scope.train_end} onChange={change("train_end")} /></label>
      <label>信息截止日<input required type="date" value={scope.as_of} onChange={change("as_of")} /></label>
    </div>
    {error && <p className="form-error" role="alert">{error}</p>}
    <button className="button primary" disabled={busy}>{busy ? "正在固定数据范围…" : "创建会话"}</button>
  </form>;
}

function ToolTrace({events}) {
  const calls = events.filter(({kind}) => kind === "tool_started");
  return calls.map(({id, data}) => {
    const result = events.find((event) => event.id > id && event.kind === "tool_finished" && event.data.id === data.id)?.data.output;
    return <details key={id} className="agent-tool">
      <summary><span>{toolNames[data.name] || data.name}</span>
        <small>{result ? result.ok ? "已返回" : "工具错误" : "已调用"}</small></summary>
      <pre className="agent-code">{data.arguments || "{}"}</pre>
      {result && <pre className="agent-code">{JSON.stringify(result, null, 2)}</pre>}
    </details>;
  });
}

function Turn({turn, events, draft, onFork, busy}) {
  return <article className="agent-turn">
    <div className="agent-prompt"><strong>你</strong><p>{turn.prompt}</p></div>
    <div className="agent-reply">
      <strong>研究 Agent</strong>
      <ToolTrace events={events} />
      {turn.status === "completed" && <p>{turn.answer}</p>}
      {turn.status === "completed" && <button type="button" className="button secondary agent-fork-link"
        disabled={busy} onClick={() => onFork(turn.id)}>从此轮创建分支</button>}
      {turn.status === "running" && (draft ? <p>{draft}</p> : <small role="status">正在处理…</small>)}
      {turn.status !== "running" && turn.status !== "completed" &&
        <p className="form-error">{statuses[turn.status] || turn.status}{turn.reason && ` · ${turn.reason}`}</p>}
    </div>
  </article>;
}

const noteNames = {
  objective: "研究目标", constraints: "已有约束", decisions: "研究决策", open_questions: "未完成事项",
};

function Compaction({record}) {
  return <details className="agent-compaction">
    <summary>历史摘要 · 已压缩 {record.covered_turns} 轮{record.context.mode === "local" && " · 本地摘要"}</summary>
    <dl className="agent-source">
      {Object.entries(noteNames).filter(([key]) => record.context.notes[key]).map(([key, title]) =>
        <div key={key}><dt>{title}</dt><dd>{record.context.notes[key]}</dd></div>)}
      {record.context.references.length > 0 && <div><dt>证据引用</dt>
        <dd>{record.context.references.map(({kind, id}) => <code className="agent-reference" key={kind + id}>{id}</code>)}</dd>
      </div>}
    </dl>
  </details>;
}

function Horizon({label, result}) {
  return <div className="agent-horizon">
    <h4>{label} · {integer(result.sample.paired_rows)} 条配对样本</h4>
    {result.reason && <p>共同样本不足，暂无可比较指标。</p>}
    <table>
      <thead><tr><th scope="col">指标</th><th scope="col">对照</th><th scope="col">变体</th><th scope="col">差值</th></tr></thead>
      <tbody>
        <tr><th scope="row">原始覆盖率</th><td>{pct(result.native_coverage.control)}</td>
          <td>{pct(result.native_coverage.variant)}</td><td>—</td></tr>
        {[["Rank IC", "rank_ic"], ["Rank ICIR", "rank_icir"], ["换手", "turnover"]].map(([name, key]) =>
          <tr key={key}><th scope="row">{name}</th><td>{format(result.control[key], 3)}</td>
            <td>{format(result.variant[key], 3)}</td><td>{signedDifference(result.variant_minus_control[key])}</td></tr>)}
      </tbody>
    </table>
  </div>;
}

function Evaluation({evaluation, session, reload}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [cancelRequested, setCancelRequested] = useState(false);
  const url = `${api}/${session.id}/evaluations/${evaluation.evaluation_id}`;
  const running = evaluation.status !== "completed" && (evaluation.status === "running" || evaluation.job?.status === "running");
  const status = running ? "running" : evaluation.status !== "completed" && evaluation.job?.status === "cancelled" ?
    "cancelled" : evaluation.status;
  async function operate(cancel = false) {
    setBusy(true);
    setError("");
    try {
      if (cancel) {
        await postJson("/api/jobs/cancel", {id: evaluation.job.id});
        setCancelRequested(true);
      } else {
        await postJson(url, {});
        setCancelRequested(false);
      }
      await reload();
    } catch (failure) {
      setError(failure.message);
    } finally {
      setBusy(false);
    }
  }
  return <article className="agent-evaluation">
    <header><h3>因子配对评估</h3><span className="run-state" data-state={status === "completed" ? "passed" : status}>
      {statuses[status] || status}</span></header>
    <p className="agent-experiment-id">实验 ID <code>{evaluation.evaluation_id}</code></p>
    <p>训练期 {period(session.scope.windows.train)}</p>
    <details open={!evaluation.result || undefined}>
      <summary>对照与变体</summary>
      {Object.entries(evaluation.pair).map(([key, value]) => <div key={key}>
        <b>{key === "control" ? "对照" : "变体"}</b><pre className="agent-code">{JSON.stringify(value, null, 2)}</pre>
      </div>)}
    </details>
    {evaluation.result && Object.entries(evaluation.result.horizons).map(([key, result]) =>
      <Horizon key={key} label={key === "1d" ? "1 日" : "5 日"} result={result} />)}
    {evaluation.reason && !running && <p className="form-error">{evaluation.reason}</p>}
    {error && <p className="form-error" role="alert">{error}</p>}
    <div className="agent-actions">
      {!running && status !== "completed" && status !== "unavailable" && <button type="button" className="button primary" disabled={busy}
        onClick={() => operate()}>{status === "queued" ? "运行评估" : "重试评估"}</button>}
      {running && evaluation.job?.status === "running" && <button type="button" className="button secondary"
        disabled={busy || cancelRequested || evaluation.job.cancel_requested} onClick={() => operate(true)}>
        {cancelRequested || evaluation.job.cancel_requested ? "正在取消" : "取消评估"}</button>}
      {evaluation.job && <a href={`#runs?job=${evaluation.job.id}`}>运行日志</a>}
      {evaluation.result && <a href={url + "/result"} download>下载结果</a>}
    </div>
  </article>;
}

function Conversation({sessionId, branchId}) {
  const url = `${api}/${sessionId}`;
  const [session, setSession] = useState(null);
  const [loadError, setLoadError] = useState("");
  const [actionError, setActionError] = useState("");
  const [prompt, setPrompt] = useState("");
  const [sending, setSending] = useState(false);
  const [cancelling, setCancelling] = useState(false);
  const [accepted, setAccepted] = useState(null);
  const [live, setLive] = useState(null);
  const [forkTurn, setForkTurn] = useState(null);
  const [forkName, setForkName] = useState("");
  const [forking, setForking] = useState(false);
  const [forkError, setForkError] = useState("");
  const pending = useRef(null);
  const generation = useRef(0);
  const latest = useRef(null);

  const reload = useCallback(async () => {
    const current = ++generation.current;
    try {
      const data = await request(`${url}?${new URLSearchParams({branch: branchId})}`);
      if (generation.current === current) {
        setSession(data);
        setLoadError("");
      }
    } catch (error) {
      if (generation.current === current) setLoadError(error.message);
    }
  }, [url, branchId]);

  useEffect(() => {
    reload();
    return () => { ++generation.current; };
  }, [reload]);

  const known = session?.turns || [];
  const activity = session?.activity;
  const provisional = [activity, accepted].find((turn) => turn && !known.some((row) => row.request_id === turn.request_id));
  const turns = provisional ? [...known, provisional] : known;
  const current = turns.findLast(({status}) => status === "running");
  const requestId = current?.request_id;
  latest.current = session;
  const evaluating = session?.evaluations.some(({status, job}) => status === "running" ||
    status !== "completed" && job?.status === "running");

  const polling = evaluating || session?.busy && !requestId;
  useEffect(() => {
    if (!polling) return;
    const timer = setInterval(reload, 1000);
    return () => clearInterval(timer);
  }, [polling, reload]);

  useEffect(() => {
    if (!requestId) return;
    const snapshot = latest.current;
    const cursor = snapshot?.turns.find(({request_id}) => request_id === requestId)?.events.at(-1)?.id || 0;
    const source = new EventSource(`${url}/events?${new URLSearchParams({request_id: requestId, after: cursor, branch: branchId})}`);
    setLive({id: requestId, records: [], draft: "", cancel_requested: false});
    source.addEventListener("record", (event) => {
      const record = JSON.parse(event.data);
      setLive((prev) => prev?.id === requestId && !prev.records.some(({id}) => id === record.id) ?
        {...prev, records: [...prev.records, record],
          draft: record.kind === "model_started" || record.kind === "model_finished" ? "" : prev.draft} : prev);
    });
    source.addEventListener("activity", (event) => {
      const data = JSON.parse(event.data);
      setLive((prev) => prev?.id === requestId ? {...prev, draft: data.draft, cancel_requested: data.cancel_requested} : prev);
    });
    source.addEventListener("end", () => {
      source.close();
      setCancelling(false);
      reload();
    });
    source.onerror = reload;
    return () => source.close();
  }, [requestId, reload, url, branchId]);

  async function send(event) {
    event.preventDefault();
    const content = prompt.trim();
    if (!content || current || session?.busy || sending) return;
    setSending(true);
    setActionError("");
    if (pending.current?.prompt !== content) {
      pending.current = {request_id: crypto.randomUUID(), prompt: content, branch_id: branchId};
    }
    try {
      const turn = await postJson(url + "/turns", pending.current);
      setAccepted(turn);
      setPrompt("");
      pending.current = null;
    } catch (error) {
      setActionError(error.message);
    } finally {
      await reload();
      setSending(false);
    }
  }

  async function cancel() {
    setCancelling(true);
    setActionError("");
    try {
      await postJson(url + "/cancel", {request_id: requestId});
      await reload();
    } catch (error) {
      setActionError(error.message);
      setCancelling(false);
    }
  }

  async function fork(event) {
    event.preventDefault();
    setForking(true);
    setForkError("");
    try {
      const branch = await postJson(url + "/branches", {
        branch_id: branchId, from_turn_id: forkTurn, name: forkName.trim() || null,
      });
      location.hash = sessionLink(sessionId, branch.id);
    } catch (error) {
      setForkError(error.message);
    } finally {
      setForking(false);
    }
  }

  if (!session) return loadError ? <PageState title="无法读取会话" description={loadError} kind="error">
    <button className="button secondary" onClick={reload}>重试</button>
    {branchId !== "main" && <a href={sessionLink(sessionId)}>打开主分支</a>}
  </PageState> : <PageState title="正在读取会话…" />;

  const liveTurn = live?.id === requestId ? live : null;
  const webOwned = requestId && (activity?.request_id === requestId || accepted?.request_id === requestId);
  const stopping = cancelling || liveTurn?.cancel_requested || webOwned && activity?.cancel_requested;
  const busy = Boolean(current || session.busy || sending || forking);
  return <>
    <section className="panel agent-chat">
      <header className="agent-chat-head">
        <h2>{session.scope.universe}</h2>
        <p>{session.model} · 截止 {session.scope.as_of}</p>
        <label className="agent-branch-select">会话分支
          <select value={branchId} onChange={(event) => { location.hash = sessionLink(sessionId, event.target.value); }}>
            {session.branches.map((branch) => <option key={branch.id} value={branch.id}>
              {branch.id === "main" ? "主分支" : branch.name}
            </option>)}
          </select>
        </label>
        <details><summary>研究范围</summary>
          <dl className="agent-source">
            <div><dt>市场</dt><dd>{session.scope.market === "us" ? "美国" : "中国"}</dd></div>
            <div><dt>训练期</dt><dd>{period(session.scope.windows.train)}</dd></div>
            <div><dt>面板</dt><dd>{session.scope.panel}</dd></div>
            <div><dt>日历</dt><dd>{session.scope.calendar}</dd></div>
          </dl>
        </details>
        {session.compaction && <Compaction record={session.compaction} />}
      </header>
      <div className="agent-thread">
        {!turns.length && <p>输入想检验的因子假设，例如比较低波因子的两个计算窗口。</p>}
        {turns.map((turn) => {
          const matching = live?.id === turn.request_id ? live : null;
          const records = new Map((turn.events || []).map((event) => [event.id, event]));
          matching?.records.forEach((event) => records.set(event.id, event));
          return <div className="agent-turn-entry" key={turn.request_id}>
            <Turn turn={turn} events={[...records.values()].sort((a, b) => a.id - b.id)}
              draft={matching?.draft || ""} busy={busy} onFork={(id) => {
                setForkTurn(id); setForkName(""); setForkError("");
              }} />
            {forkTurn === turn.id && <form className="agent-fork-form" onSubmit={fork}>
              <label>分支名称<input autoFocus maxLength={80} value={forkName}
                onChange={(event) => setForkName(event.target.value)} placeholder="留空则自动命名" /></label>
              {forkError && <p className="form-error" role="alert">{forkError}</p>}
              <div className="agent-actions">
                <button className="button primary" disabled={busy}>创建分支</button>
                <button type="button" className="button secondary" onClick={() => setForkTurn(null)}>返回</button>
              </div>
            </form>}
          </div>;
        })}
      </div>
      <form className="agent-composer" onSubmit={send}>
        {session.credential_issue && <p role="status">{session.credential_issue} <a href="#settings">系统设置</a></p>}
        {session.busy && !current && <p role="status">本会话的另一条分支正在运行。</p>}
        {(actionError || loadError) && <p role="alert" className="form-error">{actionError || loadError}</p>}
        <label htmlFor="agent-prompt">研究问题</label>
        <textarea id="agent-prompt" rows={3} value={prompt} onChange={(event) => setPrompt(event.target.value)} />
        <div className="agent-actions">
          <button className="button primary" disabled={Boolean(busy || session.credential_issue || !prompt.trim())}>
            {sending ? "正在发送…" : "发送"}</button>
          {webOwned && <button type="button" className="button secondary" disabled={Boolean(stopping)} onClick={cancel}>
            {stopping ? "正在取消" : "取消回复"}</button>}
        </div>
      </form>
    </section>
    <aside className="panel agent-experiments" aria-label="配对实验">
      <h2>配对实验</h2>
      {!session.evaluations.length && <p>Agent 登记候选对后，可以在这里启动评估。</p>}
      {[...session.evaluations].reverse().map((evaluation) => <Evaluation key={evaluation.evaluation_id}
        evaluation={evaluation} session={session} reload={reload} />)}
    </aside>
  </>;
}

function WorkbenchAuth({onAuthorized}) {
  const [token, setToken] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function submit(event) {
    event.preventDefault();
    if (!token.trim() || busy) return;
    setBusy(true);
    setError("");
    try {
      await postJson("/api/auth", {token: token.trim()});
      setToken("");
      await onAuthorized();
    } catch (failure) {
      setError(failure.message);
    } finally {
      setBusy(false);
    }
  }
  return <section className="panel agent-auth" aria-label="研究 Agent 授权">
    <h2>需要工作台授权</h2>
    <p>研究 Agent 会话、事件流和状态变更仅对已授权的工作台用户开放。访问令牌在启动服务的终端输出，或由部署环境变量 <code>ALPHAX_WORKBENCH_TOKEN</code> 配置。</p>
    <form className="research-form" onSubmit={submit}>
      <label>访问令牌<input type="password" value={token} maxLength={4096} autoComplete="off"
        onChange={(event) => setToken(event.target.value)} /></label>
      {error && <p className="form-error" role="alert">{error}</p>}
      <div className="agent-actions">
        <button className="button primary" disabled={busy || !token.trim()}>{busy ? "正在验证…" : "验证并继续"}</button>
      </div>
    </form>
  </section>;
}

export default function ResearchAgent({sessionId, branchId, settings, settingsError, retrySettings}) {
  const [sessions, setSessions] = useState(null);
  const [error, setError] = useState("");
  const [auth, setAuth] = useState("checking");
  const reloadList = useCallback(async () => {
    try {
      const data = await request(api);
      setSessions(data);
      setError("");
      setAuth("authorized");
    } catch (failure) {
      if (failure.status === 401) {
        setSessions(null);
        setError("");
        setAuth("required");
      } else {
        setError(failure.message);
        setAuth("error");
      }
    }
  }, []);
  useEffect(() => { reloadList(); }, [reloadList]);
  async function logout() {
    try {
      await postJson("/api/auth/logout", {});
    } catch (_failure) {
      // Clearing the local view still prevents further session requests.
    }
    setSessions(null);
    setError("");
    setAuth("required");
  }
  function created(id) {
    location.hash = sessionLink(id);
    reloadList();
  }
  return <>
    <PageHeading title="研究 Agent" />
    {auth === "checking" && <PageState title="正在验证工作台授权…" />}
    {auth === "error" && <PageState title="无法读取研究会话" description={error} kind="error">
      <button type="button" className="button secondary" onClick={reloadList}>重试</button>
    </PageState>}
    {auth === "required" && <WorkbenchAuth onAuthorized={reloadList} />}
    {auth === "authorized" && <div className="agent-layout" data-session={Boolean(sessionId)}>
      <nav className="panel agent-sessions" aria-label="研究会话">
        <header><h2>会话</h2><div className="agent-actions">
          <a className="button secondary" href="#agent">新建</a>
          <button type="button" className="button secondary" onClick={logout}>退出授权</button>
        </div></header>
        {sessions?.length === 0 && <p>暂无会话</p>}
        {sessions?.length > 0 && <ul>{sessions.map((session) => <li key={session.id}>
          <a href={sessionLink(session.id)} aria-current={sessionId === session.id ? "page" : undefined}>
            <b>{session.scope.universe}</b><small>{session.scope.as_of} · {session.created_at.slice(0, 10)}</small>
          </a>
        </li>)}</ul>}
      </nav>
      {sessionId ? <Conversation key={sessionId + branchId} sessionId={sessionId} branchId={branchId} /> : settings ?
        <CreateSession settings={settings} onCreate={created} /> : settingsError ?
          <PageState title="无法读取系统设置" kind="error" description={settingsError}>
            <button className="button secondary" onClick={retrySettings}>重试</button>
          </PageState> : <PageState title="正在读取系统设置…" />}
    </div>}
  </>;
}
