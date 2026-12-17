import {useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState} from "react";
import {createRoot} from "react-dom/client";
import {pages, postJson, request} from "./shared";
import Overview from "./overview";
import Workflow from "./workflow";
import Results from "./results";
import Runs from "./runs";
import Settings from "./settings";
import Miner from "./miner";
import ResearchAgent from "./research-agent";
import Factors from "./factors";
import Backtest from "./backtest";
import {DataResources, RunHistory} from "./resources";

const icons = {
  overview: "M2 2h5v5H2zM9 2h5v5H9zM2 9h5v5H2zM9 9h5v5H9z",
  miner: "M2 8a6 6 0 1 1 2 4.5M2 4v4h4",
  agent: "M2 3h12v8H7l-3 3v-3H2zM5 7h6",
  factors: "M3 2h10v12H3zM5 5h6M5 8h6M5 11h4",
  backtest: "M2 2v12h12M4 10l3-3 3 2 4-5",
  workflow: "M2 2h5v4H2zM9 10h5v4H9zM4.5 6v6H9",
  results: "M2 2v12h12M5 12V8m4 4V5m4 7V3",
  runs: "M2 3h12v10H2zM4 6l2 2-2 2m4 0h3",
  history: "M8 2a6 6 0 1 1 0 12A6 6 0 0 1 8 2Zm0 3v3l2 1.5",
  data: "M2.5 4c0-3 11-3 11 0s-11 3-11 0Zm0 0v8c0 3 11 3 11 0V4M2.5 8c0 3 11 3 11 0",
  settings: "M8 2v2m0 8v2M2 8h2m8 0h2M4 4l1 1m6 6 1 1m0-8-1 1m-6 6-1 1M11 8a3 3 0 1 1-6 0 3 3 0 0 1 6 0Z",
  layout: "M2 3h12v10H2zM6 3v10",
  chevron: "m5 6 3 3 3-3",
};

const navigation = [
  ["工作台", ["overview", "workflow"]],
  ["因子研究", ["agent", "miner", "factors"]],
  ["策略验证", ["backtest", "results"]],
  ["任务与资源", ["runs", "history", "data"]],
  ["系统", ["settings"]],
];

function readRoute() {
  const [destination, query] = location.hash.slice(1).split("?", 2);
  return {page: Object.hasOwn(pages, destination) ? destination : "overview", query: new URLSearchParams(query)};
}

function Icon({name}) {
  return <svg className="icon" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.25"
    strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d={icons[name]} /></svg>;
}

function Sidebar({page, collapsed, setCollapsed, running, connection}) {
  const [closed, setClosed] = useState({});
  const [mobileOpen, setMobileOpen] = useState(false);
  const mobileToggle = useRef(null);
  const [narrow, setNarrow] = useState(() => matchMedia("(max-width: 44rem)").matches);

  useEffect(() => {
    const viewport = matchMedia("(max-width: 44rem)");
    function update() {
      setNarrow(viewport.matches);
      setMobileOpen(false);
    }
    viewport.addEventListener("change", update);
    return () => viewport.removeEventListener("change", update);
  }, []);
  useEffect(() => {
    setMobileOpen(false);
    const group = navigation.find(([, links]) => links.includes(page))?.[0];
    setClosed((current) => current[group] ? {...current, [group]: false} : current);
  }, [page]);

  return (
    <aside className="sidebar" data-mobile-open={mobileOpen} onKeyDown={(event) => {
      if (event.key === "Escape" && mobileOpen) {
        setMobileOpen(false);
        mobileToggle.current.focus();
      }
    }}>
      <div className="sidebar-header">
        <a className="brand" href="#overview" aria-label="AlphaX 研究总览">
          <span className="brand-icon" aria-hidden="true">α</span>
          <span className="brand-text">Alpha<span className="brand-x">X</span><small>量化研究工作台</small></span>
        </a>
        <button className="icon-button rail-toggle" type="button" aria-label={collapsed ? "展开侧边栏" : "折叠侧边栏"}
          title={collapsed ? "展开侧边栏" : "折叠侧边栏"} aria-controls="workbench-nav" aria-expanded={!collapsed} onClick={() => setCollapsed(!collapsed)}><Icon name="layout" /></button>
        <button className="icon-button mobile-nav-toggle" ref={mobileToggle} type="button" aria-label="工作台导航" aria-expanded={mobileOpen}
          aria-controls="workbench-nav" onClick={() => setMobileOpen(!mobileOpen)}><Icon name="layout" /></button>
      </div>
      <nav id="workbench-nav" aria-label="工作台导航">
        {navigation.map(([group, links], index) => {
          const isOpen = collapsed && !narrow || !closed[group];
          const groupId = `nav-group-${index}`;
          return <div className="nav-group" key={group}>
            <button className="nav-caption" type="button" aria-expanded={isOpen} aria-controls={groupId}
              onClick={() => setClosed((current) => ({...current, [group]: isOpen}))}>{group}<Icon name="chevron" /></button>
            <div id={groupId} hidden={!isOpen}>
              {links.map((id) => <a key={id} href={"#" + id} data-page={id} title={pages[id]}
                aria-label={id === "runs" && running ? `${pages[id]}，${running} 项运行中` : pages[id]}
                aria-current={page === id ? "page" : undefined} onClick={() => setMobileOpen(false)}>
                <Icon name={id} /><span className="nav-label">{pages[id]}</span>
                {id === "runs" && running > 0 && <span className="nav-count" aria-hidden="true">{running}</span>}
              </a>)}
            </div>
          </div>;
        })}
      </nav>
      <div className="sidebar-footer" data-connection={connection} title={connection === "ready" ? "本地工作区已连接" : "本地服务连接待确认"}>
        <span aria-hidden="true" /><div>{connection === "ready" ? "本地工作区" : connection === "error" ? "服务连接中断" : "正在连接服务"}</div></div>
    </aside>
  );
}

function useJobs(page) {
  const [jobs, setJobs] = useState([]);
  const [jobError, setJobError] = useState("");
  const [jobsReady, setJobsReady] = useState(false);
  const [posting, setPosting] = useState(false);
  const [selected, setSelected] = useState({});
  const pending = useRef(null);
  const submitting = useRef(false);
  const refresh = useCallback(() => {
    if (pending.current) return pending.current;
    pending.current = request("/api/jobs").then((result) => {
      setJobs(result);
      setJobsReady(true);
      setJobError("");
    }).catch((error) => setJobError(error.message)).finally(() => { pending.current = null; });
    return pending.current;
  }, []);

  useEffect(() => {
    refresh();
    const timer = setInterval(() => { if (!document.hidden) refresh(); }, ["runs", "history", "miner", "backtest", "workflow"].includes(page) ? 1100 : 3500);
    return () => clearInterval(timer);
  }, [page, refresh]);

  const busy = posting || jobs.some(({status}) => status === "running");
  function select(scope, id) {
    setSelected((previous) => ({...previous, [scope]: id}));
  }
  async function launch(scope, payload) {
    if (submitting.current || busy) return;
    submitting.current = true;
    setPosting(true);
    try {
      const {id} = await postJson("/api/jobs", payload);
      select(scope, id);
      // If polling started before the POST completed, fetch again after it settles.
      await pending.current;
      await refresh();
      return id;
    } finally {
      submitting.current = false;
      setPosting(false);
    }
  }
  return {jobs, jobError, jobsReady, selected, select, launch, busy, refresh};
}

function App() {
  const [{page, query}, setRoute] = useState(readRoute);
  const [dashboard, setDashboard] = useState(null);
  const [dashboardError, setDashboardError] = useState("");
  const [settings, setSettings] = useState(null);
  const [settingsError, setSettingsError] = useState("");
  const [catalog, setCatalog] = useState([]);
  const [catalogLoading, setCatalogLoading] = useState(true);
  const [catalogError, setCatalogError] = useState("");
  const [factorSource, setFactorSource] = useState(null);
  const factorLibrary = page === "factors" ? query.get("library") : null;
  const requestedFactorSource = useMemo(() => factorLibrary ? {id: factorLibrary} : factorSource, [factorLibrary, factorSource]);
  const catalogRequest = useRef(null);
  const settingsRequest = useRef(null);
  const heading = useRef(null);
  const jobState = useJobs(page);
  const running = jobState.jobs.filter(({status}) => status === "running").length;
  const connection = jobState.jobError ? "error" : jobState.jobsReady ? "ready" : "pending";
  const [group, destinations] = navigation.find(([, links]) => links.includes(page));
  const [collapsed, setCollapsed] = useState(() => {
    try { return localStorage.getItem("alphax-nav-collapsed") === "true"; } catch { return false; }
  });
  const [compact, setCompact] = useState(() => {
    try { return localStorage.getItem("alphax-compact") === "true"; } catch { return false; }
  });

  useEffect(() => {
    try {
      localStorage.setItem("alphax-nav-collapsed", String(collapsed));
      localStorage.setItem("alphax-compact", String(compact));
    } catch { /* Storage is optional. */ }
  }, [collapsed, compact]);

  useEffect(() => {
    function navigate() {
      setRoute(readRoute());
    }
    window.addEventListener("hashchange", navigate);
    return () => window.removeEventListener("hashchange", navigate);
  }, []);
  const loadDashboard = useCallback(() => {
    setDashboardError("");
    request("/api/dashboard").then((data) => {
      setDashboard(data);
    }).catch((error) => setDashboardError(error.message));
  }, []);
  useEffect(loadDashboard, [loadDashboard]);
  useLayoutEffect(() => {
    document.title = "AlphaX · " + pages[page];
    heading.current.focus({preventScroll: true});
    window.scrollTo(0, 0);
  }, [page]);

  const loadSettings = useCallback(() => {
    if (settingsRequest.current) return;
    setSettingsError("");
    settingsRequest.current = request("/api/settings").then((value) => {
      setSettings(value);
    }).catch((error) => setSettingsError(error.message))
      .finally(() => { settingsRequest.current = null; });
  }, []);
  useEffect(() => {
    if (!settings && ["settings", "agent", "miner", "backtest"].includes(page)) loadSettings();
  }, [page, settings, loadSettings]);

  const loadFactors = useCallback(() => {
    if (catalogRequest.current) return catalogRequest.current;
    setCatalogLoading(true);
    setCatalogError("");
    catalogRequest.current = request("/api/factors").then(setCatalog)
      .catch((error) => setCatalogError(error.message))
      .finally(() => { catalogRequest.current = null; setCatalogLoading(false); });
    return catalogRequest.current;
  }, []);

  useEffect(() => {
    if (page === "factors" || page === "backtest") loadFactors();
  }, [page, loadFactors]);

  const [theme, setTheme] = useState(() => {
    try {
      const saved = localStorage.getItem("alphax-theme");
      if (["light", "dark"].includes(saved)) return saved;
    } catch {
      // The system preference is available when browser storage is disabled.
    }
    return "system";
  });
  useLayoutEffect(() => {
    const root = document.documentElement;
    const scheme = matchMedia("(prefers-color-scheme: dark)");
    let frame;
    function pauseTransitions() {
      root.dataset.themeChanging = "";
      cancelAnimationFrame(frame);
      frame = requestAnimationFrame(() => {
        frame = requestAnimationFrame(() => { delete root.dataset.themeChanging; });
      });
    }
    pauseTransitions();
    root.dataset.theme = theme;
    try { localStorage.setItem("alphax-theme", theme); } catch { /* Storage is optional. */ }
    if (theme === "system") scheme.addEventListener("change", pauseTransitions);
    return () => {
      scheme.removeEventListener("change", pauseTransitions);
      cancelAnimationFrame(frame);
      delete root.dataset.themeChanging;
    };
  }, [theme]);

  return (
    <div className="app" data-page={page} data-nav-collapsed={collapsed} data-compact={compact}>
      <a className="skip-link" href="#main-content" onClick={(event) => { event.preventDefault(); heading.current.focus(); }}>跳到主内容</a>
      <Sidebar page={page} collapsed={collapsed} setCollapsed={setCollapsed} running={running} connection={connection} />
      <main aria-label={pages[page]}>
        <header className="topbar">
          <nav className="breadcrumb" aria-label="当前位置">
            {page === destinations[0] ? <span>{group}</span> : <a href={`#${destinations[0]}`}>{group}</a>}
            <span className="breadcrumb-divider" aria-hidden="true">/</span>
            <strong id="breadcrumb" aria-current="page">{pages[page]}</strong>
          </nav>
          <div className="topbar-actions">
            <a className="task-indicator" href="#runs" data-running={running > 0}><i aria-hidden="true" />
              <span role="status">{connection === "error" ? "执行状态不可用" : connection === "pending" ? "读取执行状态…" :
                running ? `${running} 项运行中` : "任务空闲"}</span></a>
            <button className="button secondary density-toggle" type="button" aria-pressed={compact}
              onClick={() => setCompact(!compact)}>紧凑</button>
            <label className="theme-picker"><span>主题</span><select aria-label="界面主题" value={theme} onChange={(event) => setTheme(event.target.value)}>
              <option value="system">跟随系统</option><option value="light">浅色</option><option value="dark">深色</option>
            </select></label>
          </div>
        </header>
        <div className="content" id="main-content" tabIndex={-1} ref={heading}>
          <div hidden={page !== "overview"}><Overview data={dashboard} error={dashboardError} reload={loadDashboard} jobs={jobState.jobs}
            onLibrary={(id) => setFactorSource({id})} /></div>
          {page === "workflow" && <Workflow jobs={jobState.jobs} jobError={jobState.jobError} requestedStudy={query.get("study")} />}
          <div hidden={page !== "results"}><Results data={dashboard} error={dashboardError} reload={loadDashboard}
            experiment={query.get("experiment")} /></div>
          <div hidden={page !== "runs"}><Runs {...jobState} active={page === "runs"} requestedJob={page === "runs" ? query.get("job") : null}
            defaultKind={page === "runs" && ["preflight", "smoke"].includes(query.get("kind")) ? query.get("kind") : "demo"} /></div>
          {page === "history" && <RunHistory {...jobState} />}
          {page === "data" && <DataResources />}
          <div hidden={page !== "settings"}><Settings settings={settings} error={settingsError} retry={loadSettings} onSave={setSettings}
            showData={page === "settings" && query.get("section") === "data"} /></div>
          <div hidden={page !== "miner"}><Miner {...jobState} active={page === "miner"}
            requestedJob={page === "miner" ? query.get("run") : null} settings={settings} settingsError={settingsError}
            onLibrary={(id) => setFactorSource({id})} /></div>
          {page === "agent" && <ResearchAgent sessionId={query.get("session")} branchId={query.get("branch") || "main"} settings={settings}
            settingsError={settingsError} retrySettings={loadSettings} />}
          <div hidden={page !== "factors"}><Factors catalog={catalog} loading={catalogLoading} error={catalogError}
            reload={loadFactors} requestedSource={requestedFactorSource} /></div>
          <div hidden={page !== "backtest"}><Backtest {...jobState} active={page === "backtest"}
            requestedRun={page === "backtest" ? query.get("run") : null}
            requestedLibrary={page === "backtest" ? query.get("library") : null}
            settings={settings} settingsError={settingsError} catalog={catalog} catalogLoading={catalogLoading} catalogError={catalogError} /></div>
        </div>
      </main>
    </div>
  );
}

createRoot(document.getElementById("root")).render(<App />);
