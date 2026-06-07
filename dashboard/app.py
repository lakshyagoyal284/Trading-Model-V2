#!/usr/bin/env python3
"""
Dashboard Web Server for NEW MODEL Trading System
Provides a web UI to start/stop the model and view live logs via SSE.
"""

import sys
import os
import json
import time
import logging
import threading
from collections import deque
from datetime import datetime
from typing import Optional
from flask import Flask, render_template, jsonify, request

# ── Path setup: ensure NEW_MODEL is importable ──
PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

# The NEW_MODEL.py is inside "NEW MODELS ALL" (with spaces)
NEW_MODELS_DIR = os.path.join(PROJECT_ROOT, "NEW MODELS ALL")
if NEW_MODELS_DIR not in sys.path:
    sys.path.insert(0, NEW_MODELS_DIR)

app = Flask(__name__)

# ──────────────────────────────────────────────────────────────
# Log Capture
# ──────────────────────────────────────────────────────────────

MAX_LOG_LINES = 2000
log_buffer = deque(maxlen=MAX_LOG_LINES)
# Track per-SSE-client last-seen index
sse_clients: dict = {}


class DashboardLogHandler(logging.Handler):
    """Captures log records into the shared buffer for SSE streaming."""

    def __init__(self, buffer: deque):
        super().__init__()
        self.buffer = buffer
        self.setFormatter(logging.Formatter(
            "%(asctime)s - %(name)s - %(levelname)s - %(message)s"
        ))

    def emit(self, record):
        # Skip noisy werkzeug HTTP request logs
        if record.name == 'werkzeug':
            return
        try:
            msg = self.format(record)
            self.buffer.append({
                'timestamp': datetime.now().isoformat(),
                'message': msg,
                'level': record.levelname,
                'logger': record.name,
            })
        except Exception as e:
            # Print to stderr so failures are visible (don't silently swallow)
            import sys
            print(f"[DASHBOARD_LOG_ERROR] Failed to emit log record: {e}", file=sys.stderr)


log_handler = DashboardLogHandler(log_buffer)


# ── Portfolio History ──
# Stores time-series snapshots for the real-time chart.
# Snapshot keys: t (ISO timestamp), v (total value), p (total P&L), r (total return %),
# and per-strategy: v_Non-Volatile, p_Non-Volatile, etc.

MAX_HISTORY_POINTS = 300
portfolio_history = deque(maxlen=MAX_HISTORY_POINTS)


# ──────────────────────────────────────────────────────────────
# Trading Controller
# ──────────────────────────────────────────────────────────────

class TradingController:
    """Manages the lifecycle of the NewModel in a background thread."""

    def __init__(self):
        self.model = None
        self.thread: Optional[threading.Thread] = None
        self.running = False
        self._lock = threading.Lock()
        self._start_count = 0
        self.logger = logging.getLogger('dashboard.controller')
        # Cached status so /api/status never hangs when market data is slow.
        self._last_status: Optional[dict] = None
        self._last_status_time: Optional[datetime] = None

    def _record_snapshot(self, status: Optional[dict] = None):
        """Record a portfolio value snapshot for the real-time chart.

        If `status` is provided, use it directly. Otherwise call get_status().
        The caller should pass the status dict to avoid recursive calls from
        inside the thread-pool computation.
        """
        try:
            s = status if status is not None else self.get_status()
            if not s.get('initialized'):
                return
            pf = s.get('portfolio', {})
            st = s.get('strategies', {})
            snap = {
                't': datetime.now().isoformat(),
                'v': pf.get('total_value', 0),
                'p': pf.get('total_pnl', 0),
                'r': pf.get('total_return', 0),
            }
            for k, v in st.items():
                snap[f'v_{k}'] = v.get('total_value', 0)
                snap[f'p_{k}'] = v.get('total_pnl', 0)
            portfolio_history.append(snap)
        except Exception as e:
            import sys
            print(f"[SNAPSHOT_ERROR] Failed to record snapshot: {e}", file=sys.stderr)

    def start(self) -> tuple[bool, str]:
        with self._lock:
            if self.running:
                # Check if the thread is actually alive
                if self.thread and self.thread.is_alive():
                    return False, "Model is already running."
                # Thread died without resetting running — fix the stale state
                self.logger.warning("[DASHBOARD] Stale state detected: running=True but thread is dead — resetting.")
                self.running = False
                self.thread = None
                self.model = None

            # Clean up any stale thread from a previous stop
            if self.thread and self.thread.is_alive():
                self.thread.join(timeout=5)
            self.thread = None
            self.model = None

            # Clear history and logs for the new session
            portfolio_history.clear()
            log_buffer.clear()

            self._start_count += 1
            tag = f"run-{self._start_count}"

            # Force-reload to pick up code changes (avoid stale import cache)
            import importlib
            import NEW_MODEL as _nm
            importlib.reload(_nm)
            self.model = _nm.NewModel(initial_capital=8300000.0)

            # Re-attach the dashboard log handler (NewModel._setup_logging removes all root handlers)
            root_logger = logging.getLogger()
            if log_handler not in root_logger.handlers:
                root_logger.addHandler(log_handler)

            self.running = True
            self.thread = threading.Thread(target=self._run, daemon=True, name=f"trading-{tag}")
            self.thread.start()
            return True, "Model started successfully."

    def _run(self):
        """Background thread target. Runs until _stop_event is set."""
        try:
            self.model.run_continuous_trading()
        except Exception as e:
            logging.getLogger('dashboard').error(f"[DASHBOARD] Model thread crashed: {e}")
        finally:
            with self._lock:
                self.running = False
            self._cleanup_logging()

    def _cleanup_logging(self):
        """Remove the dashboard log handler from the root logger."""
        try:
            root_logger = logging.getLogger()
            root_logger.removeHandler(log_handler)
        except Exception:
            pass

    def stop(self) -> tuple[bool, str]:
        thread_to_join = None
        with self._lock:
            if not self.running or self.model is None:
                return False, "Model is not running."

            logging.getLogger('dashboard').info("[DASHBOARD] Stopping model — waiting for current cycle to finish...")
            self.model.stop()
            self.running = False
            thread_to_join = self.thread
            self.thread = None
            self.model = None

        # ⚠️ Release lock BEFORE joining to avoid deadlock:
        # The thread's _run() finally block needs self._lock to set running=False.
        # If we hold the lock here, the thread can't finish and join() hangs.
        if thread_to_join and thread_to_join.is_alive():
            thread_to_join.join(timeout=120)

        # Remove our log handler so logs stop appearing immediately
        self._cleanup_logging()

        logging.getLogger('dashboard').info("[DASHBOARD] Model stopped cleanly.")
        return True, "Model stopped."

    def get_status(self) -> dict:
        """
        Return the current status with a time-out fallback to the last-known-good
        cached status. This prevents the entire dashboard from freezing when
        yfinance market data requests hang.
        """
        if self.model is None:
            self._last_status = {'running': False, 'initialized': False}
            return {'running': False, 'initialized': False}

        # ── Run the actual computation in a separate thread with a 15 s timeout ──
        # (15s gives enough headroom for the initial cold yfinance fetch for 25+ symbols;
        #  subsequent calls reuse the 60-second market data cache and are much faster.)
        # IMPORTANT: Do NOT use `with ThreadPoolExecutor(...)` here — its __exit__
        # calls shutdown(wait=True) which blocks forever if yfinance hangs.
        # Instead we use shutdown(wait=False) to orphan the hanging thread.
        from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout

        def _compute() -> dict:
            combined = self.model._get_combined_portfolio()
            strategies = {}
            # Snapshot the strategies dict to avoid 'dictionary changed size during iteration'
            # when the background trading thread adds/removes strategies concurrently.
            for name, strat in list(self.model.strategies.items()):
                s = strat._get_portfolio_summary()
                strategies[name] = {
                    'total_value': s['total_value'],
                    'cash': s['cash'],
                    'total_pnl': s['total_pnl'],
                    'total_return': s['total_return'],
                    'num_positions': s['num_positions'],
                    'num_trades': s['num_trades'],
                    'win_rate': s['win_rate'],
                }

            # Check market status
            from NEW_MODEL import is_nse_open
            market_open = is_nse_open()

            # Calculate unrealized P&L: current value - initial capital - realized P&L
            unrealized_pnl = round(
                combined['total_value'] - combined['initial_capital'] - combined['total_pnl'], 2
            )
            # Combined return including unrealized gains
            total_pnl_with_unrealized = combined['total_pnl'] + unrealized_pnl
            total_return_with_unrealized = (
                (total_pnl_with_unrealized / combined['initial_capital']) * 100
                if combined['initial_capital'] else 0
            )

            return {
                'running': self.running,
                'initialized': True,
                'session_start': self.model.session_start.isoformat() if hasattr(self.model, 'session_start') else None,
                'market_open': market_open,
                'cycle_count': getattr(self.model, 'cycle_count', 0),
                'portfolio': {
                    'total_value': combined['total_value'],
                    'total_cash': combined['total_cash'],
                    'total_pnl': combined['total_pnl'],
                    'unrealized_pnl': unrealized_pnl,
                    'total_return': combined['total_return'],
                    'total_return_with_unrealized': total_return_with_unrealized,
                    'total_positions': combined['total_positions'],
                    'total_trades': combined['total_trades'],
                    'total_closed_trades': combined['total_closed_trades'],
                    'initial_capital': combined['initial_capital'],
                },
                'strategies': strategies,
            }

        pool = ThreadPoolExecutor(max_workers=1)
        try:
            fut = pool.submit(_compute)
            try:
                status = fut.result(timeout=15)
                # Cache the result on success
                self._last_status = status
                self._last_status_time = datetime.now()
                # Record snapshot OUTSIDE the thread pool — using the status
                # dict directly so we never re-enter get_status() recursively.
                self._record_snapshot(status)
                return status
            except FutureTimeout:
                # Computation timed out (yfinance is slow). Return cached status.
                if self._last_status is not None:
                    stale_seconds = (datetime.now() - self._last_status_time).total_seconds() if self._last_status_time else 0
                    self.logger.warning(f"[STATUS] Market data timed out — returning cached status ({stale_seconds:.0f}s stale)")
                    # Merge the live running flag into the cached response
                    cached = dict(self._last_status)
                    cached['running'] = self.running
                    cached['cached'] = True
                    cached['cached_stale_seconds'] = round(stale_seconds, 1)
                    return cached
                # No cache yet — return a minimal status so the UI doesn't break
                return {
                    'running': self.running,
                    'initialized': True,
                    'error': 'status computation timed out, no cache available',
                }
            except Exception as e:
                self.logger.error(f"[STATUS] Unexpected error: {e}")
                if self._last_status is not None:
                    return dict(self._last_status)
                return {'running': self.running, 'initialized': True, 'error': str(e)}
        finally:
            # Do NOT wait for the pool to shut down — the hanging thread is a
            # daemon thread and will be cleaned up automatically.
            pool.shutdown(wait=False)


controller = TradingController()


# ──────────────────────────────────────────────────────────────
# Flask Routes
# ──────────────────────────────────────────────────────────────

@app.route('/')
def index():
    return render_template('index.html')


@app.route('/favicon.ico')
def favicon():
    """Return empty favicon to prevent 404 errors."""
    return '', 204


@app.route('/api/start', methods=['POST'])
def api_start():
    success, message = controller.start()
    return jsonify({'success': success, 'message': message})


@app.route('/api/stop', methods=['POST'])
def api_stop():
    success, message = controller.stop()
    return jsonify({'success': success, 'message': message})


@app.route('/api/status')
def api_status():
    return jsonify(controller.get_status())


@app.route('/api/logs')
def api_logs():
    """Return log entries after the given index.
    Query param: after=<int> - only return logs after this index (0 = all).
    Returns { entries: [...], total: N } where total is the current buffer length.
    """
    try:
        after = int(request.args.get('after', 0))
    except (ValueError, TypeError):
        after = 0

    current_len = len(log_buffer)

    if after >= current_len:
        return jsonify({'entries': [], 'total': current_len})

    # Return only new entries since the 'after' index   
    entries = list(log_buffer)[after:current_len]
    return jsonify({'entries': entries, 'total': current_len})


@app.route('/api/history', methods=['GET', 'DELETE'])
def api_history():
    """Return or clear time-series history for the portfolio value chart."""
    if request.method == 'DELETE':
        portfolio_history.clear()
        return jsonify({'success': True, 'message': 'History cleared.'})
    return jsonify(list(portfolio_history))


@app.route('/api/trades')
def api_trades():
    """Return recent trades from all strategies, newest first.
    
    For OPEN (BUY) trades, calculates unrealized P&L by fetching current
    market prices in a single batched request per strategy.
    """
    if controller.model is None:
        return jsonify([])
    try:
        all_trades = []
        seen = set()

        for name, strategy in controller.model.strategies.items():
            # ── Collect open-position symbols for a batched market data call ──
            open_symbols = list(set(
                t.get('symbol') for t in strategy.trades
                if t.get('status') == 'OPEN' and t.get('symbol') in strategy.positions
            ))
            md = strategy.market_data_provider.get_market_data(open_symbols) if open_symbols else {}

            for t in strategy.trades:
                # Build a unique key to avoid duplicates across strategies
                ts = t.get('timestamp', '')
                ts_str = ts.isoformat() if hasattr(ts, 'isoformat') else str(ts)
                key = f"{name}:{t.get('symbol','')}:{t.get('action','')}:{ts_str}:{t.get('price',0)}"
                if key not in seen:
                    seen.add(key)

                    entry = {
                        'strategy': name,
                        'symbol': t.get('symbol', ''),
                        'action': t.get('action', ''),
                        'shares': t.get('shares', 0),
                        'price': float(t.get('price', 0)),
                        'timestamp': ts_str,
                        'pnl': float(t.get('pnl', 0)),
                        'status': t.get('status', ''),
                        'decision_reason': t.get('decision_reason', ''),
                        'sentiment_score': float(t.get('sentiment_score', 0)),
                    }

                    # ── Unrealized P&L for OPEN positions ──
                    sym = t.get('symbol')
                    if t.get('status') == 'OPEN' and sym in md:
                        pos = strategy.positions.get(sym, {})
                        buy_price = pos.get('buy_price', 0)
                        current_price = getattr(md.get(sym), 'price', 0) if hasattr(md.get(sym), 'price') else 0
                        shares = t.get('shares', 0)
                        if buy_price > 0 and current_price > 0:
                            unrealized_pnl = (current_price - buy_price) * shares
                            entry['unrealized_pnl'] = round(unrealized_pnl, 2)
                            entry['current_price'] = round(current_price, 2)
                            entry['buy_price'] = round(buy_price, 2)
                            entry['pnl_change_pct'] = round(((current_price - buy_price) / buy_price) * 100, 2)
                        else:
                            entry['unrealized_pnl'] = 0.0
                    else:
                        entry['unrealized_pnl'] = 0.0

                    # For CLOSED trades, include buy_price for comparison
                    if t.get('status') == 'CLOSED' and t.get('buy_price'):
                        entry['buy_price'] = float(t['buy_price'])
                        entry['buy_timestamp'] = t['buy_timestamp'].isoformat() if hasattr(t['buy_timestamp'], 'isoformat') else str(t['buy_timestamp'])
                    all_trades.append(entry)
        # Sort newest first
        all_trades.sort(key=lambda x: x.get('timestamp', ''), reverse=True)
        return jsonify(all_trades[:250])  # Limit to last 250 trades
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/api/alerts')
def api_alerts():
    """Return positions nearing stop-loss or take-profit levels."""
    if controller.model is None:
        return jsonify([])
    try:
        alerts = []
        for name, strategy in controller.model.strategies.items():
            # Snapshot the positions dict to avoid "dictionary changed size during iteration"
            # when the background trading thread adds/removes positions concurrently.
            for symbol, pos in list(strategy.positions.items()):
                # Get current price
                md = strategy.market_data_provider.get_market_data([symbol])
                if symbol not in md:
                    continue
                current_price = md[symbol].price
                buy_price = pos['buy_price']
                stop_loss = pos['stop_loss']
                take_profit = pos['take_profit']

                # Calculate distances as percentages of buy price
                sl_distance_pct = ((current_price - stop_loss) / buy_price) * 100
                tp_distance_pct = ((take_profit - current_price) / buy_price) * 100

                # Determine which trigger is closer and by how much
                if sl_distance_pct <= tp_distance_pct:
                    closest_trigger = 'SL'
                    closest_distance_pct = max(sl_distance_pct, 0)  # 0% means AT stop loss
                else:
                    closest_trigger = 'TP'
                    closest_distance_pct = max(tp_distance_pct, 0)

                pnl_pct = ((current_price - buy_price) / buy_price) * 100

                # Include position if within 2% of either trigger
                if closest_distance_pct <= 2.0 or abs(sl_distance_pct) <= 2.0 or abs(tp_distance_pct) <= 2.0:
                    severity = 'critical' if closest_distance_pct <= 0.3 else ('warning' if closest_distance_pct <= 1.0 else 'info')
                    alerts.append({
                        'symbol': symbol,
                        'strategy': name,
                        'buy_price': round(buy_price, 2),
                        'current_price': round(current_price, 2),
                        'stop_loss': round(stop_loss, 2),
                        'take_profit': round(take_profit, 2),
                        'shares': pos['shares'],
                        'pnl_pct': round(pnl_pct, 2),
                        'closest_trigger': closest_trigger,
                        'closest_distance_pct': round(closest_distance_pct, 2),
                        'sl_distance_pct': round(sl_distance_pct, 2),
                        'tp_distance_pct': round(tp_distance_pct, 2),
                        'severity': severity,
                    })

        # Sort: most urgent first (closest distance, critical > warning > info)
        severity_order = {'critical': 0, 'warning': 1, 'info': 2}
        alerts.sort(key=lambda a: (severity_order.get(a['severity'], 3), a['closest_distance_pct']))
        return jsonify(alerts)
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/api/reset', methods=['POST'])
def api_reset():
    """Force-reset the controller state if the model is stuck."""
    with controller._lock:
        # Stop the model if it's still alive
        if controller.model is not None:
            try:
                controller.model.stop()
            except Exception:
                pass
        # Wait for the thread to finish (don't join — just orphan it as daemon)
        controller.running = False
        controller.model = None
        controller.thread = None
    portfolio_history.clear()
    log_buffer.clear()
    logging.getLogger('dashboard').warning("[DASHBOARD] Controller state force-reset.")
    return jsonify({'success': True, 'message': 'Controller state reset. Click Start to begin.'})


@app.route('/api/portfolio')
def api_portfolio():
    """Return a lightweight portfolio snapshot (for polling)."""
    status = controller.get_status()
    return jsonify(status.get('portfolio', {}))


# ──────────────────────────────────────────────────────────────
# Entry Point
# ──────────────────────────────────────────────────────────────

if __name__ == '__main__':
    import platform
    bind_host = '127.0.0.1' if platform.system() == 'Windows' else '0.0.0.0'
    print("=" * 60)
    print("  NEW MODEL - Trading Dashboard")
    print("=" * 60)
    print(f"  Open http://{bind_host}:5000 in your browser")
    print("=" * 60)
    app.run(debug=False, port=5000, threaded=True, host=bind_host)
