import {useState} from "react";
import {holdoutTrials} from "./dashboard";
import {delta, format, integer, PageHeading, PageState, pct, pp, Table} from "./shared";

const costs = [["1", "标准成本"], ["2", "双倍成本"]];
const plans = ["基准方案 A", "实验方案 B"];
const checkNames = [
  ["higher_net_return", "净收益提高"], ["no_worse_drawdown", "最大回撤未恶化"],
  ["no_worse_worst_year", "最差年度收益未恶化"],
];

const period = (range) => range?.join(" 至 ") ?? "未归档";
const magnitude = (value) => Number.isFinite(value) ? `${format(value * 100)} pp` : "—";
const tone = (value) => Number.isFinite(value) && value !== 0 ? value > 0 ? "good" : "risk" : undefined;

function Status({risk, children}) {
  return <span className="run-state" data-state={risk ? "risk" : undefined}>{children}</span>;
}

function Summary({title, meta, status, risk, items, conclusion, explanation}) {
  return <article className="panel section-panel experiment-summary">
    <div className="panel-head"><div><h2>{title}</h2><p>{meta}</p></div><Status risk={risk}>{status}</Status></div>
    <dl className="experiment-metrics">
      {items.map(([label, value, context, state]) => <div key={label}>
        <dt>{label}</dt><dd data-tone={state}>{value}</dd><dd className="metric-context">{context}</dd>
      </div>)}
    </dl>
    <div className="experiment-conclusion" data-tone={risk ? "risk" : undefined}>
      <strong>{conclusion}</strong><p>{explanation}</p>
    </div>
  </article>;
}

function Bars({title, unit, groups}) {
  const values = groups.flatMap(({items}) => items.map(({value}) => value)).filter(Number.isFinite);
  if (!values.length) return null;
  const step = .1;
  const min = Math.min(0, Math.floor(Math.min(...values) / step) * step);
  const max = Math.max(step, Math.ceil(Math.max(...values) / step) * step);
  const position = (value) => (value - min) / (max - min) * 100;
  const zero = position(0);
  return <figure className="panel section-panel experiment-chart">
    <figcaption><h3>{title}</h3><p>{unit === "pp" ? "单位为百分点（pp）" : "单位为百分比（%）"}</p></figcaption>
    <div className="experiment-bar-scale" aria-hidden="true">
      {Array.from({length: Math.round((max - min) / step) + 1}, (_, i) => {
        const value = min + i * step;
        return <span key={i} style={{left: `${position(value)}%`}}>{Math.round(value * 100)}</span>;
      })}
    </div>
    {groups.map(({label, items}) => <div className="experiment-bar-group" key={label}>
      <strong>{label}</strong>
      {items.map(({label, value, shade}) => <div className="experiment-bar-row" key={label}>
        <span>{label}</span>
        <div className="experiment-bar-track" style={{"--zero": `${zero}%`}} aria-hidden="true">
          {Number.isFinite(value) && <i data-shade={shade ?? tone(value)} style={{
            left: `${Math.min(zero, position(value))}%`, width: `${Math.abs(position(value) - zero)}%`,
          }} />}
        </div>
        <b>{unit === "pp" ? pp(value) : pct(value)}</b>
      </div>)}
    </div>)}
  </figure>;
}

function PairTable({rows}) {
  return <div className="table-wrap experiment-table" tabIndex={0} role="region" aria-label="因子增量详细分析">
    <table><colgroup span={1} />{costs.map(([key]) => <colgroup key={key} span={3} />)}
      <thead>
        <tr><th scope="col" rowSpan={2}>指标</th>{costs.map(([key, name]) => <th key={key} colSpan={3} scope="colgroup">{name}</th>)}</tr>
        <tr>{costs.flatMap(([key]) => [...plans, "Δ（pp）"].map((name) => <th key={key + name} scope="col">{name}</th>))}</tr>
      </thead>
      <tbody>{rows.map(({key, label, costs: values}) => <tr key={key}>
        <th scope="row">{label}</th>
        {costs.map(([cost]) => values[cost]).flatMap(({baseline, experiment, delta: change}, index) => [
          <td key={`${index}-a`}>{pct(baseline)}</td>,
          <td key={`${index}-b`}>{pct(experiment)}</td>,
          <td key={`${index}-delta`} data-tone={tone(change)}>{delta(change)}</td>,
        ])}
      </tr>)}</tbody>
    </table>
  </div>;
}

function Evidence({rows}) {
  return <section className="panel section-panel experiment-detail">
    <h3>研究准入检查</h3>
    <Table headers={["研究环节", "标准成本", "双倍成本"]} rows={rows} />
  </section>;
}

function evidenceStatus(value) {
  return <Status risk={value === false}>{value === true ? "通过" : value === false ? "未通过" : "未归档"}</Status>;
}

function PairedSnapshot({pair}) {
  const standard = pair.configurations?.["1"];
  const {variant, followup} = pair;
  const training = followup?.training;
  const parameters = [training?.core?.parameters, training?.augmented?.parameters];
  const keys = [...new Set(parameters.flatMap((value) => Object.keys(value ?? {})))].sort();
  const differing = keys.filter((key) => !Object.is(parameters[0]?.[key], parameters[1]?.[key]));
  const paramsKnown = parameters.every((value) => value && Object.keys(value).length);
  const shared = (value) => [value, value];
  const interval = standard?.rebalance_interval;
  return <section className="panel section-panel experiment-detail">
    <h3>实验配置与研究快照</h3>
    <p>训练期 {period(pair.training)} · 历史回放期 {period(pair.window)} · 同批评分样本 {integer(variant.signal_rows)} 条</p>
    {followup && <p>冻结复核期 {period(followup.evaluation_window_consumed)}</p>}
    <p><code>{variant.expression}</code></p>
    <Table headers={["历史实验控制变量", ...plans]} rows={[
      ["模型", ...shared("XGBoost")],
      ["新增因子", "—", <mark>低波动平滑因子</mark>],
      ["平滑窗口", "—", <mark>120 日</mark>],
      ["调仓周期", ...shared(Number.isFinite(interval) ? `每 ${interval} 个交易日` : "未归档")],
      ["训练样本数", integer(variant.results.core.training_rows), integer(variant.results.augmented.training_rows)],
      ["训练超参数", ...shared("历史回放汇总未单列")],
      ["股票池及数据输入", ...shared(pair.inputs?.length ? "配对回放共用输入，见归档指纹" : "未归档")],
    ]} />
    <p>{paramsKnown
      ? differing.length ? "冻结复核同时改变了训练超参数，收益差异无法单独归因于新增因子。" : "冻结复核的已归档训练超参数一致。"
      : "冻结复核的逐方案训练超参数待核验。"}</p>
    <details className="disclosure">
      <summary>实验产物与数据来源</summary>
      <p className="technical">历史回放 <code>{pair.source}/replay_summary.json</code></p>
      {followup && <p className="technical">冻结复核 <code>{followup.source}/decision.json</code></p>}
      {paramsKnown && <Table headers={["冻结复核超参数", ...plans]} rows={keys.map((key) => [
        key, ...parameters.map((parameters) => {
          const value = String(parameters[key] ?? "未归档");
          return differing.includes(key) ? <mark>{value}</mark> : value;
        }),
      ])} />}
      {pair.inputs?.length > 0 && <ul className="experiment-inputs">{pair.inputs.map(({path, sha256}) =>
        <li key={path}><code>{path.split("/").slice(-2).join("/")}</code><small>SHA-256 {sha256}</small></li>)}</ul>}
    </details>
  </section>;
}

function PairedAnalysis({pair}) {
  const {followup, comparison: rows} = pair;
  const historical = rows.find(({key}) => key === "cumulative_return").costs;
  const rejected = followup?.status === "rejected_on_frozen_evaluation";
  const bothNegative = costs.every(([key]) => followup?.net_return_delta?.[key] < 0);
  const frozenYear = followup?.evaluation_window_consumed?.[0]?.slice(0, 4);
  const frozenLabel = frozenYear ? `${frozenYear} 年冻结复核` : "冻结复核";
  const historicalLabel = `${pair.window[0].slice(0, 4)}–${pair.window[1].slice(0, 4)} 年历史回放`;
  return <>
    <Summary title="低波动平滑因子增量实验" meta={`XGBoost · 因子增量实验 · 实验 ID ${pair.source}`}
      status={rejected ? "样本外验证未通过" : followup ? "已有样本外复核" : "样本外结果待核验"} risk={rejected}
      items={[
        ...costs.map(([key, label]) => [`历史 · ${label}净收益 Δ`, pp(historical[key].delta), historicalLabel, tone(historical[key].delta)]),
        ...costs.map(([key, label]) => {
          const value = followup?.net_return_delta?.[key];
          return [`样本外 · ${label}净收益 Δ`, pp(value), frozenLabel, tone(value)];
        }),
      ]}
      conclusion={rejected ? "历史收益提升未得到样本外验证支持" : "查看历史与冻结复核的配对证据"}
      explanation={rejected && bothNegative ? `${frozenLabel}中，新增因子后两档成本的净收益均低于基准方案。`
        : followup ? `独立复核期 ${period(followup.evaluation_window_consumed)}。` : "历史结果来自已观察过的回放窗口，独立验证结果尚未归档。"} />
    <div className="experiment-charts">
      <Bars title="历史累计净收益对照" unit="percent" groups={costs.map(([key, label]) => ({label, items: [
        {label: plans[0], value: historical[key].baseline, shade: "baseline"},
        {label: plans[1], value: historical[key].experiment, shade: "experiment"},
      ]}))} />
      <Bars title="历史与样本外净收益变化" unit="pp" groups={costs.map(([key, label]) => ({label, items: [
        {label: "历史回放", value: historical[key].delta},
        {label: "样本外复核", value: followup?.net_return_delta?.[key]},
      ]}))} />
    </div>
    <section className="panel section-panel experiment-detail">
      <h3>因子增量详细分析</h3>
      <p>Δ 为实验方案 B 减去基准方案 A，以未舍入指标统一计算。回撤为负值，正 Δ 表示跌幅收窄。</p>
      <PairTable rows={rows} />
    </section>
    <Evidence rows={[
      ...checkNames.map(([key, label]) => [`历史 · ${label}`, ...costs.map(([cost]) => evidenceStatus(pair.variant.robustness?.checks?.[cost]?.[key]))]),
      ...checkNames.map(([key, label]) => [`样本外 · ${label}`, ...costs.map(([cost]) => evidenceStatus(followup?.paired_checks?.checks?.[cost]?.[key]))]),
    ]} />
    <PairedSnapshot pair={pair} />
  </>;
}

function DrawdownGate({impact}) {
  const {drawdown, drawdown_limit: limit} = impact;
  const ceiling = Math.ceil(Math.max(limit, ...Object.values(drawdown).map(({magnitude}) => magnitude ?? 0)) * 100 + 1) / 100;
  return <section className="panel section-panel experiment-detail">
    <h3>最大回撤阈值检验</h3>
    <p>筛选要求最大跌幅严格小于 {pct(limit)}。双倍成本仅上调佣金与滑点。</p>
    <div className="experiment-risk">
      {costs.map(([key, label]) => {
        const {magnitude: value, excess} = drawdown[key];
        const failed = Number.isFinite(value) && value >= limit;
        const status = Number.isFinite(value) ? failed ? excess > 0 ? `超限 ${magnitude(excess)}` : "触及上限" : "满足阈值" : "未归档";
        return <div className="experiment-risk-row" key={key}>
          <span>{label}</span>
          <div className="experiment-risk-track" aria-hidden="true" style={{"--threshold": `${limit / ceiling * 100}%`}}>
            <i data-tone={failed ? "risk" : "good"} style={{width: `${(value ?? 0) / ceiling * 100}%`}} />
          </div>
          <b>{pct(value)}</b><Status risk={failed}>{status}</Status>
        </div>;
      })}
    </div>
  </section>;
}

function HoldoutAnalysis({holdout, standard, stress}) {
  const impact = holdout.cost_impact;
  const risks = Object.values(impact.drawdown).filter(({magnitude}) => Number.isFinite(magnitude) && magnitude >= impact.drawdown_limit).length;
  const sharpe = `${format(standard.sharpe)} → ${format(stress.sharpe)}`;
  return <>
    <Summary title="四因子策略独立验证"
      meta={`未参与训练的 ${integer(standard.trading_days)} 个交易日 · ${standard.start} 至 ${standard.end}`}
      status={risks ? "回撤阈值未通过" : "独立验证已归档"} risk={risks > 0}
      items={[
        ["累计净收益", pct(standard.cumulative_return), "标准成本", tone(standard.cumulative_return)],
        ["年化净收益", pct(standard.annualized_return), "标准成本"],
        ["夏普比率", format(standard.sharpe), "标准成本"],
        ["最大回撤", pct(standard.max_drawdown), `${pct(impact.drawdown_limit)} 筛选上限`,
          impact.drawdown["1"].magnitude >= impact.drawdown_limit ? "risk" : undefined],
      ]}
      conclusion={risks === 2 ? "两档成本均未满足最大回撤筛选要求" : risks === 1 ? "一档成本未满足最大回撤筛选要求" : "查看两档成本的风险检验结果"}
      explanation={holdout.admitted === false ? "这是冻结策略的独立研究结果。策略未获正式准入。" : "以下列出已归档的成本与风险证据。"} />
    <div className="experiment-charts">
      <DrawdownGate impact={impact} />
      <section className="panel section-panel experiment-detail">
        <h3>四因子策略 · 成本压力测试</h3>
        <p className="experiment-cost-line"><span>标准成本 <b>{pct(standard.cumulative_return)}</b></span><span>双倍成本 <b>{pct(stress.cumulative_return)}</b></span></p>
        <Table headers={["成本变化指标", "结果"]} rows={[
          ["累计净收益损耗", magnitude(impact.return_loss)], ["累计净收益保留率", pct(impact.retention)],
          ["夏普比率（标准 → 双倍）", sharpe], ["最大回撤恶化", magnitude(impact.drawdown_worsening)],
        ]} />
      </section>
    </div>
    <section className="panel section-panel experiment-detail">
      <h3>独立验证详细分析</h3>
      <Table headers={["指标", "标准成本", "双倍佣金与滑点"]} rows={[
        ["累计净收益", pct(standard.cumulative_return), pct(stress.cumulative_return)],
        ["年化净收益", pct(standard.annualized_return), pct(stress.annualized_return)],
        ["夏普比率", format(standard.sharpe), format(stress.sharpe)],
        ["最大回撤", pct(standard.max_drawdown), pct(stress.max_drawdown)],
        ...Object.keys(standard.calendar_year_returns ?? {}).sort().map((year) => [
          `${year} 年净收益`, pct(standard.calendar_year_returns[year]), pct(stress.calendar_year_returns?.[year]),
        ]),
      ]} />
    </section>
    <section className="panel section-panel experiment-detail">
      <h3>实验配置与研究快照</h3>
      <p>冻结策略 <code>{holdout.strategy?.name ?? "未归档"}</code> · 运行日期 {holdout.completed_at?.slice(0, 10) ?? "未归档"}</p>
      <p className="technical">实验 ID <code>{holdout.source}</code></p>
      <details className="disclosure"><summary>实验产物与数据来源</summary>
        <p className="technical"><code>{holdout.source}/summary.json</code></p>
        <p className="technical"><code>{holdout.source}/selection_frozen.json</code></p>
      </details>
    </section>
  </>;
}

export default function Results({data, experiment, error, reload}) {
  const [search, setSearch] = useState("");
  const [standard, stress] = holdoutTrials(data?.holdout);
  const entries = [
    {id: "increment", title: "低波动平滑因子增量实验", description: "因子增量 · XGBoost", source: data?.paired?.source,
      keywords: [data?.paired?.variant?.id, data?.paired?.variant?.expression],
      available: data?.paired?.comparison?.length, warning: data?.paired?.followup?.status === "rejected_on_frozen_evaluation",
      status: "样本外验证未通过"},
    {id: "holdout", title: "四因子策略独立验证", description: "独立验证 · 成本压力测试", source: data?.holdout?.source,
      keywords: [data?.holdout?.strategy?.name, ...(data?.holdout?.strategy?.groups ?? []).flat().map(([name]) => name)],
      available: standard && stress && data?.holdout?.cost_impact,
      warning: Object.values(data?.holdout?.cost_impact?.drawdown ?? {}).some(({magnitude}) => magnitude >= data.holdout.cost_impact.drawdown_limit),
      status: "回撤阈值未通过"},
  ].filter(({available}) => available);
  const active = entries.find(({id}) => id === experiment) ?? entries[0];
  const query = search.trim().toLowerCase();
  const visible = entries.filter(({title, description, source, keywords}) =>
    [title, description, source, ...keywords].join(" ").toLowerCase().includes(query));
  return <section id="results" data-view>
    <PageHeading title="实验对照" description="比较因子增量、成本压力和样本外验证。">
      {active && <button className="button secondary experiment-print" type="button" onClick={() => window.print()}>打印 / 保存 PDF</button>}
    </PageHeading>
    {data == null ? <PageState kind={error ? "error" : "loading"} title={error ? "无法加载实验归档" : "正在加载实验归档…"} description={error}>
      {error && <button className="button secondary" type="button" onClick={reload}>重试</button>}</PageState> :
      !active ? <PageState title="暂无可比较的实验归档" description="可以从研究工作流查看其他本地研究及其产物。">
        <a className="button secondary" href="#workflow">打开研究工作流</a></PageState> : <>
        <div className="experiment-library">
          <label>搜索已归档实验 <input type="search" value={search} onChange={(event) => setSearch(event.target.value)}
            placeholder="实验、因子、策略或 ID" /></label>
          <nav aria-label="实验列表" className="experiment-options">
            {visible.map(({id, title, description, warning, status}) => <a key={id} href={`#results?experiment=${id}`}
              aria-current={id === active.id ? "true" : undefined}>
              <div><strong>{title}</strong><small>{description}</small></div>
              {warning && <Status risk>{status}</Status>}
            </a>)}
          </nav>
          {!visible.length && <PageState title="没有匹配的实验" description="下方仍显示当前已选实验。">
            <button className="button secondary" type="button" onClick={() => setSearch("")}>清除搜索</button></PageState>}
        </div>
        {active.id === "increment" ? <PairedAnalysis pair={data.paired} />
          : <HoldoutAnalysis holdout={data.holdout} standard={standard} stress={stress} />}
      </>}
  </section>;
}
