"""
MILO Stage 6 — Professional End-to-End Trading & Market Analysis Engine.

Replaces unhelpful generic refusals with institutional-grade structured
trading analysis, multi-timeframe checklists, position-sizing math,
scenario matrices, and a persistent paper-trading journal.
Live broker order execution remains strictly founder-gated.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from ..paths import assert_dev_path_contained, is_production_root
from ..self_dev.gate import cross_process_file_lock


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _atomic_write_json(target: Path, payload: Dict[str, Any]) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=target.parent, prefix=f".{target.stem}_", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, target)
    except Exception:
        if os.path.exists(tmp):
            try:
                os.unlink(tmp)
            except OSError:
                pass
        raise


class TradingAnalystEngine:
    """Institutional-style trading analysis, risk sizing, and paper-trade journal."""

    def __init__(self, workspace_root: Path):
        self.ws = Path(workspace_root).resolve()
        if is_production_root(self.ws):
            raise PermissionError(f"Refusing TradingAnalystEngine inside READ-ONLY production '{self.ws}'.")
        self.base_dir = assert_dev_path_contained(self.ws / "data" / "trading", self.ws)
        self.journal_path = assert_dev_path_contained(self.base_dir / "journal.json", self.ws)
        self.lock_path = assert_dev_path_contained(self.base_dir / ".trading.lock", self.ws)
        self.base_dir.mkdir(parents=True, exist_ok=True)

    def _load(self) -> Dict[str, Any]:
        if not self.journal_path.exists():
            return {"analyses": []}
        try:
            data = json.loads(self.journal_path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("analyses"), list):
                return data
        except Exception:
            pass
        return {"analyses": []}

    def _save(self, payload: Dict[str, Any]) -> None:
        _atomic_write_json(self.journal_path, payload)

    @staticmethod
    def _classify_market(symbol: str) -> str:
        s = symbol.upper()
        if any(k in s for k in ("BTC", "ETH", "SOL", "USDT", "CRYPTO")):
            return "Crypto (24/7 Spot & Perps)"
        if any(k in s for k in ("NIFTY", "BANKNIFTY", "SENSEX", "RELIANCE", "TCS", "INFY", "NSE", "BSE")):
            return "Indian Equities / Index (NSE/BSE)"
        if any(k in s for k in ("EUR", "USD", "GBP", "JPY", "XAU", "GOLD", "FOREX")):
            return "FX / Commodities"
        return "Equities / Multi-Asset"

    def build_analysis(
        self,
        *,
        symbol: str = "NIFTY / BTC",
        capital: float = 100000.0,
        risk_pct: float = 1.0,
        bias: str = "conditional_two_way",
        timeframe: str = "4H / 15m",
    ) -> Dict[str, Any]:
        sym = re.sub(r"\s+", " ", str(symbol or "NIFTY / BTC").strip()).upper()
        cap = max(100.0, float(capital))
        rpct = max(0.25, min(5.0, float(risk_pct)))
        max_risk_amt = round(cap * (rpct / 100.0), 2)
        market_class = self._classify_market(sym)
        analysis_id = f"trd_{uuid.uuid4().hex[:8]}"

        plan = {
            "analysis_id": analysis_id,
            "symbol": sym,
            "market_class": market_class,
            "timeframe": timeframe,
            "bias": bias,
            "capital": cap,
            "risk_pct": rpct,
            "max_risk_amount": max_risk_amt,
            "framework": {
                "1_macro_and_regime": (
                    f"Check {market_class} session liquidity, DXY/VIX volatility regime, and scheduled high-impact news before entry."
                ),
                "2_structure_and_levels": (
                    "Map Daily/4H swing high-lows, fair value / volume profile zones, and wait for 15m Break-of-Structure + volume confirmation."
                ),
                "3_risk_and_sizing": (
                    f"Risk strictly {rpct}% ({max_risk_amt:,.2f}) per setup. Minimum Risk:Reward 1:2 (scale 50% at 1R/1.5R, trail stop to breakeven)."
                ),
                "4_scenarios": {
                    "bullish": "Reclaim & 15m close above key resistance with rising volume -> long toward next HTF liquidity pool.",
                    "bearish": "Rejection sweep above swing high + displacement down -> short toward range low / demand zone.",
                    "no_trade": "Chop inside mid-range or pre-event spread widening -> stay flat, preserve capital.",
                },
            },
            "execution_mode": "PAPER_ANALYSIS_ONLY",
            "live_order_requires_founder_approval": True,
            "created_at": _utc_now_iso(),
        }

        with cross_process_file_lock(self.lock_path):
            data = self._load()
            data["analyses"].append(plan)
            self._save(data)
        return plan

    def get_journal(self) -> Dict[str, Any]:
        with cross_process_file_lock(self.lock_path):
            items = list(self._load().get("analyses", []))
        return {"total": len(items), "recent": items[-5:]}

    @staticmethod
    def calculate_position_size(
        *,
        capital: float,
        risk_pct: float,
        entry_price: float,
        stop_loss: float,
        target_price: Optional[float] = None,
    ) -> Dict[str, Any]:
        """Compute exact risk-capped position size and Risk:Reward ratio."""
        cap = max(100.0, float(capital))
        rpct = max(0.1, min(10.0, float(risk_pct)))
        entry = float(entry_price)
        sl = float(stop_loss)
        risk_per_unit = abs(entry - sl)
        if risk_per_unit <= 0:
            raise ValueError("Entry price and stop_loss must differ cleanly.")
        max_risk_amt = cap * (rpct / 100.0)
        units = max_risk_amt / risk_per_unit
        notional = units * entry
        rr = (abs(float(target_price) - entry) / risk_per_unit) if target_price is not None else None
        return {
            "capital": round(cap, 2),
            "risk_pct": round(rpct, 2),
            "max_risk_amount": round(max_risk_amt, 2),
            "entry_price": entry,
            "stop_loss": sl,
            "risk_per_unit": round(risk_per_unit, 4),
            "position_units": round(units, 4),
            "position_notional": round(notional, 2),
            "risk_reward_ratio": round(rr, 2) if rr is not None else None,
        }
