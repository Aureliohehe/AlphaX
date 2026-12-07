import {useEffect, useLayoutEffect, useRef, useState} from "react";
import {PageHeading, PageState, postJson} from "./shared";

function Field({draft, onChange, ...props}) {
  return <input {...props} value={draft[props.name] ?? ""} onChange={onChange} />;
}

export default function Settings({settings, error, retry, onSave, showData}) {
  const [draft, setDraft] = useState({});
  const [key, setKey] = useState("");
  const [saving, setSaving] = useState(false);
  const [message, setMessage] = useState("");
  const [invalid, setInvalid] = useState(false);
  const [confirmClear, setConfirmClear] = useState(false);
  const pending = useRef(false);
  const dataSettings = useRef(null);
  const cancelClear = useRef(null);
  const clearKeyButton = useRef(null);
  const keyField = useRef(null);
  const restoreClearFocus = useRef(false);
  const savedValues = settings?.values;
  const dirty = Boolean(key) || Boolean(Object.keys(draft).length &&
    Object.entries(savedValues ?? {}).some(([name, value]) => String(draft[name]) !== String(value)));

  useEffect(() => {
    if (savedValues) setDraft(savedValues);
  }, [savedValues]);
  useEffect(() => {
    if (showData && settings && dataSettings.current) {
      dataSettings.current.closest("details").open = true;
      dataSettings.current.scrollIntoView({block: "nearest"});
      dataSettings.current.querySelector("input").focus({preventScroll: true});
    }
  }, [showData, Boolean(settings)]);

  useLayoutEffect(() => {
    if (!restoreClearFocus.current || saving) return;
    const target = confirmClear ? cancelClear.current : clearKeyButton.current ?? keyField.current;
    if (target) {
      target.focus();
      restoreClearFocus.current = false;
    }
  }, [confirmClear, saving]);

  function toggleClearConfirmation(open) {
    restoreClearFocus.current = true;
    setConfirmClear(open);
  }

  function change(event) {
    const {name, value} = event.target;
    setDraft((previous) => ({...previous, [name]: value}));
    setMessage("");
    setInvalid(false);
  }

  async function save(form, clearKey = false) {
    if (!settings || pending.current || (!clearKey && (!dirty || !form.reportValidity()))) return;
    const values = clearKey ? settings.values : Object.fromEntries(Object.entries(settings.values).map(([name, previous]) => [
      name, typeof previous === "number" ? Number(draft[name]) : draft[name],
    ]));
    const body = clearKey ? {api_key: ""} : {values};
    if (!clearKey && key) body.api_key = key;
    if (clearKey) restoreClearFocus.current = true;
    pending.current = true;
    setSaving(true);
    setInvalid(false);
    try {
      const saved = await postJson("/api/settings", body);
      onSave(clearKey ? {...saved, values: settings.values} : saved);
      if (!clearKey) setKey("");
      setConfirmClear(false);
      setMessage(clearKey ? "已清除界面密钥。服务环境中的密钥仍可使用。" : "设置已保存。");
    } catch (err) {
      setMessage(err.message);
      setInvalid(true);
    } finally {
      pending.current = false;
      setSaving(false);
    }
  }

  return (
    <section id="settings" data-view>
      <PageHeading title="系统设置" description="管理模型连接、本地数据和研究默认参数。" />
      {!settings && <PageState kind={error ? "error" : "loading"}
        title={error ? "无法加载设置" : "正在加载系统设置…"} description={error}>
        {error && <button type="button" className="button secondary" onClick={retry}>重试</button>}
      </PageState>}
      {settings && <form id="settings-form" className="research-form settings-form" onSubmit={(event) => {
        event.preventDefault();
        save(event.currentTarget);
      }} onInvalidCapture={(event) => {
        const details = event.target.closest("details");
        if (details) details.open = true;
      }}>
        <fieldset className="panel section-panel" disabled={saving}><legend>模型服务认证</legend>
          <label className="settings-secret">API 密钥<input ref={keyField} value={key} onChange={(event) => {
            setKey(event.target.value);setMessage("");setInvalid(false);
          }} name="api_key" type="password" maxLength={4096}
            autoComplete="new-password" aria-describedby="key-state" placeholder="粘贴模型服务提供的密钥" /></label>
          <p id="key-state" className="form-hint">{settings.has_session_key ? "正在使用界面配置的密钥。服务关闭时清除。" :
            settings.has_key ? "正在使用服务环境配置的密钥。" : "尚未配置密钥。默认模型服务为 DeepSeek。"}</p>
          <div className="form-actions" onKeyDown={(event) => {
            if (event.key === "Escape" && confirmClear && !saving) {
              event.preventDefault();
              toggleClearConfirmation(false);
            }
          }}>
            {settings.has_session_key && (!confirmClear ?
              <button type="button" ref={clearKeyButton} className="button secondary" id="remove-key" disabled={saving}
                onClick={() => toggleClearConfirmation(true)}>清除界面密钥</button> :
              <><span>清除后将使用服务环境密钥（如有）。</span><button type="button" className="button secondary"
                disabled={saving} onClick={(event) => save(event.currentTarget.form, true)}>确认清除</button>
                <button type="button" ref={cancelClear} className="button secondary" disabled={saving}
                  onClick={() => toggleClearConfirmation(false)}>取消</button></>)}
            {settings.has_key && <a className="text-link" href="#miner">打开因子挖掘</a>}
          </div>
        </fieldset>
        <details className="panel section-panel disclosure advanced-settings">
          <summary><span className="settings-summary">模型、数据与回测参数 <code>{savedValues.model}</code></span></summary>
          <fieldset className="panel section-panel" disabled={saving}><legend>模型服务</legend>
            <div className="form-grid">
              <label>模型<Field draft={draft} onChange={change} name="model" list="llm-models" required maxLength="160" placeholder="deepseek-chat" /><datalist id="llm-models"><option value="deepseek-chat"></option><option value="deepseek-reasoner"></option></datalist></label>
              <label>自定义服务地址<Field draft={draft} onChange={change} name="api_base" type="url" placeholder="https://api.deepseek.com" /></label>
            </div>
            <p className="form-hint">DeepSeek 可留空地址。自定义模型填写兼容 Chat Completions 的基础地址，例如服务的 /v1 路径。</p>
          </fieldset>
          <fieldset className="panel section-panel" ref={dataSettings} disabled={saving}><legend>数据路径</legend>
            <div className="form-grid">
              <label className="form-wide">特征面板<Field draft={draft} onChange={change} name="panel" required /></label>
              <label className="form-wide">交易日历<Field draft={draft} onChange={change} name="calendar" required /></label>
              <label className="form-wide">因子库扫描目录<Field draft={draft} onChange={change} name="library_root" required /></label>
            </div>
            <p className="form-hint">路径相对于仓库，或填写本机绝对路径。面板需包含显式标签日期。</p>
          </fieldset>
          <fieldset className="panel section-panel" disabled={saving}><legend>实验窗口与参数</legend>
            <div className="form-grid">
              <label>训练开始<Field draft={draft} onChange={change} type="date" name="train_start" required /></label>
              <label>首轮准入截点<Field draft={draft} onChange={change} type="date" name="initial_as_of" required /></label>
              <label>策略验证开始<Field draft={draft} onChange={change} type="date" name="selection_start" required /></label>
              <label>策略验证结束<Field draft={draft} onChange={change} type="date" name="selection_end" required /></label>
              <label>留出期开始<Field draft={draft} onChange={change} type="date" name="holdout_start" required /></label>
              <label>留出期结束<Field draft={draft} onChange={change} type="date" name="holdout_end" required /></label>
              <label>准入窗口（交易日）<Field draft={draft} onChange={change} type="number" name="admission_sessions" min="6" max="5000" required /></label>
              <label>最少训练交易日<Field draft={draft} onChange={change} type="number" name="min_train_sessions" min="6" max="5000" required /></label>
              <label>维护间隔（自然日）<Field draft={draft} onChange={change} type="number" name="maintenance_days" min="1" max="3650" required /></label>
              <label>特征预热交易日<Field draft={draft} onChange={change} type="number" name="warmup_sessions" min="0" max="5000" required /></label>
              <label>单边交易成本率<Field draft={draft} onChange={change} type="number" step="any" name="cost_rate" min="0" max="1" required /></label>
              <label>Agent 数量<Field draft={draft} onChange={change} type="number" name="agents" min="1" max="12" required /></label>
              <label>每轮候选预算<Field draft={draft} onChange={change} type="number" name="candidates" min="1" max="100" required /></label>
              <label>搜索轮数<Field draft={draft} onChange={change} type="number" name="rounds" min="1" max="10" required /></label>
              <label className="form-wide">策略配置（beta,gamma,nlong,nshort，最多三组，以分号分隔）<Field draft={draft} onChange={change} name="configs" required /></label>
            </div>
          </fieldset>
        </details>
        <div className="panel settings-save">
          <p id="settings-status" role={invalid ? "alert" : "status"} data-invalid={invalid}>{saving ? "正在应用设置…" :
            message ? message + (dirty && !invalid ? " 其他更改仍未保存。" : "") :
              dirty ? "有未保存的更改。" : "当前设置已同步。"}</p>
          <button type="submit" className="button primary" disabled={!dirty || saving} aria-describedby="settings-status">保存设置</button>
        </div>
      </form>}
    </section>
  );
}
