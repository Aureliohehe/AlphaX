import {useDeferredValue, useEffect, useMemo, useRef, useState} from "react";
import {format, grades, integer, LibraryOptions, Table} from "./shared";

const pageSize = 30;
export const gradeOptions = Object.entries(grades).map(([id, label]) => <option key={id} value={id}>{label}</option>);

function matchFactors(catalog, source, grade, search) {
  const matches = [];
  for (const library of catalog) {
    if (source && library.id !== source) continue;
    for (const factor of library.factors) {
      if (grade && factor.grade !== grade) continue;
      if (![factor.id, factor.expression, factor.hypothesis].some(
        (value) => value.toLocaleLowerCase().includes(search))) continue;
      matches.push([factor.id, grades[factor.grade], factor.expression, factor.hypothesis || "—",
        format(factor.rank_ic, 4), library.name]);
    }
  }
  return matches;
}

export default function Factors({catalog, loading, error, reload, requestedSource}) {
  const [search, setSearch] = useState("");
  const [source, setSource] = useState("");
  const [grade, setGrade] = useState("");
  const [page, setPage] = useState(0);
  const appliedSource = useRef(null);
  const query = useDeferredValue(search.trim().toLocaleLowerCase());

  useEffect(() => {
    if (requestedSource?.id && requestedSource !== appliedSource.current &&
        !loading && catalog.some(({id}) => id === requestedSource.id)) {
      appliedSource.current = requestedSource;
      setSource(requestedSource.id);
      setSearch("");
      setGrade("");
      setPage(0);
    } else {
      setSource((previous) => catalog.some(({id}) => id === previous) ? previous : "");
    }
  }, [catalog, loading, requestedSource]);

  const matches = useMemo(() => matchFactors(catalog, source, grade, query), [catalog, source, grade, query]);
  const pageCount = Math.max(1, Math.ceil(matches.length / pageSize));
  const currentPage = Math.min(page, pageCount - 1);
  useEffect(() => {
    if (page !== currentPage) setPage(currentPage);
  }, [page, currentPage]);

  function filter(setter) {
    return (event) => {
      setter(event.target.value);
      setPage(0);
    };
  }

  return (
    <section id="factors" data-view>
      <div className="page-heading"><div><h1>因子库</h1><p>查看已找到的指标及筛选结果，也可以按名称或研究问题查找。</p></div><button className="button secondary" type="button" disabled={loading} onClick={reload}>刷新因子库</button></div>
      <article className="panel section-panel">
        <div className="form-grid">
          <label>搜索因子<input type="search" value={search} onChange={filter(setSearch)} placeholder="名称、公式或研究问题" /></label>
          <label>实验来源<select value={source} onChange={filter(setSource)}><option value="">全部来源</option><LibraryOptions catalog={catalog} /></select></label>
          <label>筛选结果<select value={grade} onChange={filter(setGrade)}><option value="">全部结果</option>{gradeOptions}</select></label>
        </div>
        <details className="disclosure">
          <summary>怎么看筛选结果和 Rank IC？</summary>
          <p className="form-hint">筛选结果沿用各次实验的标准。Rank IC 衡量因子给股票排出的顺序，和这些股票次日实际收益排名有多接近。正值表示大体同向，负值表示大体反向。</p>
        </details>
        <p id="factor-state" role="status" data-invalid={Boolean(error)}>{error || (loading ? "正在读取因子…" : "找到 " + integer(matches.length) + " 条因子记录")}</p>
        <div id="factor-table">{matches.length ? <Table headers={["因子", "筛选结果", "公式", "研究问题", "Rank IC", "来源"]}
          rows={matches.slice(currentPage * pageSize, (currentPage + 1) * pageSize)} /> :
          !loading && !error && (catalog.length ? <p className="empty">没有符合条件的因子，试试换个关键词或筛选条件。</p> :
            <p className="empty">因子库还没有记录。<a className="text-link" href="#miner">去选一个问题开始挖掘</a></p>)}</div>
        {pageCount > 1 && <div className="form-actions">
          <button className="button secondary" type="button" disabled={currentPage === 0} onClick={() => setPage(currentPage - 1)}>上一页</button>
          <span>{currentPage + 1} / {pageCount}</span>
          <button className="button secondary" type="button" disabled={currentPage === pageCount - 1} onClick={() => setPage(currentPage + 1)}>下一页</button>
        </div>}
      </article>
    </section>
  );
}
