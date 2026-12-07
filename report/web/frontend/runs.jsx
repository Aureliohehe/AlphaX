import {useRef, useState} from "react";
import {paths, recipes} from "./recipes";
import {conditions, Log, statusNames} from "./shared";

export default function Runs({jobs, selected, select, busy, launch, jobError, requestedJob, defaultKind}) {
  const [error, setError] = useState("");
  const [recipe, setRecipe] = useState("miner");
  const [copyState, setCopyState] = useState("");
  const code = useRef(null);
  const job = jobs.find(({id}) => id === (requestedJob ?? selected.runs)) ?? jobs[0];
  const status = jobError || (job ? conditions[job.kind] + " · " + statusNames[job.status] : "等待运行任务");
  const log = job ? "$ " + job.command + "\n\n" + job.lines.join("\n") +
    (job.exit_code === null ? "" : "\n\n退出码 " + job.exit_code) : "选择任务后，日志会显示在这里。";
  const command = [...paths, "", ...recipes[recipe].lines].join("\n");

  async function submit(event) {
    event.preventDefault();
    setError("");
    try {
      await launch("runs", {kind: new FormData(event.currentTarget).get("kind")});
      if (requestedJob) location.hash = "runs";
    } catch (err) {
      setError(err.message);
    }
  }

  async function copy() {
    try {
      await navigator.clipboard.writeText(command);
      setCopyState("已复制");
    } catch {
      const range = document.createRange();
      range.selectNodeContents(code.current);
      const selection = window.getSelection();
      selection.removeAllRanges();
      selection.addRange(range);
      setCopyState("命令已选中，可直接复制");
    }
  }

  return (
    <section id="runs" data-view>
      <div className="page-heading"><div><h1>运行中心</h1><p>用离线演示了解流程，也可以检查本机的数据和功能。</p></div></div>
      <div className="runs-grid">
        <article className="panel section-panel"><h2>本地验证</h2><p>选择要执行的检查。同一时间运行一个任务。</p>
          <form id="launch" key={defaultKind} onSubmit={submit}>
            <fieldset><legend>任务</legend>
              <label className="option"><input type="radio" name="kind" value="demo" defaultChecked={defaultKind === "demo"} /><span><b>{conditions.demo}</b><small>用示例数据体验从筛选因子到模拟交易的流程，无需密钥。</small></span></label>
              <label className="option"><input type="radio" name="kind" value="smoke" /><span><b>{conditions.smoke}</b><small>检查研究流程能否正常运行、停止和恢复。</small></span></label>
              <label className="option"><input type="radio" name="kind" value="preflight" defaultChecked={defaultKind === "preflight"} /><span><b>{conditions.preflight}</b><small>检查已配置的数据、交易日历和运行计划。</small></span></label>
            </fieldset>
            <button type="submit" className="button primary" disabled={busy}><span className="play" aria-hidden="true"></span>开始运行</button>
            <p id="launch-error" className="error" role="alert" hidden={!error}>{error}</p>
          </form>
        </article>
        <article className="panel section-panel jobs-panel"><div className="panel-head"><div><h2>执行日志</h2><p id="job-status" role="status">{status}</p></div><a className="text-link" href="#history">运行记录</a></div>{job && <label id="job-picker">任务记录 <select id="job-select" value={job.id} onChange={(event) => {
            if (requestedJob) location.hash = "runs?job=" + encodeURIComponent(event.target.value);
            select("runs", event.target.value);
          }}>
            {jobs.map(({id, kind, started}) => <option key={id} value={id}>{conditions[kind]} · {new Date(started * 1000).toLocaleTimeString("zh-CN")}</option>)}
          </select></label>}
          <Log id="job-log" aria-label="执行日志" value={log} />
          {job?.output && job.status === "passed" && <p className="technical">产物目录 {job.output}</p>}
        </article>
      </div>
      <details className="panel section-panel guide disclosure"><summary>高级用法：从命令行运行</summary>
        <label htmlFor="recipe">工作流</label><select id="recipe" value={recipe} onChange={(event) => { setRecipe(event.target.value); setCopyState(""); }}><option value="miner">DeepSeek Agent loop</option><option value="paired">周频 XGBoost 配对</option><option value="feedback">导入 XGBoost 反馈</option></select>
        <p id="recipe-hint">{recipes[recipe].hint}</p><pre id="recipe-code" ref={code} tabIndex={0}>{command}</pre><button id="copy" className="button secondary" onClick={copy}>复制命令</button><span id="copy-state" role="status">{copyState}</span>
      </details>
    </section>
  );
}
