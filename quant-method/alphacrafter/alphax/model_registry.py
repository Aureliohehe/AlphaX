"""Fixed prediction families and preregistered walk-forward fits for factor pools."""

from importlib.metadata import PackageNotFoundError, version

import numpy as np
import pandas as pd
from .miner_memory import digest


class ModelRegistry:
    # Discrete choices bound both runtime and the registered hypothesis space.
    families = {
        "ridge": {"penalty": (.001, .01, .1, 1.), "loss": ("squared_error",)},
        "xgboost": {"max_depth": (2, 3, 4), "n_estimators": (25, 50, 100),
                    "learning_rate": (.03, .1), "loss": ("squared_error", "pseudo_huber")},
    }

    @classmethod
    def register(cls, specs, baseline):
        if not isinstance(specs, list) or not 1 <= len(specs) <= 8:
            raise ValueError("Register one to eight model specifications")
        result = {}
        for spec in specs:
            keys = {"id", "family", "features", "target", "sample_weight", "lookback", "refit_every", "params", "preprocess_sessions"}
            if not isinstance(spec, dict) or set(spec) - keys or not {"id", "family"} <= spec.keys():
                raise ValueError("Unknown or missing model specification fields")
            name, family = spec["id"], spec["family"]
            if not isinstance(name, str) or not name.strip() or len(name) > 80 or name in result:
                raise ValueError("Each model needs a unique short id")
            if not isinstance(family, str) or family not in cls.families:
                raise ValueError("Unknown registered model family")
            features = spec.get("features", list(baseline))
            if (not isinstance(features, list) or not features or
                    any(not isinstance(f, str) or f not in baseline for f in features) or
                    len(set(features)) != len(features)):
                raise ValueError("Model features must be distinct baseline factor IDs")
            choices = cls.families[family]
            params = spec.get("params", {})
            if not isinstance(params, dict) or params.keys() - choices.keys():
                raise ValueError("Unknown model parameter")
            params = {k: params.get(k, allowed[0]) for k, allowed in choices.items()}
            if any(type(v) is not type(choices[k][0]) or v not in choices[k] for k, v in params.items()):
                raise ValueError("Parameter outside registered choices")
            target = spec.get("target", "rank")
            weight = spec.get("sample_weight", "uniform")
            if target not in ("rank", "raw") or weight not in ("uniform", "equal_session"):
                raise ValueError("Unknown training target or weighting policy")
            lookback, refit = spec.get("lookback"), spec.get("refit_every")
            preprocess = spec.get("preprocess_sessions")
            for value in (lookback, refit, preprocess):
                if value is not None and (type(value) is not int or not 1 <= value <= 1260):
                    raise ValueError("Training windows must be positive session counts up to 1260")
            package = "xgboost" if family == "xgboost" else "numpy"
            try:
                engine = version(package)
            except PackageNotFoundError as exc:
                raise ValueError(f"Install {package} before registering this model") from exc
            result[name] = dict(preprocess_sessions=preprocess, family=family, features=sorted(features), params=params, target=target,
                                sample_weight=weight, lookback=lookback, refit_every=refit, engine_version=engine)
        return result

    @staticmethod
    def predict(spec, train, y, score, dates):
        weights = np.ones(len(y))
        if spec["sample_weight"] == "equal_session":
            weights = 1. / dates.groupby(dates).transform("size").to_numpy()
            weights /= weights.mean()
        params = spec["params"]
        x = train.to_numpy(dtype=float)
        if spec["family"] == "ridge":
            mean = np.average(x, axis=0, weights=weights)
            intercept = np.average(y, weights=weights)
            centered = x - mean
            weighted = centered.T * (weights / weights.sum())
            gram = weighted @ centered + params["penalty"] * np.eye(x.shape[1])
            coef = np.linalg.solve(gram, weighted @ (y - intercept))
            values = intercept + (score.to_numpy() - mean) @ coef
        else:
            from xgboost import XGBRegressor

            objective = {"squared_error": "reg:squarederror", "pseudo_huber": "reg:pseudohubererror"}
            model = XGBRegressor(**{k: v for k, v in params.items() if k != "loss"},
                                 objective=objective[params["loss"]], random_state=42, n_jobs=1,
                                 tree_method="hist")
            model.fit(x, y.to_numpy(), sample_weight=weights)
            values = model.predict(score.to_numpy())
        return pd.Series(values, index=score.index)


def walk_forward(spec, ranks, target, dates, ends, train_mask, development_days, sessions, baseline, candidate):
    package = "xgboost" if spec["family"] == "xgboost" else "numpy"
    if version(package) != spec["engine_version"]:
        raise ValueError("Registered model engine version changed")
    predictions = {role: pd.Series(np.nan, index=dates.index) for role in ("control", "variant")}
    audit = []
    sessions = pd.DatetimeIndex(sessions)
    interval = spec["refit_every"] or len(sessions)
    for offset in range(0, len(sessions), interval):
        block = sessions[offset:offset + interval]
        # The gap between the original development and confirmation windows is excluded.
        eligible = train_mask | dates.isin(sessions[:offset])
        eligible &= ends.lt(block[0])
        if spec["lookback"]:
            eligible_days = development_days.append(sessions[:offset])
            eligible &= dates.isin(eligible_days[-spec["lookback"]:])
        fit = ranks.loc[eligible & target.notna()]
        score = ranks.loc[dates.isin(block)]
        audit.append({"first_signal": block[0].date().isoformat(), "training_rows": len(fit),
                      "first_training_signal": dates.loc[fit.index].min().date().isoformat() if len(fit) else None,
                      "last_label_end": ends.loc[fit.index].max().date().isoformat() if len(fit) else None})
        if len(fit) <= len(ranks.columns) or dates.loc[fit.index].nunique() < 2 or score.empty:
            continue
        y = target.loc[fit.index]
        fit_dates = dates.loc[fit.index]
        if spec["target"] == "rank":
            y = y.groupby(fit_dates).rank(pct=True) - .5
        if spec.get("preprocess_sessions"):
            days = development_days.append(sessions[:offset])[-spec["preprocess_sessions"]:]
            history = ranks.loc[dates.isin(days)]
            if history.empty:
                continue
            mean = history.mean()
            scale = history.std(ddof=0).replace(0, 1.)
            state = {"mean": mean.to_dict(), "scale": scale.to_dict(), "features": list(ranks.columns),
                     "start": days[0].date().isoformat(), "end": days[-1].date().isoformat(),
                     "rows_sha256": digest(history.index.tolist())}
            audit[-1]["preprocessor"] = state | {"sha256": digest(state)}
            fit = (fit - mean) / scale
            score = (score - mean) / scale
        roles = {"control": baseline}
        if candidate is not None:
            roles["variant"] = [*baseline, candidate]
        for role, inputs in roles.items():
            predictions[role].loc[score.index] = ModelRegistry.predict(spec, fit[inputs], y, score[inputs], fit_dates)
    return predictions, audit
