"""Order execution layer: full dry-run paper engine + optional MetaApi MT5 Demo cloud bridge."""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Any

from .config import AppConfig
from .risk_manager import GOLD_USD_PER_LOT_PER_DOLLAR
from .storage import AgentStorage


def calc_pnl_usd(direction: str, entry: float, exit_price: float, lot: float) -> float:
    """Compute XAUUSD PnL in USD."""
    diff = (exit_price - entry) if direction == "BUY" else (entry - exit_price)
    return round(diff * lot * GOLD_USD_PER_LOT_PER_DOLLAR, 2)


class DryRunExecutor:
    """Paper-trading simulator synced with SQLite storage."""

    def __init__(self, storage: AgentStorage):
        self.storage = storage

    def get_balance(self) -> float:
        return float(self.storage.get_setting("paper_balance", 1000.0))

    def execute_signal(self, signal: dict[str, Any]) -> dict[str, Any]:
        pos_id = self.storage.open_position(
            {
                "signal_id": signal["id"],
                "symbol": signal["symbol"],
                "timeframe": signal["timeframe"],
                "direction": signal["action"],
                "lot": signal["suggested_lot"],
                "entry_price": signal["entry"],
                "stop_loss": signal["stop_loss"],
                "take_profit": signal["take_profit"],
                "mode": "dry_run",
            }
        )
        self.storage.update_signal_status(int(signal["id"]), "EXECUTED")
        self.storage.log_event(
            "TRADE",
            f"[DRY-RUN] Open {signal['action']} {signal['suggested_lot']:.2f} {signal['symbol']} "
            f"@ {signal['entry']:.2f} (SL {signal['stop_loss']:.2f} / TP {signal['take_profit']:.2f})",
        )
        return self.storage.get_position(pos_id) or {"id": pos_id}

    def close_position(self, position_id: int, close_price: float, reason: str = "MANUAL") -> dict[str, Any]:
        pos = self.storage.get_position(position_id)
        if not pos or pos["status"] != "OPEN":
            raise ValueError("Posisi tidak ditemukan atau sudah tertutup.")
        pnl = calc_pnl_usd(pos["direction"], float(pos["entry_price"]), close_price, float(pos["lot"]))
        self.storage.close_position(position_id, close_price, pnl, reason)
        new_balance = round(self.get_balance() + pnl, 2)
        self.storage.set_setting("paper_balance", new_balance)
        self.storage.log_event(
            "TRADE",
            f"[DRY-RUN] Close #{position_id} ({reason}) @ {close_price:.2f} | PnL ${pnl:+.2f} | Saldo ${new_balance:.2f}",
        )
        return {"position_id": position_id, "close_price": close_price, "pnl_usd": pnl, "balance": new_balance}

    def update_mark_to_market(self, current_price: float) -> list[dict[str, Any]]:
        """Check SL/TP hits on open paper positions and attach floating PnL."""
        enriched: list[dict[str, Any]] = []
        for pos in self.storage.get_open_positions():
            direction = pos["direction"]
            sl = float(pos["stop_loss"])
            tp = float(pos["take_profit"])
            if direction == "BUY":
                if current_price <= sl:
                    self.close_position(int(pos["id"]), sl, "SL HIT")
                    continue
                if current_price >= tp:
                    self.close_position(int(pos["id"]), tp, "TP HIT")
                    continue
            else:
                if current_price >= sl:
                    self.close_position(int(pos["id"]), sl, "SL HIT")
                    continue
                if current_price <= tp:
                    self.close_position(int(pos["id"]), tp, "TP HIT")
                    continue

            floating = calc_pnl_usd(direction, float(pos["entry_price"]), current_price, float(pos["lot"]))
            pos["current_price"] = round(current_price, 2)
            pos["floating_pnl"] = floating
            enriched.append(pos)
        return enriched


class MetaApiExecutor:
    """Optional MetaApi Cloud executor that mirrors orders straight to MT5 Android account."""

    def __init__(self, config: AppConfig, storage: AgentStorage):
        self.config = config
        self.storage = storage

    def _base_url(self) -> str:
        return (
            f"https://mt-client-api-v1.{self.config.metaapi_region}.agiliumtrade.ai"
            f"/users/current/accounts/{self.config.metaapi_account_id}"
        )

    def _request(self, path: str, method: str = "GET", payload: dict[str, Any] | None = None) -> Any:
        data = json.dumps(payload).encode("utf-8") if payload is not None else None
        req = urllib.request.Request(
            self._base_url() + path,
            data=data,
            headers={
                "auth-token": self.config.metaapi_token,
                "Content-Type": "application/json",
                "User-Agent": "mt5-ai-agent/1.0",
            },
            method=method,
        )
        with urllib.request.urlopen(req, timeout=15.0) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def ensure_safe_account(self) -> dict[str, Any]:
        info = self._request("/account-information")
        trade_mode = str(info.get("tradeMode", "")).upper()
        if trade_mode == "ACCOUNT_TRADE_MODE_REAL" and not self.config.allow_live_trading:
            raise PermissionError("Akun MT5 adalah REAL sementara ALLOW_LIVE_TRADING=false. Eksekusi diblokir.")
        return info

    def execute_signal(self, signal: dict[str, Any]) -> dict[str, Any]:
        if not self.config.has_metaapi:
            raise RuntimeError("METAAPI_TOKEN dan METAAPI_ACCOUNT_ID belum dikonfigurasi.")
        self.ensure_safe_account()

        action_type = "ORDER_TYPE_BUY" if signal["action"] == "BUY" else "ORDER_TYPE_SELL"
        order_payload = {
            "symbol": signal["symbol"],
            "actionType": action_type,
            "volume": float(signal["suggested_lot"]),
            "stopLoss": float(signal["stop_loss"]),
            "takeProfit": float(signal["take_profit"]),
            "comment": f"AI-Agent#{signal['id']}",
        }
        try:
            resp = self._request("/trade", method="POST", payload=order_payload)
        except urllib.error.URLError as exc:
            raise RuntimeError(f"Gagal mengirim order ke MetaApi MT5: {exc}") from exc

        external_id = str(resp.get("orderId") or resp.get("positionId") or "")
        pos_id = self.storage.open_position(
            {
                "signal_id": signal["id"],
                "symbol": signal["symbol"],
                "timeframe": signal["timeframe"],
                "direction": signal["action"],
                "lot": signal["suggested_lot"],
                "entry_price": signal["entry"],
                "stop_loss": signal["stop_loss"],
                "take_profit": signal["take_profit"],
                "mode": "metaapi_demo",
                "external_id": external_id,
            }
        )
        self.storage.update_signal_status(int(signal["id"]), "EXECUTED")
        self.storage.log_event(
            "TRADE",
            f"[MT5 METAAPI] {signal['action']} {signal['suggested_lot']:.2f} {signal['symbol']} "
            f"(orderId={external_id})",
        )
        return self.storage.get_position(pos_id) or {"id": pos_id, "external_id": external_id}
