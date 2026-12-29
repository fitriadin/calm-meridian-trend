"""Backtest for Calm Meridian Trend (predicted-crypto-week-02).

Fetches ~2 years of real BTC/ETH/SOL daily closes from Coinbase
Exchange public candles (no key) and replays the exact signal and
sizing formula bot.py runs live, scored exactly as the race does:
annualized MPPM(gamma=10) over UTC daily returns, 365 periods/year.

Assumptions, stated plainly:
- Rebalance at each daily close, earn the next day's return
  (signal uses closes up to and including day t only).
- Cost 9.5 bps per unit of turnover: ~4.5 bps predicted.gg taker fee
  (observed on earlier entries) + 5 bps slippage allowance.
- Perpetual funding is excluded (sign flips with regime; on ~15%
  gross exposure it is a second-order term, but it is not zero).
- Spot/perp basis ignored; daily closes stand in for perp marks.

Run: python3 backtest.py   (public data, no key, stdlib only)
"""
from __future__ import annotations

import json
import math
import statistics
import urllib.request
from datetime import datetime, timedelta, timezone

PRODUCTS = ("BTC-USD", "ETH-USD", "SOL-USD")
COST_PER_TURNOVER = 0.00095  # 4.5 bps fee + 5 bps slippage


def fetch_daily(product: str, days: int = 730) -> list[float]:
    closes: dict[int, float] = {}
    end = datetime.now(timezone.utc)
    while len(closes) < days:
        start = end - timedelta(days=290)
        url = (f"https://api.exchange.coinbase.com/products/{product}/candles"
               f"?granularity=86400&start={start.isoformat()}&end={end.isoformat()}")
        req = urllib.request.Request(url, headers={"User-Agent": "calm-meridian-backtest/1.0"})
        rows = json.loads(urllib.request.urlopen(req, timeout=30).read())
        if not rows:
            break
        for row in rows:  # [time, low, high, open, close, volume]
            closes[int(row[0])] = float(row[4])
        end = start
    return [closes[t] for t in sorted(closes)][-days:]


def mppm(returns: list[float], gamma: float = 10.0) -> float:
    if not returns:
        return 0.0
    return 365 / (1 - gamma) * math.log(
        sum((1 + r) ** (1 - gamma) for r in returns) / len(returns))


def stats(returns: list[float]) -> tuple[float, float, float, float]:
    equity = peak = 1.0
    drawdown = 0.0
    for r in returns:
        equity *= 1 + r
        peak = max(peak, equity)
        drawdown = max(drawdown, 1 - equity / peak)
    return mppm(returns), equity - 1, drawdown, statistics.pstdev(returns)


def sign(x: float) -> float:
    return 1.0 if x > 0 else -1.0 if x < 0 else 0.0


def main() -> None:
    prices = {p: fetch_daily(p) for p in PRODUCTS}
    n = min(len(v) for v in prices.values())
    prices = {p: v[-n:] for p, v in prices.items()}
    rets = {p: [0.0] + [prices[p][i] / prices[p][i - 1] - 1 for i in range(1, n)]
            for p in PRODUCTS}
    print(f"{n} daily closes per leg, last BTC ${prices['BTC-USD'][-1]:,.0f} "
          f"ETH ${prices['ETH-USD'][-1]:,.0f} SOL ${prices['SOL-USD'][-1]:,.2f}")

    def ls_combo(p: str, i: int) -> float:
        c = prices[p]
        return (sign(c[i] / c[i - 14] - 1) + sign(c[i] / c[i - 30] - 1)
                + sign(c[i] - sum(c[i - 49:i + 1]) / 50)) / 3

    def spot_mom30(p: str, i: int) -> float:
        return 1.0 if prices[p][i] / prices[p][i - 30] - 1 > 0 else 0.0

    def run(signal, gross_cap: float, vol_target: float | None = None):
        weights = {p: 0.0 for p in PRODUCTS}
        daily: list[float] = []
        turnover = 0.0
        for i in range(60, n - 1):
            raw = {p: signal(p, i) for p in PRODUCTS}
            total = sum(abs(v) for v in raw.values())
            target = {p: (raw[p] / total * gross_cap if total else 0.0)
                      for p in PRODUCTS}
            if vol_target:
                est = sum(abs(target[p]) * statistics.pstdev(rets[p][i - 29:i + 1])
                          * math.sqrt(365) for p in PRODUCTS)
                if est > vol_target:
                    target = {p: target[p] * vol_target / est for p in PRODUCTS}
            traded = sum(abs(target[p] - weights[p]) for p in PRODUCTS)
            turnover += traded
            daily.append(sum(target[p] * rets[p][i + 1] for p in PRODUCTS)
                         - traded * COST_PER_TURNOVER)
            weights = target
        return daily, turnover / (len(daily) / 365)

    print(f"\n{'variant':28s} {'MPPM':>8s} {'total':>8s} {'maxDD':>7s} "
          f"{'daily sd':>9s} {'MPPM180':>8s} {'MPPM90':>8s} {'7d>0':>5s} {'turn/yr':>8s}")
    print(f"{'cash (par floor)':28s} {0.0:+8.4f} {0.0:+8.1%} {0.0:7.1%} "
          f"{0.0:9.3%} {0.0:+8.4f} {0.0:+8.4f} {'-':>5s} {'-':>8s}")
    variants = [
        ("buy & hold basket 20%", lambda p, i: 1.0, 0.20, None),
        ("spot mom30 long/flat 20%", spot_mom30, 0.20, None),
        ("LS trend combo gross 10%", ls_combo, 0.10, None),
        ("LS trend combo gross 20%", ls_combo, 0.20, None),
        ("LS combo vol-target 6%", ls_combo, 0.60, 0.06),
        ("LS combo vol-target 9%", ls_combo, 0.60, 0.09),
        ("LS combo vol-target 12% *", ls_combo, 0.60, 0.12),
        ("LS combo vol-target 15%", ls_combo, 0.60, 0.15),
    ]
    for name, signal, cap, vt in variants:
        daily, turn = run(signal, cap, vt)
        m, total, dd, sd = stats(daily)
        weeks = [mppm(daily[i:i + 7]) for i in range(0, len(daily) - 7, 7)]
        pos = sum(1 for w in weeks if w > 0) / len(weeks)
        print(f"{name:28s} {m:+8.4f} {total:+8.1%} {dd:7.1%} {sd:9.3%} "
              f"{stats(daily[-180:])[0]:+8.4f} {stats(daily[-90:])[0]:+8.4f} "
              f"{pos:5.0%} {turn:8.1f}")
    print("\n* = the sizing bot.py runs live (gross/leg caps in bot.py bind "
          "only in low-vol regimes).")


if __name__ == "__main__":
    main()
