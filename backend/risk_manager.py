"""Strict risk management engine for XAUUSD Demo/Dry-Run trading."""

from __future__ import annotations

import math
import time
from dataclasses import dataclass
from typing import Any

from .gemini_agent import AIDecision

# XAUUSD standard contract: 1.00 lot = 100 troy oz -> $1 move = $100 per lot
GOLD_USD_PER_LOT_PER_DOLLAR = 100.0


@dataclass
class RiskAssessment:
    approved: bool
    reason: str
    rr_ratio: float
    suggested_lot: float
    risk_usd: float


def compute_rr_ratio(action: str, entry: float, stop_loss: float, take_profit: float) -> float:
    if action == "BUY":
        risk = entry - stop_loss
        reward = take_profit - entry
    elif action == "SELL":
        risk = stop_loss - entry
        reward = entry - take_profit
    else:
        return 0.0
    if risk <= 0 or reward <= 0:
        return 0.0
    return round(reward / risk, 2)


def calculate_xau_lot(balance: float, risk_percent: float, entry: float, stop_loss: float, max_lot: float) -> tuple[float, float, str | None]:
    """Calculate conservative XAUUSD lot size rounded down to 0.01 step."""
    sl_distance = abs(entry - stop_loss)
    if sl_distance <= 0.01:
        return 0.0, 0.0, "Jarak Stop Loss terlalu sempit."
    risk_budget = max(0.0, balance * (risk_percent / 100.0))
    if risk_budget <= 0:
        return 0.0, 0.0, "Saldo atau persentase risiko tidak valid."

    raw_lot = risk_budget / (sl_distance * GOLD_USD_PER_LOT_PER_DOLLAR)
    floored_lot = math.floor(raw_lot * 100.0) / 100.0

    if floored_lot < 0.01:
        min_lot_risk = 0.01 * sl_distance * GOLD_USD_PER_LOT_PER_DOLLAR
        if min_lot_risk <= risk_budget * 1.5:
            return 0.01, round(min_lot_risk, 2), None
        return (
            0.0,
            round(min_lot_risk, 2),
            f"Risiko minimum 0.01 lot (${min_lot_risk:.2f}) melebihi batas risiko (${risk_budget:.2f}).",
        )

    lot = min(floored_lot, max_lot)
    actual_risk = round(lot * sl_distance * GOLD_USD_PER_LOT_PER_DOLLAR, 2)
    return round(lot, 2), actual_risk, None


def evaluate_decision(
    decision: AIDecision,
    balance: float,
    daily_realized_pnl: float,
    open_positions_count: int,
    last_trade_ts: int | None,
    kill_switch: bool,
    risk_params: dict[str, Any],
    now_ts: int | None = None,
) -> RiskAssessment:
    """Validate an AI decision against every risk control before allowing execution."""
    now = int(now_ts if now_ts is not None else time.time())
    rr = compute_rr_ratio(decision.action, decision.entry, decision.stop_loss, decision.take_profit)

    if decision.action == "HOLD":
        return RiskAssessment(False, "AI menyarankan HOLD (tidak ada entry).", 0.0, 0.0, 0.0)

    if kill_switch:
        return RiskAssessment(False, "Kill Switch aktif — semua entry baru diblokir.", rr, 0.0, 0.0)

    # 1. Mandatory valid SL/TP geometry
    if decision.stop_loss <= 0 or decision.take_profit <= 0:
        return RiskAssessment(False, "SL dan TP wajib terisi.", rr, 0.0, 0.0)

    if decision.action == "BUY" and not (decision.stop_loss < decision.entry < decision.take_profit):
        return RiskAssessment(False, "Level BUY tidak valid (harus SL < Entry < TP).", rr, 0.0, 0.0)

    if decision.action == "SELL" and not (decision.take_profit < decision.entry < decision.stop_loss):
        return RiskAssessment(False, "Level SELL tidak valid (harus TP < Entry < SL).", rr, 0.0, 0.0)

    # 2. Daily drawdown limit
    max_daily_loss_pct = float(risk_params.get("max_daily_loss_percent", 3.0))
    daily_limit_usd = balance * (max_daily_loss_pct / 100.0)
    if daily_realized_pnl <= -daily_limit_usd and daily_limit_usd > 0:
        return RiskAssessment(
            False,
            f"Batas rugi harian tercapai (${daily_realized_pnl:.2f} / -${daily_limit_usd:.2f}).",
            rr,
            0.0,
            0.0,
        )

    # 3. Max open positions
    max_open = int(risk_params.get("max_open_positions", 1))
    if open_positions_count >= max_open:
        return RiskAssessment(
            False,
            f"Batas posisi terbuka tercapai ({open_positions_count}/{max_open}).",
            rr,
            0.0,
            0.0,
        )

    # 4. Cooldown check
    cooldown_min = int(risk_params.get("cooldown_minutes", 15))
    if last_trade_ts and cooldown_min > 0:
        elapsed_min = (now - last_trade_ts) / 60.0
        if elapsed_min < cooldown_min:
            wait_min = math.ceil(cooldown_min - elapsed_min)
            return RiskAssessment(
                False,
                f"Masa cooldown aktif (tunggu {wait_min} menit lagi).",
                rr,
                0.0,
                0.0,
            )

    # 5. Confidence threshold
    min_conf = float(risk_params.get("min_confidence", 0.65))
    if decision.confidence < min_conf:
        return RiskAssessment(
            False,
            f"Confidence AI ({decision.confidence * 100:.0f}%) di bawah batas minimum ({min_conf * 100:.0f}%).",
            rr,
            0.0,
            0.0,
        )

    # 6. Risk/Reward threshold
    min_rr = float(risk_params.get("min_rr_ratio", 1.5))
    if rr < min_rr:
        return RiskAssessment(
            False,
            f"Risk/Reward (1:{rr:.2f}) di bawah minimum (1:{min_rr:.2f}).",
            rr,
            0.0,
            0.0,
        )

    # 7. Position sizing
    risk_pct = float(risk_params.get("risk_percent", 1.0))
    max_lot = float(risk_params.get("max_lot", 0.50))
    lot, risk_usd, err = calculate_xau_lot(balance, risk_pct, decision.entry, decision.stop_loss, max_lot)
    if err:
        return RiskAssessment(False, err, rr, 0.0, risk_usd)

    return RiskAssessment(
        True,
        f"Lolos semua filter risiko (Lot {lot:.2f}, Risiko ~${risk_usd:.2f}, R:R 1:{rr:.2f}).",
        rr,
        lot,
        risk_usd,
    )
