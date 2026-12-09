"""
MILO Mastermind Upgrade #6 — Live Market Feeds & Vectorized Quantitative Backtester.

Uses free public OHLCV endpoints (e.g. Binance public klines REST) or caller-supplied
historical candles, and runs a vectorized SMA crossover backtest using installed
`pandas` & `numpy` at $0.00 spend.
"""

from __future__ import annotations

import json
import urllib.request
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

import numpy as np
import pandas as pd

from ..paths import is_production_root


class MarketFeedAndBacktester:
    """Fetches public OHLCV candles and computes empirical backtest statistics."""

    def __init__(self, workspace_root: Path):
        self.ws = Path(workspace_root).resolve()
        if is_production_root(self.ws):
            raise PermissionError(f"Refusing MarketFeedAndBacktester inside READ-ONLY production '{self.ws}'.")

    def fetch_binance_candles(
        self,
        *,
        symbol: str = "BTCUSDT",
        interval: str = "1h",
        limit: int = 120,
        fetcher: Optional[Callable[[str], List[Any]]] = None,
    ) -> List[Dict[str, float]]:
        sym = symbol.upper().replace("/", "").replace("-", "")
        url = f"https://api.binance.com/api/v3/klines?symbol={sym}&interval={interval}&limit={int(limit)}"
        if fetcher is not None:
            raw = fetcher(url)
        else:
            with urllib.request.urlopen(url, timeout=6.0) as resp:
                raw = json.loads(resp.read().decode("utf-8"))

        candles: List[Dict[str, float]] = []
        for row in raw:
            candles.append({
                "open_time": float(row[0]),
                "open": float(row[1]),
                "high": float(row[2]),
                "low": float(row[3]),
                "close": float(row[4]),
                "volume": float(row[5]),
            })
        return candles

    def run_sma_backtest(
        self,
        *,
        closes: List[float],
        fast_window: int = 5,
        slow_window: int = 15,
        symbol: str = "BTCUSDT",
    ) -> Dict[str, Any]:
        if len(closes) < max(slow_window + 5, 20):
            raise ValueError(f"Need at least {max(slow_window + 5, 20)} price points to backtest.")

        df = pd.DataFrame({"close": [float(c) for c in closes]})
        df["ret"] = df["close"].pct_change().fillna(0.0)
        df["sma_fast"] = df["close"].rolling(int(fast_window)).mean()
        df["sma_slow"] = df["close"].rolling(int(slow_window)).mean()
        df["signal"] = (df["sma_fast"] > df["sma_slow"]).astype(int)
        df["pos"] = df["signal"].shift(1).fillna(0.0)
        df["strat_ret"] = df["pos"] * df["ret"]

        equity = (1.0 + df["strat_ret"]).cumprod()
        peak = equity.cummax()
        drawdown = (equity - peak) / peak.replace(0, np.nan)
        max_dd_pct = round(abs(float(drawdown.min() or 0.0)) * 100.0, 2)
        total_ret_pct = round((float(equity.iloc[-1]) - 1.0) * 100.0, 2)

        active_rets = df.loc[df["pos"] > 0, "strat_ret"]
        wins = int((active_rets > 0).sum())
        losses = int((active_rets < 0).sum())
        total_bars = wins + losses
        win_rate_pct = round((wins / total_bars) * 100.0, 2) if total_bars else 0.0

        gross_win = float(active_rets[active_rets > 0].sum())
        gross_loss = abs(float(active_rets[active_rets < 0].sum()))
        profit_factor = round(gross_win / gross_loss, 2) if gross_loss > 0 else (99.0 if gross_win > 0 else 0.0)
        trades_count = int((df["pos"].diff().fillna(0.0) > 0).sum())

        return {
            "symbol": symbol,
            "candles_count": len(closes),
            "fast_window": int(fast_window),
            "slow_window": int(slow_window),
            "trades_count": trades_count,
            "win_rate_pct": win_rate_pct,
            "total_return_pct": total_ret_pct,
            "max_drawdown_pct": max_dd_pct,
            "profit_factor": profit_factor,
            "last_close": round(float(df["close"].iloc[-1]), 4),
        }
