"""Shared execution records. Times are market sessions plus named phases."""
from __future__ import annotations

import argparse
from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path
from typing import Protocol

import numpy as np
import pandas as pd


@dataclass(frozen=True)
class Order:
    ticker: str
    side: str
    notional: float


@dataclass(frozen=True)
class Fill:
    order: Order
    notional: float
    price: float | None = None
    quantity: float | None = None
    reason: str | None = None


class ExecutionModel(Protocol):
    def fill(self, order: Order, market_state: dict) -> Fill: ...


class CostModel(Protocol):
    def calculate(self, fill: Fill) -> float: ...


class RiskModel(Protocol):
    def constrain(self, portfolio: dict, orders: list[Order]) -> list[Order]: ...


class PortfolioConstructor(Protocol):
    def construct(self, signals: pd.DataFrame, constraints) -> list[Order]: ...


@dataclass(frozen=True)
class ProportionalCost:
    rate: float
    sell_tax: float = 0.

    def calculate(self, fill):
        return fill.notional * self.rate + (fill.notional * self.sell_tax if fill.order.side == "sell" else 0.)


class ExposureLimit:
    def constrain(self, portfolio, orders):
        gross = sum(order.notional for order in orders)
        limit = portfolio["gross_limit"]
        if gross <= limit + 1e-12:
            return orders
        return [Order(order.ticker, order.side, order.notional * limit / gross) for order in orders]


class LabelExecution:
    def fill(self, order, market_state):
        return Fill(order, order.notional)


@dataclass(frozen=True)
class OpeningExecution:
    gap_limit: float

    def fill(self, order, market_state):
        price = market_state["open"]
        previous = market_state["prior_close"]
        if not np.isfinite(price) or not np.isfinite(previous) or price <= 0 or previous <= 0:
            return Fill(order, 0., reason="missing_quote")
        gap = price / previous - 1
        if (gap if order.side == "buy" else -gap) >= self.gap_limit:
            return Fill(order, 0., reason="opening_gap")
        amount = min(order.notional, market_state["capacity"])
        return Fill(order, amount, price, amount / price, "capacity" if amount < order.notional else None)


def contract(engine, parameters, *, holding, units, costs, constraints, exposure, benchmark):
    terms = {"version": 1, "engine": engine, "parameters": parameters, "holding": holding,
             "units": units, "costs": costs, "constraints": constraints,
             "exposure_basis": exposure, "benchmark": benchmark,
             "clock": "session_and_phase", "return_basis": "previous_nav",
             "turnover": "traded_notional / (2 * previous_nav)"}
    encoded = json.dumps(terms, sort_keys=True, allow_nan=False, separators=(",", ":"))
    return terms | {"sha256": sha256(encoded.encode()).hexdigest()}


def event(signal, day, phase, fill, cost):
    order = fill.order
    status = "filled"
    if fill.notional + 1e-12 < order.notional:
        status = "partial" if fill.notional else "unfilled"
    return {"signal_date": None if signal is None else str(pd.Timestamp(signal).date()),
            "signal_phase": "close" if signal is not None else None,
            "order_date": str(pd.Timestamp(day).date()), "order_phase": phase,
            "fill_date": str(pd.Timestamp(day).date()) if status != "unfilled" else None,
            "fill_phase": phase if status != "unfilled" else None,
            "ticker": order.ticker, "side": order.side, "requested_notional": order.notional,
            "filled_notional": fill.notional, "quantity": fill.quantity, "price": fill.price,
            "requested_quantity": order.notional / fill.price if fill.price else None,
            "cost": cost, "status": status, "reason": fill.reason}


def write_execution(directory: Path, policy, daily, orders, prefix=""):
    """Daily rates share one denominator. Order amounts retain native units."""
    fields = ["signal_date", "execution_date", "gross_return", "transaction_cost", "net_return",
              "turnover", "gross_exposure", "net_exposure", "benchmark_return"]
    rows = daily[fields].copy()
    if rows.empty or rows.signal_date.isna().any() or rows.execution_date.isna().any() or (rows.signal_date >= rows.execution_date).any():
        raise ValueError("Signals must precede their execution sessions")
    if not np.isfinite(rows[fields[2:]].to_numpy()).all() or rows.transaction_cost.lt(-1e-12).any():
        raise ValueError("Invalid execution metrics")
    if rows.execution_date.duplicated().any() or not np.allclose(
            rows.gross_return - rows.transaction_cost, rows.net_return, rtol=1e-9, atol=1e-12):
        raise ValueError("Execution dates or gross/cost/net reconciliation failed")
    rows["cost_drag"] = -rows.transaction_cost
    rows["gross_excess"] = rows.gross_return - rows.benchmark_return
    rows["net_excess"] = rows.net_return - rows.benchmark_return
    columns = ["signal_date", "signal_phase", "order_date", "order_phase", "fill_date", "fill_phase",
               "ticker", "side", "requested_notional", "filled_notional", "requested_quantity",
               "quantity", "price", "cost", "status", "reason"]
    ledger = pd.DataFrame(orders, columns=columns)
    ledger["unfilled_notional"] = ledger.requested_notional - ledger.filled_notional
    ledger["unfilled_quantity"] = ledger.requested_quantity - ledger.quantity
    if not ledger.empty:
        if (ledger.signal_date.isna().any() or (ledger.signal_date >= ledger.order_date).any()
                or ledger.filled_notional.lt(0).any() or ledger.unfilled_notional.lt(-1e-8).any()):
            raise ValueError("Invalid order timing or fill amount")
    totals = ledger[["cost", "filled_notional"]].astype(float).groupby(ledger.order_date).sum()
    days = pd.to_datetime(rows.execution_date).dt.strftime("%Y-%m-%d")
    if not totals.index.isin(days).all():
        raise ValueError("Order dates outside execution window")
    amounts = totals.reindex(days, fill_value=0.)
    denominator = daily["previous_nav"].to_numpy()
    if not np.isfinite(denominator).all() or (denominator <= 0).any():
        raise ValueError("Invalid previous NAV")
    if not np.allclose(amounts.cost / denominator, rows.transaction_cost, atol=1e-10, rtol=1e-8):
        raise ValueError("Order costs disagree with the daily account")
    if not np.allclose(amounts.filled_notional / denominator / 2, rows.turnover, atol=1e-10, rtol=1e-8):
        raise ValueError("Order turnover disagrees with the daily account")
    rows["previous_nav"] = daily["previous_nav"]
    rows.to_csv(directory / (prefix + "execution_daily.csv"), index=False)
    ledger.to_csv(directory / (prefix + "execution_orders.csv"), index=False)
    (directory / (prefix + "execution_policy.json")).write_text(json.dumps(policy, indent=2, allow_nan=False) + "\n")


def compare_execution(left, right):
    differences = sorted(key for key in set(left) | set(right)
                         if key != "sha256" and left.get(key) != right.get(key))
    return {"same_execution": not differences, "different_assumptions": differences}


def compare_files(control, variant):
    """Compare two policy files and their corresponding daily ledgers."""
    policies, reports = [], []
    for path in (control, variant):
        policy = json.loads(path.read_text())
        raw = {key: value for key, value in policy.items() if key != "sha256"}
        encoded = json.dumps(raw, sort_keys=True, allow_nan=False, separators=(",", ":"))
        if sha256(encoded.encode()).hexdigest() != policy.get("sha256"):
            raise ValueError("Execution policy fingerprint mismatch")
        policies.append(policy)
        daily_path = path.with_name(path.name.removesuffix("policy.json") + "daily.csv")
        reports.append(pd.read_csv(daily_path))
    result = compare_execution(*policies)
    for key in ("signal_date", "execution_date", "benchmark_return"):
        if not reports[0][key].equals(reports[1][key]):
            result["different_assumptions"].append(key)
    result["comparable"] = not result["different_assumptions"]
    if result["comparable"]:
        fields = ["gross_return", "transaction_cost", "net_return", "turnover", "gross_exposure", "net_exposure"]
        result["mean_daily_delta"] = (reports[1][fields] - reports[0][fields]).mean().to_dict()
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Compare execution policies and matched daily ledgers")
    parser.add_argument("control", type=Path)
    parser.add_argument("variant", type=Path)
    args = parser.parse_args()
    print(json.dumps(compare_files(args.control, args.variant), indent=2, allow_nan=False))
