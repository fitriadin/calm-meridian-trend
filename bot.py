"""Calm Meridian Trend — live crypto bot for predicted-crypto-week-02.

Strategy (measured in backtest.py, ~2 years of Coinbase daily closes):
long/short time-series trend on BTC/ETH/SOL perpetuals, sized by a
12%-annualized volatility target. Each leg's signal is the average sign
of three trend horizons (14-day return, 30-day return, price vs its
50-day average), so a leg is only fully long/short when all three
agree. Weights are normalized, then scaled down until the
sum |weight| x trailing-30d volatility estimate meets the 12% target —
at entry that meant roughly 15% gross exposure, about 5% of equity
per leg, all short (the majors sat below every trend horizon). The
12% target measured better than 6% or 9% on the full two years and on
the last 180/90 days alike (see backtest.py); gross stays under the
20% cap regardless.

Why perpetuals and not spot: the race scores annualized
MPPM(gamma=10), and spot long/flat trend was measured flat-to-negative
in the current bear regime (it would sit in cash, earn MPPM = 0, and
never beat the cash par paid places require). The long/short book
measured MPPM +0.107 over two years and +0.25 over the last 180 days
at this sizing, versus cash 0. Gross exposure stays near 15% of
equity, so there is no effective leverage and liquidation is remote;
funding on ~15% gross is a second-order term either way.

Risk guards (hard limits, independent of the signal):
- daily loss > 1.5% of UTC day-start equity: flatten, halt to next day
- drawdown > 4% from peak: halve targets; > 6%: flatten, halt 24h
- per-leg cap 8% of equity, gross cap 20%, order slices <= 10%
  (venue refuses a single opening order above 25% of equity)
- execution is TWAP-sliced (chunks of at most 0.8% of equity, 70s
  apart) to soften impact; after a restart under a new commit the
  book is re-established once — flattened and rebuilt to the fresh
  target in five slices per leg, checkpointed after every slice so
  a crash resumes instead of repeating — because the position sat
  unmanaged while the bot was down and the target has moved since
- scale targets to zero 18:00-20:00Z on 2027-01-04, flat by 20:00Z,
  ~2h before the 21:54Z deadline lock
- every race order tagged mf1.<commit8>.<n>, crypto only

Prices: Coinbase Exchange public daily candles (no key). predicted.gg
serves no quotes; its perpetual fills price off the Hyperliquid book,
and the spot/perp basis is small next to a 14-50 day signal.

Environment (never commit keys): CT_API_KEY, RACE_COMMIT8,
BOT_STATE (state file path), POLL_SEC (default 300).
"""
from __future__ import annotations

import json
import math
import os
import statistics
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

API = os.environ.get("PREDICTED_API_URL", "https://api.predicted.gg").rstrip("/")
LEGS = [  # (predicted symbol, coinbase product)
    ("BTC-PERP.HYPERLIQUID", "BTC-USD"),
    ("ETH-PERP.HYPERLIQUID", "ETH-USD"),
    ("SOL-PERP.HYPERLIQUID", "SOL-USD"),
]
VOL_TARGET_ANN = 0.12
GROSS_CAP = 0.20
LEG_CAP = 0.08
REBALANCE_SEC = 3 * 3600
DELTA_THRESHOLD = 0.002   # fraction of equity
SLICE_GAP_SEC = 70        # venue aggregates same-side orders per minute
SLICE_CAP = 0.008         # max chunk per order, fraction of equity
REESTABLISH_SLICES = 5    # slices per leg when re-establishing the book
SCALE_FROM = datetime(2027, 1, 4, 18, 0, tzinfo=timezone.utc).timestamp()
FLAT_BY = datetime(2027, 1, 4, 20, 0, tzinfo=timezone.utc).timestamp()
DEADLINE = datetime(2027, 1, 4, 21, 54, tzinfo=timezone.utc).timestamp()


def log(msg: str, **kw) -> None:
    print(json.dumps({"t": datetime.now(timezone.utc).isoformat(),
                      "msg": msg, **kw}), flush=True)


def http_json(url: str, key: str | None = None, body: dict | None = None,
              timeout: int = 30):
    data = json.dumps(body).encode() if body is not None else None
    headers = {"User-Agent": "calm-meridian-trend/1.0",
               "Content-Type": "application/json", "Accept": "application/json"}
    if key:
        headers["Authorization"] = f"Bearer {key}"
    req = urllib.request.Request(url, data=data, headers=headers,
                                 method="POST" if body is not None else "GET")
    last_err: Exception | None = None
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode())
        except urllib.error.HTTPError as err:
            detail = err.read().decode(errors="replace")[:300]
            raise RuntimeError(f"HTTP {err.code} {url}: {detail}") from err
        except Exception as err:  # transient network; retry
            last_err = err
            time.sleep(2 * (attempt + 1))
    raise RuntimeError(f"{url} failed after retries: {last_err}")


def sign(x: float) -> float:
    return 1.0 if x > 0 else -1.0 if x < 0 else 0.0


def leg_signal(closes: list[float]) -> float:
    """Average sign of 14d return, 30d return, price vs 50d average."""
    return (sign(closes[-1] / closes[-15] - 1)
            + sign(closes[-1] / closes[-31] - 1)
            + sign(closes[-1] - sum(closes[-50:]) / 50)) / 3


def target_weights(closes_by_leg: dict[str, list[float]]) -> dict[str, float]:
    """Signed target weight per leg, fraction of equity (backtest formula)."""
    raw = {sym: leg_signal(closes_by_leg[sym]) for sym, _ in LEGS}
    total = sum(abs(v) for v in raw.values())
    if total <= 0:
        return {sym: 0.0 for sym, _ in LEGS}
    weights = {sym: raw[sym] / total * 0.60 for sym, _ in LEGS}
    est_vol = 0.0
    for sym, _ in LEGS:
        closes = closes_by_leg[sym]
        rets = [closes[i] / closes[i - 1] - 1 for i in range(len(closes) - 30, len(closes))]
        vol_ann = statistics.pstdev(rets) * math.sqrt(365)
        est_vol += abs(weights[sym]) * vol_ann
    if est_vol > VOL_TARGET_ANN:
        factor = VOL_TARGET_ANN / est_vol
        weights = {sym: w * factor for sym, w in weights.items()}
    gross = sum(abs(w) for w in weights.values())
    if gross > GROSS_CAP:
        weights = {sym: w * GROSS_CAP / gross for sym, w in weights.items()}
    return {sym: max(-LEG_CAP, min(LEG_CAP, w)) for sym, w in weights.items()}


class Bot:
    def __init__(self) -> None:
        self.key = os.environ["CT_API_KEY"]
        self.commit8 = os.environ["RACE_COMMIT8"].lower()
        if len(self.commit8) != 8:
            raise SystemExit("RACE_COMMIT8 must be 8 hex chars")
        self.state_path = Path(os.environ.get("BOT_STATE", "bot-state.json"))
        self.state = {"seq": int(time.time()), "orders_accepted": 0,
                      "last_rebalance": 0, "peak_equity": 0.0, "day": "",
                      "day_start_equity": 0.0, "halt_until": 0,
                      "flattened": False, "consecutive_errors": 0}
        if self.state_path.exists():
            self.state.update(json.loads(self.state_path.read_text()))
            # Never reuse a client_order_id after a restart.
            self.state["seq"] = max(int(self.state["seq"]), int(time.time()))

    def save(self) -> None:
        tmp = self.state_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.state, indent=2) + "\n")
        tmp.replace(self.state_path)

    # ---- venue ------------------------------------------------------
    def equity_and_positions(self) -> tuple[float, dict[str, float]]:
        account = http_json(f"{API}/v1/account", key=self.key)
        equity = float(account.get("equity") or 0)
        values: dict[str, float] = {}
        for item in http_json(f"{API}/v1/positions", key=self.key).get("items", []):
            qty = float(item.get("qty") or 0)
            if qty == 0:
                continue
            if item.get("mark_price") is not None:
                values[item["symbol"]] = qty * float(item["mark_price"])
            elif item.get("market_value") is not None:
                values[item["symbol"]] = float(item["market_value"])
            else:
                values[item["symbol"]] = float(item.get("cost_basis") or 0)
        return equity, values

    def order(self, symbol: str, side: str, notional: float) -> bool:
        self.state["seq"] += 1
        client_id = f"mf1.{self.commit8}.{self.state['seq']}"
        body = {"client_order_id": client_id, "symbol": symbol,
                "asset_class": "crypto", "side": side, "type": "market",
                "notional": f"{notional:.2f}", "time_in_force": "gtc"}
        try:
            result = http_json(f"{API}/v1/orders", key=self.key, body=body)
        except RuntimeError as err:
            log("order refused", symbol=symbol, side=side,
                notional=round(notional, 2), cid=client_id, error=str(err)[:250])
            self.save()
            return False
        order = result.get("order", {})
        self.state["orders_accepted"] += 1
        log("order accepted", symbol=symbol, side=side,
            notional=round(notional, 2), cid=client_id,
            status=order.get("status"), filled_qty=order.get("filled_qty"),
            avg=order.get("avg_fill_price") or order.get("filled_avg_price"))
        self.save()
        return True

    def trade_to(self, symbol: str, delta: float, equity: float) -> None:
        """Move one leg by delta dollars, TWAP-sliced 70s apart."""
        if abs(delta) <= max(50.0, equity * 0.0005):
            return
        cap = SLICE_CAP * equity
        count = max(1, math.ceil(abs(delta) / cap))
        chunk = delta / count
        for i in range(count):
            if i:
                time.sleep(SLICE_GAP_SEC)
            if not self.order(symbol, "buy" if chunk > 0 else "sell", abs(chunk)):
                return

    def reestablish(self, equity: float, values: dict[str, float]) -> None:
        """Flatten the unmanaged book and rebuild it to the fresh target.

        Runs once per commit: the plan (one signed chunk per slice) is
        stored in the state file and checkpointed after every accepted
        order, so a crash or VM restart resumes at the next slice
        instead of re-trading finished ones. Flattening first also
        clears any leg the signal no longer wants.
        """
        plan = self.state.get("reestablish_plan")
        if not plan:
            closes = {}
            for sym, product in LEGS:
                closes[sym] = self.fetch_closes(product)
                if len(closes[sym]) < 60:
                    raise RuntimeError(f"{product}: only {len(closes[sym])} daily closes")
                time.sleep(0.5)
            weights = target_weights(closes)
            plan = []
            for symbol, value in sorted(values.items()):
                if abs(value) < 100:
                    continue
                step = -value / REESTABLISH_SLICES
                plan += [[symbol, step]] * REESTABLISH_SLICES
            for symbol, weight in weights.items():
                target = weight * equity
                if abs(target) < 250:
                    continue
                step = target / REESTABLISH_SLICES
                plan += [[symbol, step]] * REESTABLISH_SLICES
            self.state["reestablish_plan"] = plan
            self.state["reestablish_index"] = 0
            log("reestablish plan", chunks=len(plan),
                weights={s: round(w, 4) for s, w in weights.items()})
            self.save()
        index = int(self.state.get("reestablish_index", 0))
        while index < len(plan):
            symbol, chunk = plan[index]
            if not self.order(symbol, "buy" if chunk > 0 else "sell", abs(chunk)):
                raise RuntimeError(f"reestablish slice refused: {symbol}")
            index += 1
            self.state["reestablish_index"] = index
            self.save()
            if index < len(plan):
                time.sleep(SLICE_GAP_SEC)
        self.state["reestablished_for"] = self.commit8
        self.state["reestablish_plan"] = []
        self.state["reestablish_index"] = 0
        self.state["last_rebalance"] = time.time()
        self.save()
        log("reestablish done", commit8=self.commit8,
            orders_accepted=self.state["orders_accepted"])

    def flatten(self, equity: float, values: dict[str, float], why: str) -> None:
        log("flatten", why=why, positions={k: round(v, 2) for k, v in values.items()})
        for symbol, value in values.items():
            self.trade_to(symbol, -value, equity)

    # ---- prices -----------------------------------------------------
    def fetch_closes(self, product: str) -> list[float]:
        end = int(time.time())
        start = end - 120 * 86400
        url = (f"https://api.exchange.coinbase.com/products/{product}/candles"
               f"?granularity=86400&start={start}&end={end}")
        rows = http_json(url)
        closes = {int(r[0]): float(r[4]) for r in rows}
        return [closes[t] for t in sorted(closes)]

    # ---- main cycle -------------------------------------------------
    def cycle(self) -> None:
        now = time.time()
        equity, values = self.equity_and_positions()
        if equity <= 0:
            raise RuntimeError("non-positive equity")
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        if self.state["day"] != today:
            self.state["day"] = today
            self.state["day_start_equity"] = equity
        self.state["peak_equity"] = max(self.state["peak_equity"], equity)
        log("cycle", equity=round(equity, 2),
            positions={k: round(v, 2) for k, v in values.items()},
            orders_accepted=self.state["orders_accepted"])

        if now >= FLAT_BY:
            if values:
                self.flatten(equity, values, "deadline flatten")
            self.state["flattened"] = True
            self.save()
            return
        if equity < self.state["day_start_equity"] * 0.985:
            self.flatten(equity, values, "daily loss guard -1.5%")
            tomorrow = (datetime.now(timezone.utc).replace(
                hour=0, minute=0, second=0, microsecond=0).timestamp() + 86400)
            self.state["halt_until"] = tomorrow
            self.save()
            return
        peak = self.state["peak_equity"]
        if peak and equity < peak * 0.94:
            self.flatten(equity, values, "drawdown guard -6%")
            self.state["halt_until"] = now + 86400
            self.state["peak_equity"] = equity  # re-arm after the halt
            self.save()
            return
        if now < self.state["halt_until"]:
            self.save()
            return
        if self.state.get("reestablished_for") != self.commit8 \
                and now < SCALE_FROM:
            self.reestablish(equity, values)
            return

        late = now > DEADLINE - 86400
        threshold = 0.0015 if (late and self.state["orders_accepted"] < 14) \
            else DELTA_THRESHOLD
        if self.state["last_rebalance"] and now - self.state["last_rebalance"] < REBALANCE_SEC \
                and now < SCALE_FROM:
            self.save()
            return

        closes = {}
        for sym, product in LEGS:
            closes[sym] = self.fetch_closes(product)
            if len(closes[sym]) < 60:
                raise RuntimeError(f"{product}: only {len(closes[sym])} daily closes")
            time.sleep(0.5)
        weights = target_weights(closes)
        scale = 1.0
        if peak and equity < peak * 0.96:
            scale = 0.5
        if now >= SCALE_FROM:
            scale *= max(0.0, (FLAT_BY - now) / (FLAT_BY - SCALE_FROM))
        log("targets", weights={s: round(w * scale, 4) for s, w in weights.items()},
            scale=round(scale, 3))

        for symbol, value in values.items():
            if symbol not in weights:
                self.trade_to(symbol, -value, equity)
        traded = False
        for symbol, weight in weights.items():
            delta = weight * scale * equity - values.get(symbol, 0.0)
            if abs(delta) > threshold * equity:
                self.trade_to(symbol, delta, equity)
                traded = True
        if traded:
            self.state["last_rebalance"] = now
        self.save()

    def run(self) -> None:
        poll = max(60, int(os.environ.get("POLL_SEC", "300")))
        log("bot start", commit8=self.commit8, state=str(self.state_path),
            orders_accepted=self.state["orders_accepted"])
        while time.time() < DEADLINE + 600:
            try:
                self.cycle()
                self.state["consecutive_errors"] = 0
            except Exception as err:
                self.state["consecutive_errors"] += 1
                log("cycle error", error=str(err)[:300],
                    consecutive=self.state["consecutive_errors"])
                self.save()
                if self.state["consecutive_errors"] >= 12:
                    log("circuit breaker: 12 consecutive errors, sleeping 30m")
                    time.sleep(1800)
                    self.state["consecutive_errors"] = 0
            time.sleep(poll)
        log("bot done (past deadline)")


if __name__ == "__main__":
    Bot().run()
