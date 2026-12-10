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

    def fetch_yahoo_candles(
        self,
        *,
        symbol: str = "^NSEI",
        interval: str = "1d",
        range_str: str = "3mo",
        fetcher: Optional[Callable[[str], Dict[str, Any]]] = None,
    ) -> List[Dict[str, float]]:
        """Fetch real public OHLCV bars (NSE/BSE/US equities) without ever fabricating synthetic fallback prices."""
        import urllib.parse

        enc_sym = urllib.parse.quote(str(symbol or "^NSEI").strip().upper(), safe="")
        url = f"https://query1.finance.yahoo.com/v8/finance/chart/{enc_sym}?interval={interval}&range={range_str}"
        if fetcher is not None:
            raw = fetcher(url)
        else:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 MILO-Market/1.0"})
            with urllib.request.urlopen(req, timeout=8.0) as resp:
                raw = json.loads(resp.read().decode("utf-8"))

        chart_res = (((raw or {}).get("chart") or {}).get("result") or [None])[0]
        if not chart_res:
            err = ((raw or {}).get("chart") or {}).get("error") or "No real market data returned"
            raise RuntimeError(f"Market feed unavailable for '{symbol}': {err} (refusing synthetic prices).")
        timestamps = chart_res.get("timestamp") or []
        quote = ((chart_res.get("indicators") or {}).get("quote") or [{}])[0]
        opens = quote.get("open") or []
        highs = quote.get("high") or []
        lows = quote.get("low") or []
        closes = quote.get("close") or []
        vols = quote.get("volume") or []

        candles: List[Dict[str, float]] = []
        for idx, ts in enumerate(timestamps):
            c_val = closes[idx] if idx < len(closes) else None
            if c_val is None:
                continue
            c_f = float(c_val)
            candles.append({
                "open_time": float(ts),
                "open": float(opens[idx] if idx < len(opens) and opens[idx] is not None else c_f),
                "high": float(highs[idx] if idx < len(highs) and highs[idx] is not None else c_f),
                "low": float(lows[idx] if idx < len(lows) and lows[idx] is not None else c_f),
                "close": c_f,
                "volume": float(vols[idx] if idx < len(vols) and vols[idx] is not None else 0.0),
            })
        if not candles:
            raise RuntimeError(f"Zero valid price candles decoded for '{symbol}' (refusing synthetic data).")
        return candles

    @staticmethod
    def compute_technical_indicators(closes: List[float]) -> Dict[str, Any]:
        """Compute RSI(14), EMA(20/50), and annualized realized volatility on genuine closes."""
        if len(closes) < 15:
            raise ValueError("Need at least 15 close prices to compute technical indicators.")
        s = pd.Series([float(c) for c in closes], dtype=float)
        delta = s.diff()
        gain = delta.clip(lower=0.0).rolling(14).mean()
        loss = (-delta.clip(upper=0.0)).rolling(14).mean()
        gain_val = float(gain.iloc[-1]) if pd.notna(gain.iloc[-1]) else 0.0
        loss_val = float(loss.iloc[-1]) if pd.notna(loss.iloc[-1]) else 0.0
        if loss_val == 0.0:
            rsi_14 = 100.0 if gain_val > 0.0 else 50.0
        else:
            rsi_14 = 100.0 - (100.0 / (1.0 + (gain_val / loss_val)))
        ema_20 = float(s.ewm(span=20, adjust=False).mean().iloc[-1])
        ema_50 = float(s.ewm(span=50, adjust=False).mean().iloc[-1])
        rets = s.pct_change().dropna()
        vol_pct = float(rets.std() * np.sqrt(252) * 100.0) if len(rets) > 1 else 0.0
        return {
            "last_close": round(float(s.iloc[-1]), 4),
            "rsi_14": round(rsi_14, 2),
            "ema_20": round(ema_20, 4),
            "ema_50": round(ema_50, 4),
            "trend_bias": "BULLISH" if ema_20 > ema_50 else ("BEARISH" if ema_20 < ema_50 else "NEUTRAL"),
            "annualized_vol_pct": round(vol_pct, 2),
        }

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
