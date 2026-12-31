"""Map native experiment protocols to the shared ledger without path-dependent identities."""
from __future__ import annotations

from pathlib import Path

from .ledger import ExperimentSpec, attempt, digest, file_hash, source_version


def scoped_spec(kind, scope, factors, *, protocol=None, model=None, execution=None, seed=None):
    inputs = {key: item["sha256"] for key, item in scope["inputs"].items()}
    policy = {key: scope.get(key) for key in (
        "as_of", "windows", "evaluation_policy_version", "label_mode", "target_sources", "label_end_source")}
    return ExperimentSpec(inputs, dict(policy, kind=kind, **(protocol or {})),
                          [scope["market"], scope["universe"]], factors, model, execution, source_version(), seed)


def pool_attempt(manifest, identifier):
    models = manifest.get("models", {})
    spec = scoped_spec(
        "factor_pool", manifest["scope"], {k: manifest[k] for k in ("baseline", "candidates")},
        protocol={k: manifest[k] for k in ("policy", "alpha", "correction", "reference_model") if k in manifest},
        model=models or manifest["model"],
        execution={k: manifest[k] for k in ("cost_rate", "portfolio_top_k") if k in manifest},
        seed=42 if any(m["family"] == "xgboost" for m in models.values()) else None,
    )
    return attempt(spec, {"pool_id": identifier, "session_id": manifest["session_id"]})


def pool_results(run, report, manifest):
    models = manifest.get("models", {})
    planned = {(candidate, model) for candidate in manifest["candidates"] for model in (models or [None])}
    actual = {(test["id"], test.get("model_id")) for test in report["tests"]}
    if planned != actual or len(actual) != len(report["tests"]):
        raise ValueError("Factor pool report differs from the declared candidate/model roster")
    for item in report.get("joint_attribution", []):
        population = {k: item[k] for k in ("expected_rows", "arm_coverage", "paired_rows", "paired_sessions")}
        for name, contrast in item["contrasts"].items():
            evidence = run.evidence("joint/" + digest([item["id"], item["arms"], name]), population,
                                    item["arms"], {"candidate": item["id"], "contrast": name,
                                                   "statistics": contrast["statistics"]})
            run.decide(evidence, contrast["verdict"], "; ".join(contrast["reasons"]) or "Passed corrected test")
    for test in report["tests"] + report.get("model_comparisons", []):
        if "predictions" in test:
            run.artifacts([test["predictions"]["path"]])
        scope = [test["id"], test.get("model_id"), test.get("reference_model")]
        # Keep the independent denominator separate from the common test population.
        population = {"paired": test["confirmation"]["sample"],
                      "independent": test.get("independent", {}).get("population")}
        evidence = run.evidence(digest(scope), population, test.get("reference_model", report["baseline_pool_id"]), {
            key: test[key] for key in ("id", "model_id", "confirmation", "statistics") if key in test})
        run.decide(evidence, test["verdict"], "; ".join(test["reasons"]) or "Frozen threshold and Holm test passed")


def pipeline_attempt(config, snapshots, output, sealed):
    config = config.copy()
    config.pop("step_timeout", None)
    config.pop("final_holdout_id", None)
    execution = {key: config.pop(key) for key in ("configs", "initial_cash", "cost_rate", "annual_risk_free_rate")}
    inputs = snapshots.copy()
    candidate = inputs.pop("candidate_file", "templates")
    spec = ExperimentSpec(inputs, {"kind": "pipeline", "sealed": sealed, **config},
                          inputs.get("historical_membership", inputs["panel"]), candidate,
                          "rolling_screener", execution, source_version(), None)
    return attempt(spec, {"sealed": True} if sealed else {"output": str(output.resolve())})


def portfolio_result(run, summary, baseline):
    run.evidence("portfolio", {k: summary[k] for k in ("start", "end", "trading_days") if k in summary},
                 baseline, summary)


def cli_attempt(kind, args):
    config = {k: v for k, v in vars(args).items() if not isinstance(v, Path) and v is not None
              and k not in ("rebuild_provider",)}
    inputs = {k: file_hash(path) for k, path in vars(args).items()
              if k in ("input", "calendar", "predictions", "research_pool") and path is not None}
    if kind == "qlib":
        provider = args.provider_dir
        inputs["provider"] = digest({p.relative_to(provider).as_posix(): file_hash(p)
                                     for p in provider.rglob("*") if p.is_file()})
        config.pop("workers", None)
    protocol = {key: config.pop(key) for key in list(config)
                if key.endswith(("start", "end")) or key in ("label_column", "require_explicit_label_dates")}
    training = kind == "xgboost"
    model = config if training else {"signal_column": config.pop("signal_column", "prediction")}
    spec = ExperimentSpec(inputs, dict(protocol, kind=kind), inputs.get("provider", inputs.get("input")),
                          inputs.get("predictions", "panel_features"),
                          model,
                          None if training else config, source_version(), 42 if training else None)
    return attempt(spec, {"output": str(args.output_dir.resolve())})


def validation_attempt(family, manifests, family_id):
    first = manifests[0]
    policy = {key: family[key] for key in ("alpha", "hac_lags", "correction")}
    spec = scoped_spec("confirmation", first["scope"], [m["pair"] for m in manifests],
                       protocol=dict(policy, policy=first["policy"]))
    return attempt(spec, {"family_id": family_id, "members": family["members"],
                          "experiments": [m["experiment_id"] for m in manifests],
                          "development_attempts": family["development_attempts"]})


def validation_results(run, reports, manifests, report_path):
    if len(reports) != len(manifests):
        raise ValueError("Incomplete confirmation family")
    for report, manifest in zip(reports, manifests):
        metrics = report["metrics"]
        population = {key: metrics[key] for key in ("sample", "native_coverage", "population") if key in metrics}
        run.artifacts([report_path(report["validation_id"])])
        evidence = run.evidence(report["validation_id"], population, manifest["pair"]["control"], report)
        run.decide(evidence, report["verdict"], "; ".join(report["reasons"]) or "Passed confirmation policy")


def selection_results(run, selection, baseline):
    for i, trial in enumerate(selection["validation_results"], 1):
        evidence = run.evidence(f"selection/{i}/" + trial["name"], {
            k: trial[k] for k in ("start", "end", "trading_days")}, baseline, trial)
        chosen = selection["selected_config"] in (trial["config"], trial["name"])
        run.decide(evidence, "selected" if chosen else "not_selected",
                   "Feasibility constraints and highest feasible validation Sharpe")
