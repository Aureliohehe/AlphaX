import {useDeferredValue, useEffect, useMemo, useRef, useState} from "react";
import {format, grades, integer, LibraryOptions, PageHeading, PageState, Pagination, Table} from "./shared";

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
      matches.push({factor, library: library.name, key: library.id + ":" + factor.id});
    }
  }
  return matches;
}

export default function Factors({catalog, loading, error, reload, requestedSource}) {
  const [search, setSearch] = useState("");
  const [source, setSource] = useState("");
  const [grade, setGrade] = useState("");
  const [page, setPage] = useState(0);
  const [sort, setSort] = useState(null);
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
  const ordered = useMemo(() => {
    if (!sort) return matches;
    const field = {0: "id", 3: "rank_ic", 4: "icir"}[sort.column];
    const direction = sort.order === "ascending" ? 1 : -1;
    return [...matches].sort(({factor: a}, {factor: b}) => {
      const x = a[field], y = b[field];
      if (x == null || y == null) return Number(x == null) - Number(y == null);
      return direction * (typeof x === "string" ? x.localeCompare(y) : x - y);
    });
  }, [matches, sort]);
  const pageCount = Math.max(1, Math.ceil(matches.length / pageSize));
  const currentPage = Math.min(page, pageCount - 1);
  const pageRows = ordered.slice(currentPage * pageSize, (currentPage + 1) * pageSize);
  useEffect(() => {
    if (page !== currentPage) setPage(currentPage);
  }, [page, currentPage]);

  function filter(setter) {
    return (event) => {
      setter(event.target.value);
      setPage(0);
    };
  }
  function sortBy(column) {
    setSort((previous) => ({column, order: previous?.column === column ?
      previous.order === "ascending" ? "descending" : "ascending" : column === 0 ? "ascending" : "descending"}));
    setPage(0);
  }
  function reset() {
    setSearch("");setSource("");setGrade("");setSort(null);setPage(0);
  }

  return (
    <section id="factors" data-view>
      <PageHeading title="因子库" description="检索因子定义、准入统计与研究来源。">
        <button className="button secondary" type="button" disabled={loading} onClick={reload}>{loading ? "正在读取…" : "刷新因子库"}</button>
      </PageHeading>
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
        {error && <PageState kind="error" title="无法刷新因子库" description={error} />}
        {!loading && !error && requestedSource?.id && !catalog.some(({id}) => id === requestedSource.id) &&
          <p className="note warning">当前扫描范围内找不到链接指定的因子库。可在数据管理核对扫描目录。</p>}
        {matches.length > 0 && <p id="factor-state" className="table-count" role="status">{loading ? "正在刷新 · " : ""}{integer(matches.length)} 条因子记录</p>}
        <div id="factor-table">{matches.length ? <Table headers={["因子", "筛选结果", "公式", "Rank IC", "ICIR", "研究来源"]}
          numeric={[3, 4]} sort={sort} onSort={{0: () => sortBy(0), 3: () => sortBy(3), 4: () => sortBy(4)}}
          rowKeys={pageRows.map(({key}) => key)} rows={pageRows.map(({factor, library}) => [
            <code className="factor-id">{factor.id}</code>,
            <span className="run-state" data-state={factor.grade === "strict" ? "passed" : factor.grade === "unadmitted" ? "risk" : undefined}>{grades[factor.grade]}</span>,
            <code>{factor.expression}</code>, format(factor.rank_ic, 4), format(factor.icir, 3),
            <div className="factor-source"><span>{library}</span>{factor.hypothesis && <details>
              <summary aria-label={`研究假设 · ${factor.id}`}>研究假设</summary><p>{factor.hypothesis}</p>
            </details>}</div>,
          ])} /> : loading ? <PageState kind="loading" title="正在扫描本地因子库…" /> :
          !error && (catalog.length ? <PageState title="没有符合条件的因子" description="试试缩短关键词或更改筛选条件。">
            <button className="button secondary" type="button" onClick={reset}>清除筛选</button></PageState> :
            <PageState title="扫描目录内暂无因子记录" description="可开始因子挖掘，或检查因子库扫描目录。">
              <a className="button secondary" href="#miner">开始因子挖掘</a><a className="text-link" href="#data">检查数据源</a>
            </PageState>)}</div>
        <Pagination page={currentPage} count={pageCount} onChange={setPage} label="因子分页" />
      </article>
    </section>
  );
}
