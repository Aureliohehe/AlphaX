import {Comparison, HoldoutTable} from "./dashboard";

export default function Results({data}) {
  return (
    <section id="results" data-view>
      <div className="page-heading"><div><h1>实验对照</h1><p>比较加入一个新指标前后的表现，以及交易成本翻倍时的结果。</p></div></div>
      <article className="panel section-panel"><div className="panel-head"><div><h2>原方案与加入新指标后的方案</h2><p>每周运行的 XGBoost 模型加入一个描述股价波动的指标。</p></div></div><div id="comparison"><Comparison pair={data.paired} /></div></article>
      <article className="panel section-panel"><div className="panel-head"><div><h2>四因子策略的独立检验</h2><p>使用未参与训练的 485 个交易日。</p></div></div><div id="holdout-table"><HoldoutTable holdout={data.holdout} /></div></article>
    </section>
  );
}
