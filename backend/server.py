#!/usr/bin/env python3
"""Threaded HTTP API & Android PWA server for the MT5 XAUUSD AI Agent."""

from __future__ import annotations

import json
import mimetypes
import threading
import time
import urllib.parse
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from .config import AppConfig, BASE_DIR
from .executor import DryRunExecutor, MetaApiExecutor
from .gemini_agent import GeminiTradingAgent
from .indicators import build_snapshot
from .market_data import TIMEFRAME_SECONDS, MarketDataService
from .risk_manager import evaluate_decision
from .storage import AgentStorage

FRONTEND_DIR = BASE_DIR / "frontend"

mimetypes.add_type("application/manifest+json", ".webmanifest")
mimetypes.add_type("image/svg+xml", ".svg")


class TradingAgentApp:
    """Core orchestrator shared across HTTP worker threads."""

    def __init__(self, config: AppConfig):
        self.config = config
        self.storage = AgentStorage(config.db_path, initial_balance=config.initial_balance)
        self.market = MarketDataService(config)
        self.ai = GeminiTradingAgent(config)
        self.dry_run = DryRunExecutor(self.storage)
        self.metaapi = MetaApiExecutor(config, self.storage)
        self._analysis_lock = threading.Lock()
        self._init_runtime_risk_settings()
        self._last_price: float = 0.0
        self._last_data_source: str = "-"
        self.storage.log_event(
            "INFO",
            f"Agent aktif ({config.symbol}, mode={config.execution_mode}, "
            f"gemini={'ON' if config.has_gemini else 'FALLBACK'}).",
        )

    def _init_runtime_risk_settings(self) -> None:
        defaults = {
            "risk_percent": self.config.risk_percent,
            "max_daily_loss_percent": self.config.max_daily_loss_percent,
            "max_open_positions": self.config.max_open_positions,
            "min_rr_ratio": self.config.min_rr_ratio,
            "min_confidence": self.config.min_confidence,
            "cooldown_minutes": self.config.cooldown_minutes,
            "max_lot": self.config.max_lot,
            "execution_mode": self.config.execution_mode,
        }
        for key, value in defaults.items():
            if self.storage.get_setting(key) is None:
                self.storage.set_setting(key, value)

    def get_risk_params(self) -> dict[str, Any]:
        return {
            "risk_percent": float(self.storage.get_setting("risk_percent", self.config.risk_percent)),
            "max_daily_loss_percent": float(
                self.storage.get_setting("max_daily_loss_percent", self.config.max_daily_loss_percent)
            ),
            "max_open_positions": int(self.storage.get_setting("max_open_positions", self.config.max_open_positions)),
            "min_rr_ratio": float(self.storage.get_setting("min_rr_ratio", self.config.min_rr_ratio)),
            "min_confidence": float(self.storage.get_setting("min_confidence", self.config.min_confidence)),
            "cooldown_minutes": int(self.storage.get_setting("cooldown_minutes", self.config.cooldown_minutes)),
            "max_lot": float(self.storage.get_setting("max_lot", self.config.max_lot)),
        }

    def update_risk_params(self, payload: dict[str, Any]) -> dict[str, Any]:
        rules = {
            "risk_percent": (float, 0.1, 5.0),
            "max_daily_loss_percent": (float, 0.5, 20.0),
            "max_open_positions": (int, 1, 5),
            "min_rr_ratio": (float, 1.0, 5.0),
            "min_confidence": (float, 0.4, 0.95),
            "cooldown_minutes": (int, 0, 240),
            "max_lot": (float, 0.01, 5.0),
        }
        for key, (caster, lo, hi) in rules.items():
            if key in payload:
                val = caster(payload[key])
                val = max(lo, min(hi, val))
                self.storage.set_setting(key, round(val, 2) if caster is float else val)
        if "kill_switch" in payload:
            ks = bool(payload["kill_switch"])
            self.storage.set_setting("kill_switch", ks)
            self.storage.log_event("WARN" if ks else "INFO", f"Kill Switch {'DIAKTIFKAN' if ks else 'DINONAKTIFKAN'}.")
        if "execution_mode" in payload:
            mode = str(payload["execution_mode"]).lower().strip()
            if mode in {"dry_run", "metaapi_demo"}:
                self.storage.set_setting("execution_mode", mode)
        self.storage.log_event("INFO", "Parameter risiko diperbarui dari aplikasi.")
        return self.get_risk_params()

    def get_market_state(self, timeframe: str) -> dict[str, Any]:
        tf = timeframe.upper() if timeframe.upper() in TIMEFRAME_SECONDS else self.config.default_timeframe
        candles, source = self.market.get_candles(self.config.symbol, tf, count=100)
        snapshot = build_snapshot(candles, self.config.symbol, tf)
        self._last_price = float(snapshot["price"])
        self._last_data_source = source
        open_positions = self.dry_run.update_mark_to_market(self._last_price)
        return {
            "symbol": self.config.symbol,
            "timeframe": tf,
            "data_source": source,
            "candles": candles[-80:],
            "overlays": {
                "ema20": snapshot["overlays"]["ema20"][-80:],
                "ema50": snapshot["overlays"]["ema50"][-80:],
            },
            "snapshot": {k: v for k, v in snapshot.items() if k != "overlays"},
            "open_positions": open_positions,
        }

    def get_dashboard_state(self, timeframe: str | None = None) -> dict[str, Any]:
        tf = timeframe or self.config.default_timeframe
        market = self.get_market_state(tf)
        open_positions = market["open_positions"]
        balance = self.dry_run.get_balance()
        floating = round(sum(float(p.get("floating_pnl", 0.0)) for p in open_positions), 2)
        daily_pnl = self.storage.daily_realized_pnl()
        signals = self.storage.list_signals(limit=25)
        closed = self.storage.get_closed_positions(limit=30)
        stats = self.storage.performance_stats()
        events = self.storage.list_events(limit=25)
        exec_mode = str(self.storage.get_setting("execution_mode", self.config.execution_mode))

        return {
            "symbol": self.config.symbol,
            "timeframe": market["timeframe"],
            "data_source": market["data_source"],
            "execution_mode": exec_mode,
            "gemini_configured": self.config.has_gemini,
            "gemini_model": self.config.gemini_model,
            "metaapi_configured": self.config.has_metaapi,
            "kill_switch": bool(self.storage.get_setting("kill_switch", False)),
            "account": {
                "balance": balance,
                "equity": round(balance + floating, 2),
                "floating_pnl": floating,
                "daily_realized_pnl": daily_pnl,
                "open_count": len(open_positions),
            },
            "risk_params": self.get_risk_params(),
            "stats": stats,
            "candles": market["candles"],
            "overlays": market["overlays"],
            "snapshot": market["snapshot"],
            "open_positions": open_positions,
            "closed_positions": closed,
            "signals": signals,
            "events": events,
            "server_time": int(time.time()),
        }

    def run_analysis(self, timeframe: str) -> dict[str, Any]:
        with self._analysis_lock:
            market = self.get_market_state(timeframe)
            snapshot = market["snapshot"]
            risk_params = self.get_risk_params()
            decision = self.ai.analyze(snapshot, risk_params)

            balance = self.dry_run.get_balance()
            daily_pnl = self.storage.daily_realized_pnl()
            open_count = len(market["open_positions"])
            last_trade_ts = self.storage.last_trade_time()
            kill_switch = bool(self.storage.get_setting("kill_switch", False))

            assessment = evaluate_decision(
                decision=decision,
                balance=balance,
                daily_realized_pnl=daily_pnl,
                open_positions_count=open_count,
                last_trade_ts=last_trade_ts,
                kill_switch=kill_switch,
                risk_params=risk_params,
            )

            record = {
                "symbol": self.config.symbol,
                "timeframe": market["timeframe"],
                "data_source": market["data_source"],
                "ai_source": decision.ai_source,
                "action": decision.action,
                "entry": decision.entry,
                "stop_loss": decision.stop_loss,
                "take_profit": decision.take_profit,
                "rr_ratio": assessment.rr_ratio,
                "confidence": decision.confidence,
                "suggested_lot": assessment.suggested_lot,
                "risk_approved": assessment.approved,
                "risk_reason": assessment.reason,
                "reasoning": decision.reasoning,
                "status": "APPROVED" if assessment.approved else ("HOLD" if decision.action == "HOLD" else "BLOCKED"),
                "snapshot": snapshot,
            }
            signal_id = self.storage.save_signal(record)
            self.storage.log_event(
                "AI",
                f"Analisis {market['timeframe']} -> {decision.action} "
                f"(conf {decision.confidence * 100:.0f}%, risk={'OK' if assessment.approved else 'BLOCK'})",
            )
            saved = self.storage.get_signal(signal_id)
            return {
                "signal": saved,
                "assessment": {
                    "approved": assessment.approved,
                    "reason": assessment.reason,
                    "rr_ratio": assessment.rr_ratio,
                    "suggested_lot": assessment.suggested_lot,
                    "risk_usd": assessment.risk_usd,
                },
            }

    def execute_signal_by_id(self, signal_id: int) -> dict[str, Any]:
        signal = self.storage.get_signal(signal_id)
        if not signal:
            raise ValueError("Sinyal tidak ditemukan.")
        if signal["status"] == "EXECUTED":
            raise ValueError("Sinyal ini sudah pernah dieksekusi.")
        if not signal["risk_approved"] or signal["action"] not in {"BUY", "SELL"}:
            raise PermissionError(f"Sinyal tidak lolos filter risiko: {signal['risk_reason']}")
        if bool(self.storage.get_setting("kill_switch", False)):
            raise PermissionError("Kill Switch aktif — eksekusi diblokir.")

        mode = str(self.storage.get_setting("execution_mode", self.config.execution_mode))
        if mode == "metaapi_demo":
            return self.metaapi.execute_signal(signal)
        return self.dry_run.execute_signal(signal)

    def close_position_by_id(self, position_id: int) -> dict[str, Any]:
        if self._last_price <= 0:
            candles, _ = self.market.get_candles(self.config.symbol, self.config.default_timeframe, count=40)
            self._last_price = float(candles[-1]["close"])
        return self.dry_run.close_position(position_id, self._last_price, reason="MANUAL")

    def reset_demo_account(self) -> dict[str, Any]:
        bal = round(self.config.initial_balance, 2)
        self.storage.set_setting("paper_balance", bal)
        self.storage.set_setting("kill_switch", False)
        self.storage.log_event("INFO", f"Saldo demo di-reset ke ${bal:.2f}.")
        return {"balance": bal}


def make_handler(app: TradingAgentApp):
    class AgentHTTPHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args: Any) -> None:
            # Keep logs concise
            return

        def _send_json(self, status: int, payload: dict[str, Any]) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _read_json_body(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length", "0") or 0)
            if length <= 0:
                return {}
            raw = self.rfile.read(length)
            return json.loads(raw.decode("utf-8"))

        def _serve_static(self, rel_path: str) -> None:
            clean = rel_path.lstrip("/") or "index.html"
            if clean == "index":
                clean = "index.html"
            target = (FRONTEND_DIR / clean).resolve()
            if not target.is_relative_to(FRONTEND_DIR.resolve()) or not target.is_file():
                target = (FRONTEND_DIR / "index.html").resolve()
            mime, _ = mimetypes.guess_type(str(target))
            data = target.read_bytes()
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", f"{mime or 'application/octet-stream'}; charset=utf-8" if (mime or "").startswith(("text/", "application/javascript", "application/json")) else (mime or "application/octet-stream"))
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            qs = urllib.parse.parse_qs(parsed.query)

            try:
                if path == "/api/health":
                    self._send_json(200, {"ok": True, "symbol": app.config.symbol})
                    return
                if path == "/api/state":
                    tf = qs.get("tf", [app.config.default_timeframe])[0]
                    self._send_json(200, app.get_dashboard_state(tf))
                    return
                if path == "/api/mql5/latest-signal":
                    # Optional polling endpoint for bonus MQL5 EA on Windows/VPS
                    signals = app.storage.list_signals(limit=1)
                    latest = signals[0] if signals else None
                    if latest and latest["risk_approved"] and latest["status"] == "APPROVED":
                        self._send_json(200, {"has_signal": True, "signal": latest})
                    else:
                        self._send_json(200, {"has_signal": False})
                    return
                if path.startswith("/api/"):
                    self._send_json(404, {"error": "Endpoint API tidak ditemukan."})
                    return
                self._serve_static(path)
            except Exception as exc:
                self._send_json(500, {"error": str(exc)})

        def do_POST(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path

            try:
                payload = self._read_json_body()
                if path == "/api/analyze":
                    tf = str(payload.get("timeframe", app.config.default_timeframe)).upper()
                    result = app.run_analysis(tf)
                    self._send_json(200, result)
                    return
                if path == "/api/execute":
                    sig_id = int(payload["signal_id"])
                    pos = app.execute_signal_by_id(sig_id)
                    self._send_json(200, {"ok": True, "position": pos})
                    return
                if path == "/api/positions/close":
                    pos_id = int(payload["position_id"])
                    res = app.close_position_by_id(pos_id)
                    self._send_json(200, {"ok": True, "result": res})
                    return
                if path == "/api/settings":
                    updated = app.update_risk_params(payload)
                    self._send_json(200, {"ok": True, "risk_params": updated, "kill_switch": bool(app.storage.get_setting("kill_switch", False))})
                    return
                if path == "/api/reset-demo":
                    res = app.reset_demo_account()
                    self._send_json(200, {"ok": True, **res})
                    return
                if path == "/api/mql5/ack":
                    sig_id = int(payload["signal_id"])
                    app.storage.update_signal_status(sig_id, "EXECUTED")
                    app.storage.log_event("TRADE", f"[EA MQL5] Sinyal #{sig_id} dikonfirmasi dieksekusi oleh MT5.")
                    self._send_json(200, {"ok": True})
                    return
                self._send_json(404, {"error": "Endpoint POST tidak ditemukan."})
            except PermissionError as exc:
                self._send_json(403, {"error": str(exc)})
            except (KeyError, ValueError) as exc:
                self._send_json(400, {"error": str(exc)})
            except Exception as exc:
                self._send_json(500, {"error": str(exc)})

    return AgentHTTPHandler


def run_server(config: AppConfig | None = None) -> None:
    cfg = config or AppConfig.from_env()
    app = TradingAgentApp(cfg)
    server = ThreadingHTTPServer((cfg.host, cfg.port), make_handler(app))
    print("=" * 56)
    print("  MT5 Android AI Trading Agent (XAUUSD)")
    print(f"  Buka di browser HP : http://127.0.0.1:{cfg.port}")
    print(f"  Bind address       : http://{cfg.host}:{cfg.port}")
    print(f"  Gemini API         : {'AKTIF (' + cfg.gemini_model + ')' if cfg.has_gemini else 'FALLBACK TEKNIKAL (GEMINI_API_KEY kosong)'}")
    print(f"  Mode Eksekusi      : {cfg.execution_mode}")
    print("=" * 56)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nMenghentikan server...")
    finally:
        server.server_close()
        app.storage.close()


if __name__ == "__main__":
    run_server()
