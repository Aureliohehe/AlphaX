import {SearchRounds} from "./dashboard";

export default function Workflow({data}) {
  return (
    <section id="workflow" data-view>
      <div className="page-heading"><div><h1>研究流程</h1><p>看看系统怎样从一个问题出发，用历史数据筛选指标。</p></div></div>
      <article className="panel section-panel">
        <div className="panel-head"><h2>从问题到可检验的指标</h2></div>
        <div className="steps detailed">
          <div><b>提出指标</b><span>模型根据问题写出计算方法。</span></div>
          <div><b>用历史数据检验</b><span>系统检查公式、去掉重复项，再比较各个历史时段的表现。</span></div>
          <div><b>改进想法</b><span>模型根据检验结果调整参数，或试一个新想法。</span></div>
          <div><b>用另一段数据复核</b><span>候选确定后，用另一段数据检验是否通过筛选。</span></div>
        </div>
        <details className="disclosure" id="rounds"><summary>查看历史实验统计</summary>
          <SearchRounds search={data.search} mechanism={data.mechanism} />
        </details>
      </article>
      <article className="panel section-panel"><h2>看看新指标有没有帮助</h2><p>在同一批股票、日期和成交规则下，比较加入指标前后的收益、最大跌幅和交易频率，用结果指导下一轮研究。</p><a className="text-link" href="#results">查看对照结果</a></article>
    </section>
  );
}
