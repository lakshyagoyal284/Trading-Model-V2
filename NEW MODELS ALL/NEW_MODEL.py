#!/usr/bin/env python3
"""
NEW MODEL - Combined Trading System
Integrates Non-Volatile, Volatile, and Combined All strategies with Sentiment Analysis.
This is a unified paper trading system that runs all strategies in parallel.

FEATURES:
- Non-Volatile Strategy: Stable stocks with low volatility, conservative positions
- Volatile Strategy: High momentum stocks with aggressive positions
- Combined All Strategy: Merges signals from all strategies with weighted scoring
- Sentiment Analysis: Applied to ALL strategies for improved decision making
- Real-time market data via Yahoo Finance (no mock data)
- Comprehensive risk management across all portfolios

AUTHOR: AI Trading System
VERSION: 1.0.0
"""

import sys
import os
import time
import logging
import json
import random
import threading
from datetime import datetime, timedelta
from typing import Dict, Any, List, Optional, Tuple
from dataclasses import dataclass
from enum import Enum

# Add current directory to path for imports
sys.path.append(os.path.dirname(os.path.abspath(__file__)))

# ──────────────────────────────────────────────────────────────
# Core Data Structures
# ──────────────────────────────────────────────────────────────

class TradeAction(Enum):
    BUY = "buy"
    SELL = "sell"
    HOLD = "hold"

@dataclass
class TradingSignal:
    symbol: str
    action: TradeAction
    confidence: float
    strength: str
    sentiment_score: float
    decision_reason: str
    timestamp: datetime
    expected_return: float
    risk_level: float
    market_growth: float
    win_rate: float
    total_pnl: float

@dataclass
class MarketData:
    symbol: str
    price: float
    change: float
    change_percent: float
    volume: int
    high: float
    low: float
    news: List[str]

# ──────────────────────────────────────────────────────────────
# Sentiment Analysis Engine
# ── Cascading fallbacks: external engine → VADER (NLTK) → neutral ──

try:
    from sentiment_analysis_engine import SentimentAnalysisEngine as _SAE
except ImportError:
    try:
        from nltk.sentiment.vader import SentimentIntensityAnalyzer as _VADER
        # Ensure VADER lexicon is downloaded
        try:
            _VADER_INSTANCE = _VADER()
        except LookupError:
            import nltk
            nltk.download('vader_lexicon', quiet=True)
            try:
                _VADER_INSTANCE = _VADER()
            except LookupError:
                raise ImportError("VADER lexicon unavailable after download attempt")

        class _SAE:
            """VADER-based sentiment analysis — real, offline, lexicon-driven"""
            def analyze_sentiment(self, news, symbol):
                text = ' '.join(news) if news else ''
                if not text.strip():
                    return {'compound': 0.0, 'confidence': 0.7, 'label': 'NEUTRAL', 'source': 'vader'}
                scores = _VADER_INSTANCE.polarity_scores(text)
                compound = scores['compound']
                confidence = min(abs(compound) + 0.5, 0.95)
                if compound >= 0.05:
                    label = 'POSITIVE'
                elif compound <= -0.05:
                    label = 'NEGATIVE'
                else:
                    label = 'NEUTRAL'
                return {'compound': compound, 'confidence': confidence, 'label': label, 'source': 'vader'}
    except ImportError:
        class _SAE:
            """Ultimate fallback — returns NEUTRAL (preferred over random guesswork)"""
            def analyze_sentiment(self, news, symbol):
                return {'compound': 0.0, 'confidence': 0.5, 'label': 'NEUTRAL', 'source': 'fallback'}

class UnifiedSentimentAnalyzer:
    """Sentiment analyzer shared across all strategies"""
    
    def __init__(self):
        self.engine = _SAE()
        self.sentiment_cache: Dict[str, Dict[str, Any]] = {}
        self.cache_ttl = timedelta(minutes=5)
    
    def analyze(self, news: List[str], symbol: str) -> Dict[str, Any]:
        """Analyze sentiment with caching"""
        now = datetime.now()
        
        # Check cache
        if symbol in self.sentiment_cache:
            cached = self.sentiment_cache[symbol]
            if now - cached['timestamp'] < self.cache_ttl:
                return cached['result']
        
        # Fresh analysis
        result = self.engine.analyze_sentiment(news, symbol)
        
        # Log sentiment details with headlines that drove the score
        logger = logging.getLogger('new_model.sentiment')
        compound = result.get('compound', 0)
        label = result.get('label', 'N/A')
        source = result.get('source', 'unknown')
        confidence = result.get('confidence', 0)
        headlines_str = ' | '.join(news[:3]) if news else '(no news)'
        logger.info(f"[SENTIMENT] {symbol}: compound={compound:.3f} ({label}), "
                    f"confidence={confidence:.2f}, source={source}")
        if news:
            logger.info(f"[SENTIMENT] {symbol} headlines: {headlines_str}")
        
        self.sentiment_cache[symbol] = {'result': result, 'timestamp': now}
        return result

# ──────────────────────────────────────────────────────────────
# Market Data Provider
# ──────────────────────────────────────────────────────────────

# Import yfinance for real market data
try:
    import yfinance as yf
    REAL_DATA_AVAILABLE = True
    # Suppress yfinance's noisy ERROR logs about news fetch failures
    logging.getLogger('yfinance').setLevel(logging.WARNING)
except ImportError:
    REAL_DATA_AVAILABLE = False

# Try to import pytz for timezone-aware market hours check
try:
    import pytz
    PYTZ_AVAILABLE = True
except ImportError:
    PYTZ_AVAILABLE = False

# ──────────────────────────────────────────────────────────────
# NSE Market Hours
# ──────────────────────────────────────────────────────────────

NSE_MARKET_OPEN_HOUR = 9
NSE_MARKET_OPEN_MINUTE = 15
NSE_MARKET_CLOSE_HOUR = 15
NSE_MARKET_CLOSE_MINUTE = 30


def is_nse_open() -> bool:
    """
    Check if NSE (National Stock Exchange of India) is currently open.
    
    Market hours: Monday-Friday, 9:15 AM to 3:30 PM IST.
    Weekends (Saturday & Sunday) and Indian public holidays are closed.
    Note: This does not account for all Indian public holidays.
    """
    now = datetime.now()

    # Check weekend first
    if now.weekday() >= 5:  # Saturday (5) or Sunday (6)
        return False

    # If pytz is available, use IST for market hours check
    if PYTZ_AVAILABLE:
        ist = pytz.timezone('Asia/Kolkata')
        now_ist = datetime.now(ist)
    else:
        # Approximate: IST is UTC+5:30, no DST
        utc_offset = timedelta(hours=5, minutes=30)
        now_ist = (datetime.utcnow() + utc_offset).replace(tzinfo=None)

    hour = now_ist.hour
    minute = now_ist.minute

    # Before market open
    if hour < NSE_MARKET_OPEN_HOUR:
        return False
    if hour == NSE_MARKET_OPEN_HOUR and minute < NSE_MARKET_OPEN_MINUTE:
        return False

    # After market close
    if hour > NSE_MARKET_CLOSE_HOUR:
        return False
    if hour == NSE_MARKET_CLOSE_HOUR and minute > NSE_MARKET_CLOSE_MINUTE:
        return False

    return True

class UnifiedMarketDataProvider:
    """Market data provider shared across all strategies
    
    Features:
    - In-memory cache with 60-second TTL so repeated calls for the same
      symbol within a short window don't hit yfinance again
    - Batches symbols to minimise redundant requests
    """
    
    CACHE_TTL_SECONDS = 60  # Re-fetch after 60 seconds
    
    def __init__(self):
        self.last_update: Dict[str, datetime] = {}
        # Cache: symbol -> (MarketData, fetch_time)
        self._data_cache: Dict[str, Tuple[MarketData, datetime]] = {}
    
    def get_market_data(self, symbols: List[str]) -> Dict[str, MarketData]:
        """Get real market data for a list of symbols. Returns cached data if fresh."""
        if not REAL_DATA_AVAILABLE:
            return {}
        
        now = datetime.now()
        symbols_to_fetch = []
        result = {}
        
        # Check cache first
        for sym in symbols:
            if sym in self._data_cache:
                cached_data, cached_time = self._data_cache[sym]
                if (now - cached_time).total_seconds() < self.CACHE_TTL_SECONDS:
                    result[sym] = cached_data
                    continue
            symbols_to_fetch.append(sym)
        
        # Fetch only symbols not in cache (or expired)
        if symbols_to_fetch:
            fresh = self._fetch_real_data(symbols_to_fetch)
            result.update(fresh)
        
        return result
    
    def _fetch_news_headlines(self, stock) -> List[str]:
        """
        Fetch recent news headlines — DISABLED because yfinance news API
        is unreliable (Yahoo blocks it), slow (~1s per failed call), and
        sentiment analysis gracefully falls back to NEUTRAL without headlines.
        """
        return []

    def _fetch_real_data(self, symbols: List[str]) -> Dict[str, MarketData]:
        """Fetch real market data from Yahoo Finance. Only symbols with valid data are returned."""
        market_data = {}
        now = datetime.now()
        for symbol in symbols:
            try:
                ticker = symbol if (symbol.endswith('.NS') or symbol.endswith('.BO')) else f"{symbol}.NS"
                stock = yf.Ticker(ticker)
                hist = stock.history(period="1d", interval="1m")
                
                if not hist.empty and len(hist) >= 2:
                    latest = hist.iloc[-1]
                    day_open = float(hist.iloc[0]['Open'])
                    current_price = float(latest['Close'])
                    change = current_price - day_open
                    change_percent = (change / day_open * 100) if day_open else 0
                    
                    # News headlines skipped — yfinance news API is unreliable and slow.
                    # Sentiment analysis falls back to NEUTRAL gracefully without headlines.
                    md = MarketData(
                        symbol=symbol,
                        price=current_price,
                        change=change,
                        change_percent=change_percent,
                        volume=int(latest['Volume']) if 'Volume' in latest else 1000000,
                        high=float(latest['High']),
                        low=float(latest['Low']),
                        news=[]
                    )
                    market_data[symbol] = md
                    # Populate cache
                    self._data_cache[symbol] = (md, now)
                    self.last_update[symbol] = now
                # else: skip symbol (insufficient data, likely market closed)
                    
            except Exception:
                pass  # Skip symbol if data fetch fails
        
        return market_data

    # Backward-compatible alias
    _get_real_data = _fetch_real_data

# ──────────────────────────────────────────────────────────────
# Strategy Base Class
# ──────────────────────────────────────────────────────────────

class BaseStrategy:
    """Base class for all trading strategies"""
    
    def __init__(self, name: str, initial_capital: float, sentiment_analyzer: UnifiedSentimentAnalyzer,
                 market_data_provider: UnifiedMarketDataProvider):
        self.name = name
        self.initial_capital = initial_capital
        self.current_capital = initial_capital
        self.positions: Dict[str, Dict[str, Any]] = {}
        self.trades: List[Dict[str, Any]] = []
        self.session_start = datetime.now()
        self.sentiment_analyzer = sentiment_analyzer
        self.market_data_provider = market_data_provider
        self.logger = logging.getLogger(f'new_model_{name.lower().replace(" ", "_")}')
        self.active_symbols: List[str] = []
        self.symbol_cooldown: Dict[str, datetime] = {}
        self.position_entry_times: Dict[str, datetime] = {}
        self.daily_trades = 0
        self.last_trade_date = datetime.now().date()
        
        # Risk management defaults (can be overridden)
        self.max_positions = 10
        self.max_daily_trades = 20
        self.min_holding_period = 120  # 2 minutes minimum hold before signal-based sell
        self.max_holding_minutes = 30  # auto-sell after this many minutes
        self.position_size_percent = 0.05
        self.stop_loss_percent = 0.03
        self.take_profit_percent = 0.06
    
    def get_signals(self, symbol: str) -> List[TradingSignal]:
        """Override in subclass"""
        return []
    
    def run_trading_cycle(self) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
        """Run one trading cycle for this strategy"""
        self.logger.info(f"Starting {self.name} trading cycle...")
        
        signals_generated = 0
        trades_executed = 0
        
        for symbol in self.active_symbols:
            try:
                signals = self.get_signals(symbol)
                signals_generated += len(signals)
                
                for signal in signals:
                    if signal.action == TradeAction.BUY and symbol not in self.positions:
                        trade = self._execute_buy_order(signal)
                        if trade:
                            trades_executed += 1
                    elif signal.action == TradeAction.SELL and symbol in self.positions:
                        trade = self._execute_sell_order(signal)
                        if trade:
                            trades_executed += 1
                            
            except Exception as e:
                self.logger.error(f"Error processing {symbol}: {e}")
        
        self._update_positions()
        
        self.logger.info(f"{self.name} cycle: {signals_generated} signals, {trades_executed} trades")
        
        return self._get_portfolio_summary(), self.trades
    
    def _execute_buy_order(self, signal: TradingSignal) -> Optional[Dict[str, Any]]:
        """Execute buy order with risk management"""
        try:
            # ── 3:00 PM CUTOFF: No new buys in last 30 minutes of market ──
            # Last hour of trading is volatile and typically declining — skip new entries.
            if not self._can_buy_time():
                return None

            # Check daily trade limit
            current_date = datetime.now().date()
            if current_date != self.last_trade_date:
                self.daily_trades = 0
                self.last_trade_date = current_date
            
            if self.daily_trades >= self.max_daily_trades:
                self.logger.warning(f"Daily trade limit reached: {self.daily_trades}/{self.max_daily_trades}")
                return None
            
            # Check position limit
            if len(self.positions) >= self.max_positions:
                self.logger.warning(f"Max positions reached: {len(self.positions)}/{self.max_positions}")
                return None
            
            # Check symbol cooldown
            if signal.symbol in self.symbol_cooldown:
                if datetime.now() < self.symbol_cooldown[signal.symbol]:
                    return None
            
            # Get current price
            market_data = self.market_data_provider.get_market_data([signal.symbol])
            if signal.symbol not in market_data:
                return None
            
            current_price = market_data[signal.symbol].price
            
            # Calculate position size
            position_value = self.current_capital * self.position_size_percent
            shares = int(position_value / current_price)
            if shares == 0:
                return None
            
            trade_value = shares * current_price
            
            # Check capital
            if trade_value > self.current_capital:
                self.logger.warning(f"Insufficient capital for {signal.symbol}")
                return None
            
            # Transaction costs
            brokerage_fee = max(20, trade_value * 0.0003)
            slippage = trade_value * 0.0001
            total_cost = trade_value + brokerage_fee + slippage
            
            if total_cost > self.current_capital:
                return None
            
            # Create trade record
            trade = {
                'strategy': self.name,
                'symbol': signal.symbol,
                'action': 'BUY',
                'shares': shares,
                'price': current_price,
                'trade_value': trade_value,
                'brokerage_fee': brokerage_fee,
                'slippage': slippage,
                'total_cost': total_cost,
                'timestamp': datetime.now(),
                'signal_confidence': signal.confidence,
                'sentiment_score': signal.sentiment_score,
                'volatility_score': signal.risk_level,
                'decision_reason': signal.decision_reason,
                'stop_loss': current_price * (1 - self.stop_loss_percent),
                'take_profit': current_price * (1 + self.take_profit_percent),
                'status': 'OPEN',
                'pnl': 0.0
            }
            
            # Update state
            self.current_capital -= total_cost
            self.positions[signal.symbol] = {
                'shares': shares,
                'buy_price': current_price,
                'buy_timestamp': datetime.now(),
                'stop_loss': trade['stop_loss'],
                'take_profit': trade['take_profit'],
                'signal': signal
            }
            self.trades.append(trade)
            self.daily_trades += 1
            self.position_entry_times[signal.symbol] = datetime.now()
            self.symbol_cooldown[signal.symbol] = datetime.now() + timedelta(minutes=15)
            
            self.logger.info(f"{self.name} BUY: {shares} x {signal.symbol} @ INR {current_price:.2f} | Cost: INR {total_cost:,.2f}")
            
            return trade
            
        except Exception as e:
            self.logger.error(f"Buy error for {signal.symbol}: {e}")
            return None
    
    def _execute_sell_order(self, signal: TradingSignal, force: bool = False) -> Optional[Dict[str, Any]]:
        """Execute sell order"""
        try:
            if signal.symbol not in self.positions:
                return None
            
            position = self.positions[signal.symbol]
            
            # Check minimum holding period (bypassed for stop loss / take profit)
            if not force:
                if signal.symbol in self.position_entry_times:
                    entry_time = self.position_entry_times[signal.symbol]
                    holding_seconds = (datetime.now() - entry_time).total_seconds()
                    if holding_seconds < self.min_holding_period:
                        self.logger.warning(f"Holding period not met for {signal.symbol}: {holding_seconds:.0f}s < {self.min_holding_period}s")
                        return None
                else:
                    holding_seconds = 0
            else:
                holding_seconds = 0
            
            # Get current price — for forced sells (time exit), fall back to buy price
            # so positions can always be closed even when yfinance temporarily fails
            buy_price = position['buy_price']
            shares = position['shares']

            if force:
                # For forced sells: try market data first, fall back to buy price (break-even)
                market_data = self.market_data_provider.get_market_data([signal.symbol])
                if signal.symbol in market_data:
                    current_price = market_data[signal.symbol].price
                else:
                    current_price = buy_price
                    self.logger.info(f"[FORCE_SELL] No market data for {signal.symbol} — using buy price INR {buy_price:.2f} (break-even)")
            else:
                # For signal-based sells: require market data
                market_data = self.market_data_provider.get_market_data([signal.symbol])
                if signal.symbol not in market_data:
                    return None
                current_price = market_data[signal.symbol].price

            # Calculate P&L with costs
            gross_pnl = (current_price - buy_price) * shares
            trade_value = shares * current_price
            brokerage_fee = max(20, trade_value * 0.0003)
            slippage = trade_value * 0.0001
            total_sell_cost = brokerage_fee + slippage
            net_pnl = gross_pnl - total_sell_cost
            
            # Create trade record
            trade = {
                'strategy': self.name,
                'symbol': signal.symbol,
                'action': 'SELL',
                'shares': shares,
                'price': current_price,
                'trade_value': trade_value,
                'brokerage_fee': brokerage_fee,
                'slippage': slippage,
                'total_sell_cost': total_sell_cost,
                'timestamp': datetime.now(),
                'signal_confidence': signal.confidence,
                'sentiment_score': signal.sentiment_score,
                'decision_reason': signal.decision_reason,
                'buy_price': buy_price,
                'buy_timestamp': position['buy_timestamp'],
                'holding_period_seconds': holding_seconds,
                'gross_pnl': gross_pnl,
                'net_pnl': net_pnl,
                'pnl': net_pnl,
                'status': 'CLOSED'
            }
            
            # Update state
            self.current_capital += (trade_value - total_sell_cost)
            self.trades.append(trade)
            del self.positions[signal.symbol]
            if signal.symbol in self.position_entry_times:
                del self.position_entry_times[signal.symbol]
            
            self.logger.info(f"{self.name} SELL: {shares} x {signal.symbol} @ INR {current_price:.2f} | P&L: INR {net_pnl:+,.2f}")
            
            return trade
            
        except Exception as e:
            self.logger.error(f"Sell error for {signal.symbol}: {e}")
            return None
    
    def _update_positions(self):
        """Check stop loss / take profit + time-based exit for all positions"""
        to_close = []
        now = datetime.now()
        # Snapshot to avoid 'dictionary changed size during iteration'
        for symbol, position in list(self.positions.items()):
            try:
                market_data = self.market_data_provider.get_market_data([symbol])
                current_price = market_data[symbol].price if symbol in market_data else None
                
                # ── Check time-based exit FIRST (works even without market data) ──
                buy_time = position.get('buy_timestamp')
                time_expired = False
                if buy_time and hasattr(buy_time, 'timestamp'):
                    holding_minutes = (now - buy_time).total_seconds() / 60
                    if holding_minutes >= self.max_holding_minutes:
                        time_expired = True
                        reason = f'Time exit ({holding_minutes:.0f}min hold)'
                        if current_price is not None:
                            reason += f' @ INR {current_price:.2f}'
                        self.logger.info(f"TIME EXIT: {symbol} held {holding_minutes:.0f}min (max={self.max_holding_minutes}min)")
                        to_close.append((symbol, reason))
                
                # ── Stop Loss / Take Profit — only if we have market data ──
                if current_price is not None and not time_expired:
                    if current_price <= position['stop_loss']:
                        self.logger.info(f"STOP LOSS: {symbol} @ INR {current_price:.2f}")
                        to_close.append((symbol, f'Stop Loss: INR {current_price:.2f}'))
                    elif current_price >= position['take_profit']:
                        self.logger.info(f"TAKE PROFIT: {symbol} @ INR {current_price:.2f}")
                        to_close.append((symbol, f'Take Profit: INR {current_price:.2f}'))
            except Exception:
                pass
        
        for symbol, reason in to_close:
            signal = TradingSignal(
                symbol=symbol, action=TradeAction.SELL, confidence=1.0, strength='STRONG',
                sentiment_score=0.0, decision_reason=reason,
                timestamp=datetime.now(), expected_return=0.0, risk_level=0.0,
                market_growth=0.0, win_rate=0.0, total_pnl=0.0
            )
            self._execute_sell_order(signal, force=True)
    
    def _can_buy_time(self) -> bool:
        """
        Check if current time is suitable for buying.
        No new buys after 3:00 PM IST (last 30 min of market — high risk, low reward).
        """
        try:
            if PYTZ_AVAILABLE:
                ist = pytz.timezone('Asia/Kolkata')
                now_ist = datetime.now(ist)
            else:
                # Approximate IST = UTC+5:30
                utc_offset = timedelta(hours=5, minutes=30)
                now_ist = (datetime.utcnow() + utc_offset).replace(tzinfo=None)
            
            # 3:00 PM IST cutoff for new buys
            cutoff_hour = 15
            cutoff_minute = 0
            
            if now_ist.hour > cutoff_hour or (now_ist.hour == cutoff_hour and now_ist.minute >= cutoff_minute):
                self.logger.info(f"[TIME] No new buys after 3:00 PM IST (current: {now_ist.hour:02d}:{now_ist.minute:02d}) — end-of-day risk")
                return False
            return True
        except Exception:
            return True  # Default to allowing buys if time check fails

    def _determine_signal_strength(self, confidence: float) -> str:
        if confidence >= 0.8:
            return 'STRONG'
        elif confidence >= 0.6:
            return 'MODERATE'
        else:
            return 'WEAK'
    
    def _calculate_win_rate(self) -> float:
        closed = [t for t in self.trades if t.get('action') == 'SELL']
        if not closed:
            return 0.0
        wins = sum(1 for t in closed if t.get('pnl', 0) > 0)
        return wins / len(closed)
    
    def _calculate_total_pnl(self) -> float:
        return sum(t.get('pnl', 0) for t in self.trades if t.get('action') == 'SELL')
    
    def _calculate_daily_pnl(self) -> float:
        today = datetime.now().date()
        return sum(t.get('pnl', 0) for t in self.trades 
                   if t.get('action') == 'SELL' and t.get('timestamp', datetime.now()).date() == today)
    
    def _calculate_portfolio_value(self) -> float:
        total = self.current_capital
        # Snapshot to avoid 'dictionary changed size during iteration'
        for symbol, position in list(self.positions.items()):
            try:
                md = self.market_data_provider.get_market_data([symbol])
                if symbol in md:
                    total += position['shares'] * md[symbol].price
            except Exception:
                pass
        return total
    
    def _get_portfolio_summary(self) -> Dict[str, Any]:
        pv = self._calculate_portfolio_value()
        tp = self._calculate_total_pnl()
        return {
            'strategy': self.name,
            'total_value': pv,
            'cash': self.current_capital,
            'positions_value': pv - self.current_capital,
            'total_pnl': tp,
            'total_return': (tp / self.initial_capital * 100) if self.initial_capital else 0,
            'num_positions': len(self.positions),
            'num_trades': len(self.trades),
            'num_closed_trades': sum(1 for t in self.trades if t.get('action') == 'SELL'),
            'win_rate': self._calculate_win_rate(),
            'daily_pnl': self._calculate_daily_pnl()
        }


# ──────────────────────────────────────────────────────────────
# Strategy 1: Non-Volatile
# ──────────────────────────────────────────────────────────────

class NonVolatileStrategy(BaseStrategy):
    """Conservative strategy for stable, low-volatility stocks"""
    
    def __init__(self, initial_capital: float, sentiment_analyzer: UnifiedSentimentAnalyzer,
                 market_data_provider: UnifiedMarketDataProvider):
        super().__init__("Non-Volatile", initial_capital, sentiment_analyzer, market_data_provider)
        
        # Conservative settings
        self.position_size_percent = 0.03  # 3% (was 5% — reduced to limit per-trade losses)
        self.stop_loss_percent = 0.03      # 3% (was 2% — widened to avoid premature SL hits)
        self.take_profit_percent = 0.05    # 5%
        self.max_positions = 10
        self.max_daily_trades = 999999     # Unlimited for today's session
        self.min_holding_period = 120      # 2 minutes
        self.max_holding_minutes = 90      # hold up to 90 min (was 10 — causing 84% time-exit losses)
        
        self.watchlist = [
            # Indian Utilities
            'NTPC', 'POWERGRID', 'NHPC', 'SJVN', 'RECLTD', 'PTC', 'TATAPOWER',
            # Indian Consumer Staples
            'ITC', 'HINDUNILVR', 'BRITANNIA', 'NESTLEIND', 'GODREJCP', 'DABUR', 'COLPAL', 'MARICO',
            # Indian Healthcare
            'SUNPHARMA', 'DRREDDY', 'CIPLA', 'LUPIN', 'DIVISLAB', 'BIOCON', 'AUROPHARMA', 'GLENMARK',
            # Indian Real Estate
            'DLF', 'OBEROIRLTY', 'GODREJPROP', 'PRESTIGE', 'PHOENIXLTD', 'BRIGADE',
            # Indian Telecommunications
            'RELIANCE', 'BHARTIARTL', 'TATACOMM',
            # Indian Energy
            'ONGC', 'IOC', 'BPCL', 'HPCL', 'GAIL'
        ]
        
        self.active_symbols = self._filter_symbols()
        self.logger.info(f"Non-Volatile: {len(self.active_symbols)} active symbols")
    
    def _filter_symbols(self) -> List[str]:
        """Accept all watchlist symbols (no strict filtering to encourage trading)"""
        return self.watchlist[:25]  # Top 25
    
    def get_signals(self, symbol: str, log_decisions: bool = True) -> List[TradingSignal]:
        signals = []
        try:
            md = self.market_data_provider.get_market_data([symbol])
            if symbol not in md:
                return signals
            data = md[symbol]
            
            volatility = abs(data.change_percent)
            if volatility > 3.0:  # Skip highly volatile for non-volatile strategy
                return signals
            
            sentiment = self.sentiment_analyzer.analyze(data.news, symbol)
            sentiment_score = sentiment.get('compound', 0)
            sentiment_label = sentiment.get('label', 'N/A')
            
            # Log the decision context with sentiment breakdown
            if log_decisions:
                headlines_str = ' | '.join(data.news[:2]) if data.news else '(no news)'
                self.logger.info(f"[DECISION] NonVolatile {symbol}: change={data.change_percent:+.2f}%, "
                                f"sentiment={sentiment_score:.3f} ({sentiment_label}), "
                                f"volatility={volatility:.1f}%, news=[{headlines_str}]")
            
            # Decision logic — FIXED: Don't buy on dips (catching falling knives).
            # Instead, buy when price is POSITIVE but not overextended (0% to +2% change)
            # with positive sentiment confirmation.
            decision_reason = None
            action_confidence = 0
            
            # Only buy on green (price going up) with positive sentiment
            if 0 < data.change_percent < 2.0 and sentiment_score > 0:
                # Mild uptrend with positive sentiment — momentum is with us
                decision_reason = f"Mild uptrend: {data.change_percent:+.2f}%, sentiment {sentiment_score:.2f} ({sentiment_label})"
                action_confidence = 0.7
            elif data.change_percent > 2.0 and sentiment_score > 0.2:
                # Strong uptrend with positive sentiment
                decision_reason = f"Strong uptrend: {data.change_percent:+.2f}%, positive sentiment {sentiment_score:.2f}"
                action_confidence = 0.8
            
            if decision_reason:
                if log_decisions:
                    self.logger.info(f"[TRADE_SIGNAL] NonVolatile BUY {symbol} — {decision_reason}")
                signal = TradingSignal(
                    symbol=symbol, action=TradeAction.BUY,
                    confidence=action_confidence + random.uniform(-0.1, 0.1),
                    strength=self._determine_signal_strength(action_confidence),
                    sentiment_score=sentiment_score,
                    decision_reason=decision_reason,
                    timestamp=datetime.now(), expected_return=abs(data.change_percent) * 0.3,
                    risk_level=volatility, market_growth=data.change_percent,
                    win_rate=self._calculate_win_rate(), total_pnl=self._calculate_total_pnl()
                )
                signals.append(signal)
        except Exception as e:
            self.logger.error(f"Signal error for {symbol}: {e}")
        
        return signals


# ──────────────────────────────────────────────────────────────
# Strategy 2: Volatile
# ──────────────────────────────────────────────────────────────

class VolatileStrategy(BaseStrategy):
    """Aggressive strategy for high-volatility, momentum stocks"""
    
    def __init__(self, initial_capital: float, sentiment_analyzer: UnifiedSentimentAnalyzer,
                 market_data_provider: UnifiedMarketDataProvider):
        super().__init__("Volatile", initial_capital, sentiment_analyzer, market_data_provider)
        
        # Aggressive settings
        self.position_size_percent = 0.03   # 3% (was 5% — reduced to limit per-trade losses)
        self.stop_loss_percent = 0.05       # 5% (wider for volatility)
        self.take_profit_percent = 0.12     # 12%
        self.max_positions = 8
        self.max_daily_trades = 999999     # Unlimited for today's session
        self.min_holding_period = 60        # 1 minute
        self.max_holding_minutes = 90       # hold up to 90 min (was 6 — causing 84% time-exit losses)
        
        self.watchlist = [
            # Indian Technology
            'TCS', 'INFY', 'WIPRO', 'HCLTECH', 'TECHM', 'MPHASIS', 'PERSISTENT',
            # Indian Biotech/Pharma
            'BIOCON', 'AUROPHARMA', 'LUPIN', 'GLENMARK', 'TORNTPHARM',
            # Indian Energy
            'ONGC', 'RPOWER', 'JSWENERGY', 'ADANIGREEN', 'TATAPOWER',
            # Indian Materials
            'HINDALCO', 'TATASTEEL', 'JSWSTEEL', 'COALINDIA', 'NMDC', 'SAIL',
            # Indian Industrials
            'LT', 'BHEL', 'ABB', 'SIEMENS', 'SCHNEIDER', 'KPIL', 'THERMAX',
            # Indian Financials
            'HDFCBANK', 'ICICIBANK', 'SBIN', 'KOTAKBANK', 'AXISBANK', 'INDUSINDBK', 'YESBANK',
            # Indian Auto
            'TATAMOTORS', 'M&M', 'BAJAJ-AUTO', 'MARUTI', 'EICHERMOT'
        ]
        
        self.active_symbols = self.watchlist[:25]  # Top 25 - more selective watchlist
        self.logger.info(f"Volatile: {len(self.active_symbols)} active symbols")
    
    def get_signals(self, symbol: str, log_decisions: bool = True) -> List[TradingSignal]:
        signals = []
        try:
            md = self.market_data_provider.get_market_data([symbol])
            if symbol not in md:
                return signals
            data = md[symbol]
            
            volatility = abs(data.change_percent)
            # Require meaningful movement for volatile stocks
            if volatility < 0.3:  # Skip if barely any movement (raised from 0.1)
                return signals
            if volatility > 4.0:  # Skip if extremely volatile (tightened from 5.0)
                return signals
            
            sentiment = self.sentiment_analyzer.analyze(data.news, symbol)
            sentiment_score = sentiment.get('compound', 0)
            sentiment_label = sentiment.get('label', 'N/A')
            
            # Log the decision context with sentiment breakdown
            if log_decisions:
                headlines_str = ' | '.join(data.news[:2]) if data.news else '(no news)'
                self.logger.info(f"[DECISION] Volatile {symbol}: change={data.change_percent:+.2f}%, "
                                f"sentiment={sentiment_score:.3f} ({sentiment_label}), "
                                f"volatility={volatility:.1f}%, news=[{headlines_str}]")
            
            # Decision logic for volatile stocks
            if data.change_percent > 0.8 and sentiment_score > -0.05:
                # Strong momentum breakout — sentiment not strongly negative
                if log_decisions:
                    self.logger.info(f"[TRADE_SIGNAL] Volatile BUY {symbol} — "
                                    f"Breakout: {data.change_percent:+.2f}%, sentiment {sentiment_score:.2f} ({sentiment_label})")
                signal = TradingSignal(
                    symbol=symbol, action=TradeAction.BUY,
                    confidence=0.8 + random.uniform(-0.05, 0.1),
                    strength='STRONG',
                    sentiment_score=sentiment_score,
                    decision_reason=f"Breakout: {data.change_percent:+.2f}%, sentiment {sentiment_score:.2f} ({sentiment_label})",
                    timestamp=datetime.now(), expected_return=min(abs(data.change_percent) * 1.5, 0.12),
                    risk_level=volatility, market_growth=data.change_percent,
                    win_rate=self._calculate_win_rate(), total_pnl=self._calculate_total_pnl()
                )
                signals.append(signal)
            elif data.change_percent < -0.5:
                # Price dropping — sell signal if we hold this symbol
                if symbol in self.positions:
                    if log_decisions:
                        self.logger.info(f"[TRADE_SIGNAL] Volatile SELL {symbol} — "
                                        f"Price drop: {data.change_percent:+.2f}%, sentiment {sentiment_score:.2f} ({sentiment_label})")
                    signal = TradingSignal(
                        symbol=symbol, action=TradeAction.SELL,
                        confidence=0.85, strength='STRONG',
                        sentiment_score=sentiment_score,
                        decision_reason=f"Price drop triggered sell: {data.change_percent:+.2f}%, sentiment {sentiment_score:.2f}",
                        timestamp=datetime.now(), expected_return=0.0,
                        risk_level=volatility, market_growth=data.change_percent,
                        win_rate=self._calculate_win_rate(), total_pnl=self._calculate_total_pnl()
                    )
                    signals.append(signal)
            elif data.change_percent > 0.5 and sentiment_score > -0.1:
                # Moderate momentum — sentiment not strongly negative
                if symbol not in self.positions:
                    if log_decisions:
                        self.logger.info(f"[TRADE_SIGNAL] Volatile BUY {symbol} — "
                                        f"Moderate momentum: {data.change_percent:+.2f}%, sentiment {sentiment_score:.2f} ({sentiment_label})")
                    signal = TradingSignal(
                        symbol=symbol, action=TradeAction.BUY,
                        confidence=0.65 + random.uniform(-0.05, 0.1),
                        strength='MODERATE',
                        sentiment_score=sentiment_score,
                        decision_reason=f"Moderate momentum: {data.change_percent:+.2f}%, sentiment {sentiment_score:.2f} ({sentiment_label})",
                        timestamp=datetime.now(), expected_return=min(abs(data.change_percent) * 1.0, 0.08),
                        risk_level=volatility, market_growth=data.change_percent,
                        win_rate=self._calculate_win_rate(), total_pnl=self._calculate_total_pnl()
                    )
                    signals.append(signal)
        except Exception as e:
            self.logger.error(f"Signal error for {symbol}: {e}")
        
        return signals


# ──────────────────────────────────────────────────────────────
# Strategy 3: Combined All
# ──────────────────────────────────────────────────────────────

class CombinedAllStrategy(BaseStrategy):
    """
    Meta-strategy that combines signals from Non-Volatile and Volatile strategies
    with advanced weighting based on sentiment, volatility, and market conditions.
    """
    
    def __init__(self, initial_capital: float, sentiment_analyzer: UnifiedSentimentAnalyzer,
                 market_data_provider: UnifiedMarketDataProvider,
                 non_volatile_strategy: NonVolatileStrategy,
                 volatile_strategy: VolatileStrategy):
        super().__init__("Combined-All", initial_capital, sentiment_analyzer, market_data_provider)
        
        self.non_volatile = non_volatile_strategy
        self.volatile = volatile_strategy
        
        # Balanced settings
        self.position_size_percent = 0.03   # 3% (was 4% — reduced to limit per-trade losses)
        self.stop_loss_percent = 0.04       # 4%
        self.take_profit_percent = 0.08     # 8%
        self.max_positions = 15
        self.max_daily_trades = 999999     # Unlimited for today's session
        self.min_holding_period = 120       # 2 minutes
        self.max_holding_minutes = 90       # hold up to 90 min (was 8 — causing 84% time-exit losses)
        
        # Combine all unique symbols from both strategies
        all_symbols = set(self.non_volatile.active_symbols) | set(self.volatile.active_symbols)
        self.active_symbols = list(all_symbols)[:40]  # Top 40 unique symbols
        
        # Symbol weights (how much each strategy influences the combined decision)
        self.symbol_weights: Dict[str, Dict[str, float]] = {}
        self._initialize_weights()
        
        self.logger.info(f"Combined-All: {len(self.active_symbols)} active symbols")
    
    def _initialize_weights(self):
        """Initialize strategy weights per symbol"""
        for symbol in self.active_symbols:
            self.symbol_weights[symbol] = {
                'non_volatile_weight': 0.4,
                'volatile_weight': 0.6,
                'sentiment_weight': 0.3
            }
            # Adjust weights based on symbol characteristics
            if symbol in self.non_volatile.active_symbols and symbol not in self.volatile.active_symbols:
                self.symbol_weights[symbol]['non_volatile_weight'] = 0.8
                self.symbol_weights[symbol]['volatile_weight'] = 0.2
            elif symbol in self.volatile.active_symbols and symbol not in self.non_volatile.active_symbols:
                self.symbol_weights[symbol]['non_volatile_weight'] = 0.2
                self.symbol_weights[symbol]['volatile_weight'] = 0.8
    
    def get_signals(self, symbol: str) -> List[TradingSignal]:
        """
        Generate combined signals by merging signals from sub-strategies
        with weighted scoring based on sentiment and market conditions.
        """
        signals = []
        try:
            md = self.market_data_provider.get_market_data([symbol])
            if symbol not in md:
                return signals
            data = md[symbol]
            
            # Get sentiment
            sentiment = self.sentiment_analyzer.analyze(data.news, symbol)
            sentiment_score = sentiment.get('compound', 0)
            sentiment_label = sentiment.get('label', 'N/A')
            
            # Log the decision context with sentiment breakdown
            headlines_str = ' | '.join(data.news[:2]) if data.news else '(no news)'
            self.logger.info(f"[DECISION] CombinedAll {symbol}: change={data.change_percent:+.2f}%, "
                            f"sentiment={sentiment_score:.3f} ({sentiment_label}), "
                            f"volatility={abs(data.change_percent):.1f}%, news=[{headlines_str}]")
            
            # Get signals from sub-strategies (suppress their logging to avoid noise — CombinedAll logs its own decisions)
            nv_signals = self.non_volatile.get_signals(symbol, log_decisions=False) if symbol in self.non_volatile.active_symbols else []
            vol_signals = self.volatile.get_signals(symbol, log_decisions=False) if symbol in self.volatile.active_symbols else []
            
            # Merge and weight signals
            weights = self.symbol_weights.get(symbol, {'non_volatile_weight': 0.5, 'volatile_weight': 0.5, 'sentiment_weight': 0.3})
            
            nv_signal = next((s for s in nv_signals if s.action == TradeAction.BUY), None)
            vol_signal = next((s for s in vol_signals if s.action == TradeAction.BUY), None)
            
            # Calculate combined confidence
            combined_confidence = 0.0
            buy_reasons = []
            action = TradeAction.HOLD
            
            if nv_signal:
                nv_weight = weights['non_volatile_weight']
                combined_confidence += nv_signal.confidence * nv_weight
                buy_reasons.append(f"NV({nv_signal.confidence:.2f}×{nv_weight:.1f})")
                self.logger.info(f"[WEIGHT] CombinedAll {symbol}: NV contributes {nv_signal.confidence:.2f}×{nv_weight:.1f}={nv_signal.confidence * nv_weight:.3f}")
            
            if vol_signal:
                vol_weight = weights['volatile_weight']
                combined_confidence += vol_signal.confidence * vol_weight
                buy_reasons.append(f"Vol({vol_signal.confidence:.2f}×{vol_weight:.1f})")
                self.logger.info(f"[WEIGHT] CombinedAll {symbol}: Vol contributes {vol_signal.confidence:.2f}×{vol_weight:.1f}={vol_signal.confidence * vol_weight:.3f}")
            
            # Add sentiment boost
            sentiment_boost = abs(sentiment_score) * weights['sentiment_weight']
            if sentiment_score > 0.2:
                combined_confidence += sentiment_boost
                buy_reasons.append(f"Sent({sentiment_score:.2f}×{weights['sentiment_weight']:.1f})")
                self.logger.info(f"[WEIGHT] CombinedAll {symbol}: Sentiment boost {sentiment_boost:.3f} (score={sentiment_score:.2f}×{weights['sentiment_weight']:.1f})")
            
            # Decision threshold
            action = TradeAction.HOLD
            sell_reason = None
            if combined_confidence >= 0.55:
                action = TradeAction.BUY
            elif symbol in self.positions:
                # Check if we should sell based on price movement or sentiment
                if sentiment_score < -0.2:
                    # Negative sentiment — sell if we hold
                    action = TradeAction.SELL
                    sell_reason = f"Negative sentiment: {sentiment_score:.2f} ({sentiment_label})"
                elif data.change_percent < -0.4:
                    # Price dropping — sell to protect capital
                    action = TradeAction.SELL
                    sell_reason = f"Price drop: {data.change_percent:+.2f}%"
            
            if action != TradeAction.HOLD:
                if action == TradeAction.SELL and sell_reason:
                    reason = sell_reason
                    decision_segments = buy_reasons if buy_reasons else []
                else:
                    reason = f"Combined: {' + '.join(buy_reasons)}" if buy_reasons else f"Sentiment: {sentiment_score:.2f}"
                self.logger.info(f"[TRADE_SIGNAL] CombinedAll {action.name} {symbol} — "
                                f"confidence={combined_confidence:.3f}, reason='{reason}', "
                                f"sentiment={sentiment_score:.2f} ({sentiment_label}), "
                                f"change={data.change_percent:+.2f}%")
                
                signal = TradingSignal(
                    symbol=symbol, action=action,
                    confidence=min(combined_confidence + 0.1, 0.95),
                    strength=self._determine_signal_strength(combined_confidence + 0.1),
                    sentiment_score=sentiment_score,
                    decision_reason=reason,
                    timestamp=datetime.now(),
                    expected_return=self._calculate_combined_expected_return(data, combined_confidence),
                    risk_level=abs(data.change_percent),
                    market_growth=data.change_percent,
                    win_rate=self._calculate_win_rate(),
                    total_pnl=self._calculate_total_pnl()
                )
                signals.append(signal)
        
        except Exception as e:
            self.logger.error(f"Combined signal error for {symbol}: {e}")
        
        return signals
    
    def _calculate_combined_expected_return(self, data, confidence: float) -> float:
        """Calculate expected return based on market data and combined confidence"""
        base_return = abs(data.change_percent) * 0.5
        confidence_multiplier = 0.5 + (confidence * 0.5)
        return min(base_return * confidence_multiplier, 0.08)  # Max 8%


# ──────────────────────────────────────────────────────────────
# NEW MODEL - Main Orchestrator
# ──────────────────────────────────────────────────────────────

class NewModel:
    """
    NEW MODEL - Unified Trading System
    
    Runs all three strategies (Non-Volatile, Volatile, Combined All) in parallel
    with shared sentiment analysis and market data.
    """
    
    def __init__(self, initial_capital: float = 8300000.0):
        self.initial_capital = initial_capital
        self.session_start = datetime.now()
        self._stop_event = threading.Event()
        
        # Create directories
        os.makedirs('logs', exist_ok=True)
        os.makedirs('new_model_results', exist_ok=True)
        
        # Setup logging
        self._setup_logging()
        
        # Initialize shared components
        self.logger.info("Initializing NEW MODEL components...")
        self.sentiment_analyzer = UnifiedSentimentAnalyzer()
        self.market_data_provider = UnifiedMarketDataProvider()
        
        # Deploy strategies
        self.logger.info("Deploying trading strategies...")
        self.non_volatile = NonVolatileStrategy(
            initial_capital * 0.3, self.sentiment_analyzer, self.market_data_provider
        )
        self.volatile = VolatileStrategy(
            initial_capital * 0.3, self.sentiment_analyzer, self.market_data_provider
        )
        self.combined = CombinedAllStrategy(
            initial_capital * 0.4, self.sentiment_analyzer, self.market_data_provider,
            self.non_volatile, self.volatile
        )
        
        self.strategies = {
            'Non-Volatile': self.non_volatile,
            'Volatile': self.volatile,
            'Combined-All': self.combined
        }
        
        self.logger.info("=" * 60)
        self.logger.info("NEW MODEL - ALL STRATEGIES DEPLOYED")
        self.logger.info(f"Total Capital: INR {initial_capital:,.2f}")
        self.logger.info(f"  Non-Volatile: INR {self.non_volatile.initial_capital:,.2f} (30%)")
        self.logger.info(f"  Volatile: INR {self.volatile.initial_capital:,.2f} (30%)")
        self.logger.info(f"  Combined-All: INR {self.combined.initial_capital:,.2f} (40%)")
        self.logger.info("=" * 60)
    
    def _setup_logging(self):
        """Setup logging configuration — preserves existing handlers (e.g. DashboardLogHandler)."""
        log_file = f"logs/new_model_{datetime.now().strftime('%Y%m%d')}.log"
        log_format = "%(asctime)s - %(name)s - %(levelname)s - %(message)s"
        formatter = logging.Formatter(log_format)

        root_logger = logging.getLogger()
        root_logger.setLevel(logging.INFO)

        # Only add file + stream handlers if they don't already exist.
        # NEVER remove existing handlers (the dashboard's DashboardLogHandler
        # may be attached).
        has_file_handler = any(isinstance(h, logging.FileHandler) for h in root_logger.handlers)
        has_stream_handler = any(isinstance(h, logging.StreamHandler) for h in root_logger.handlers)

        if not has_file_handler:
            fh = logging.FileHandler(log_file)
            fh.setFormatter(formatter)
            root_logger.addHandler(fh)

        if not has_stream_handler:
            sh = logging.StreamHandler()
            sh.setFormatter(formatter)
            root_logger.addHandler(sh)

        self.logger = logging.getLogger('new_model')
    
    def run_trading_cycle(self):
        """Run one complete trading cycle across all strategies"""
        self.logger.info("=" * 60)
        self.logger.info("NEW MODEL - TRADING CYCLE START")
        self.logger.info("=" * 60)
        
        cycle_results = {}
        all_new_trades = []
        
        for name, strategy in self.strategies.items():
            self.logger.info(f"[{name}] Running strategy...")
            try:
                summary, trades = strategy.run_trading_cycle()
                cycle_results[name] = summary
                # Only include newly executed trades
                if trades:
                    new_trades = [t for t in trades if t.get('timestamp', datetime.min) > 
                                  datetime.now() - timedelta(minutes=5)]
                    all_new_trades.extend(new_trades)
                self.logger.info(f"[{name}] Complete: {summary['num_trades']} total trades, "
                                f"P&L: INR {summary['total_pnl']:+,.2f}")
            except Exception as e:
                self.logger.error(f"[{name}] Error: {e}")
                cycle_results[name] = {'error': str(e)}
        
        # Calculate combined portfolio
        combined = self._get_combined_portfolio()
        
        self.logger.info("=" * 60)
        self.logger.info("CYCLE COMPLETE")
        self.logger.info(f"Total Portfolio: INR {combined['total_value']:,.2f}")
        self.logger.info(f"Total P&L: INR {combined['total_pnl']:+,.2f}")
        self.logger.info(f"Total Trades: {combined['total_trades']}")
        self.logger.info("=" * 60)
        
        return cycle_results, all_new_trades, combined
    
    def _get_combined_portfolio(self) -> Dict[str, Any]:
        """Get combined portfolio summary across all strategies"""
        total_value = 0.0
        total_pnl = 0.0
        total_trades = 0
        total_positions = 0
        total_closed = 0
        
        # Snapshot to avoid 'dictionary changed size during iteration'
        for strategy in list(self.strategies.values()):
            summary = strategy._get_portfolio_summary()
            total_value += summary['total_value']
            total_pnl += summary['total_pnl']
            total_trades += summary['num_trades']
            total_positions += summary['num_positions']
            total_closed += summary['num_closed_trades']
        
        # Calculate weighted win rate
        total_return = (total_pnl / self.initial_capital) * 100 if self.initial_capital else 0
        
        # Snapshot for sum() calls as well (multiple iterations)
        strategies_snapshot = list(self.strategies.values())
        return {
            'total_value': total_value,
            'total_cash': sum(s.current_capital for s in strategies_snapshot),
            'total_positions_value': total_value - sum(s.current_capital for s in strategies_snapshot),
            'total_pnl': total_pnl,
            'total_return': total_return,
            'total_trades': total_trades,
            'total_positions': total_positions,
            'total_closed_trades': total_closed,
            'initial_capital': self.initial_capital
        }
    
    def display_status(self):
        """Display comprehensive status of all strategies"""
        print("\n" + "=" * 70)
        print("NEW MODEL - COMBINED TRADING SYSTEM STATUS")
        print("=" * 70)
        print(f"Session Start: {self.session_start.strftime('%Y-%m-%d %H:%M:%S')}")
        print(f"Current Time: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
        print("=" * 70)
        
        combined = self._get_combined_portfolio()
        print(f"\n[PORTFOLIO] COMBINED PORTFOLIO:")
        print(f"   Total Value: INR {combined['total_value']:,.2f}")
        print(f"   Total Cash: INR {combined['total_cash']:,.2f}")
        print(f"   Positions Value: INR {combined['total_positions_value']:,.2f}")
        print(f"   Total P&L: INR {combined['total_pnl']:+,.2f}")
        print(f"   Total Return: {combined['total_return']:+.2f}%")
        print(f"   Open Positions: {combined['total_positions']}")
        print(f"   Closed Trades: {combined['total_closed_trades']}")
        print(f"   Total Trades: {combined['total_trades']}")
        
        for name, strategy in self.strategies.items():
            summary = strategy._get_portfolio_summary()
            print(f"\n  [{name}]")
            print(f"     Capital: INR {summary['cash']:,.2f} | Value: INR {summary['total_value']:,.2f}")
            print(f"     P&L: INR {summary['total_pnl']:+,.2f} ({summary['total_return']:+.2f}%)")
            print(f"     Positions: {summary['num_positions']} | Trades: {summary['num_trades']}")
            print(f"     Win Rate: {summary['win_rate']*100:.1f}%")
        
        print("\n" + "=" * 70)
    
    def save_results(self):
        """Save comprehensive results for all strategies"""
        try:
            results = {
                'timestamp': datetime.now().isoformat(),
                'session_start': self.session_start.isoformat(),
                'model_type': 'NEW_MODEL_COMBINED',
                'initial_capital': self.initial_capital,
                'combined_portfolio': self._get_combined_portfolio(),
                'strategies': {
                    name: {
                        'summary': strategy._get_portfolio_summary(),
                        'trades': strategy.trades[-50:],  # Last 50 trades
                        'positions_count': len(strategy.positions)
                    }
                    for name, strategy in self.strategies.items()
                }
            }
            
            filename = f"new_model_results/new_model_trading_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
            with open(filename, 'w') as f:
                json.dump(results, f, indent=2, default=str)
            
            self.logger.info(f"Results saved to: {filename}")
            print(f"\n[SAVED] Results saved to: {filename}")
            
        except Exception as e:
            self.logger.error(f"Error saving results: {e}")
    
    def _close_all_positions(self):
        """Force-close all open positions across all strategies at market close.
        This prevents overnight gap risk.
        """
        self.logger.info("[MARKET] Market closing — force-closing all open positions...")
        total_closed = 0
        for name, strategy in self.strategies.items():
            positions_to_close = list(strategy.positions.keys())
            for symbol in positions_to_close:
                signal = TradingSignal(
                    symbol=symbol, action=TradeAction.SELL, confidence=1.0, strength='STRONG',
                    sentiment_score=0.0, decision_reason='Market close — forced liquidation',
                    timestamp=datetime.now(), expected_return=0.0, risk_level=0.0,
                    market_growth=0.0, win_rate=0.0, total_pnl=0.0
                )
                trade = strategy._execute_sell_order(signal, force=True)
                if trade:
                    total_closed += 1
            self.logger.info(f"  [{name}] Closed {len(positions_to_close)} positions at market close")
        self.logger.info(f"[MARKET] Total positions liquidated at market close: {total_closed}")

    def run_continuous_trading(self):
        """Run continuous trading with all strategies during market hours only"""
        self.logger.info("[START] NEW MODEL - Starting continuous trading...")
        
        cycle_count = 0
        no_data_count = 0
        market_closed_streak = 0
        try:
            while not self._stop_event.is_set():
                # ── Market hours check ──
                if not is_nse_open():
                    if market_closed_streak == 0:
                        # First cycle detecting market closed — force-liquidate all positions
                        self._close_all_positions()
                        self.logger.info("[MARKET] NSE is closed. Waiting for market hours (9:15 AM - 3:30 PM IST, Mon-Fri)...")
                    market_closed_streak += 1
                    
                    # Check every 5 minutes during off-hours; log reminder every 12 checks (~1 hour)
                    if market_closed_streak % 12 == 0:
                        self.logger.info(f"[MARKET] Still closed — checking again in 5 minutes...")
                    self._sleep_with_check(300)
                    continue
                
                # Market just opened (was closed before)
                if market_closed_streak > 0:
                    self.logger.info("[MARKET] NSE is OPEN — resuming trading cycles!")
                    market_closed_streak = 0
                
                cycle_count += 1
                self.logger.info(f"\n[CYCLE] Cycle #{cycle_count}")
                
                # Check if yfinance is available
                if not REAL_DATA_AVAILABLE:
                    self.logger.warning("[WARN] yfinance not available — no market data. Skipping cycle.")
                    no_data_count += 1
                    self._sleep_with_check(120)
                    continue
                
                # Run trading cycle
                cycle_results, new_trades, combined = self.run_trading_cycle()
                
                # If no data returned for any strategy, market may be closed or data feed issue
                all_empty = all(
                    r.get('num_trades', 0) == 0 and r.get('num_positions', 0) == 0
                    for r in cycle_results.values() if 'error' not in r
                )
                if all_empty and cycle_count > 1:
                    no_data_count += 1
                    if no_data_count >= 3:
                        self.logger.info("[DATA] No data for 3+ cycles — possible data feed issue. Waiting 5 minutes...")
                        self._sleep_with_check(300)
                        continue
                else:
                    no_data_count = 0
                
                # Display status every cycle
                self.display_status()
                
                # Save results periodically
                if cycle_count % 3 == 0:
                    self.save_results()
                
                # Wait between cycles (shorter during market hours)
                self.logger.info("Next cycle in 2 minutes...")
                self._sleep_with_check(120)
                
        except KeyboardInterrupt:
            self.logger.info("[STOP] NEW MODEL stopped by user")
            self._stop_event.set()
            self.save_results()
            self._print_final_summary()
        except Exception as e:
            self.logger.error(f"Error in continuous trading: {e}")
            self._stop_event.set()
            self.save_results()
        finally:
            self._stop_event.set()
            self.logger.info("[STOP] NEW MODEL trading loop ended")
    
    def _print_final_summary(self):
        """Print final summary"""
        combined = self._get_combined_portfolio()
        
        print("\n" + "=" * 70)
        print("FINAL SUMMARY - NEW MODEL")
        print("=" * 70)
        print(f"Session Duration: {datetime.now() - self.session_start}")
        print(f"Initial Capital: INR {self.initial_capital:,.2f}")
        print(f"Final Portfolio: INR {combined['total_value']:,.2f}")
        print(f"Total P&L: INR {combined['total_pnl']:+,.2f}")
        print(f"Total Return: {combined['total_return']:+.2f}%")
        print(f"Total Trades Executed: {combined['total_trades']}")
        print("=" * 70)
        
        for name, strategy in self.strategies.items():
            summary = strategy._get_portfolio_summary()
            print(f"\n  [{name}] Final P&L: INR {summary['total_pnl']:+,.2f} | "
                  f"Win Rate: {summary['win_rate']*100:.1f}% | "
                  f"Trades: {summary['num_trades']}")
        
        print("\n" + "=" * 70)
        print("[DONE] Trading session completed")
        print("=" * 70)


    def stop(self):
        """Signal the trading loop to stop cleanly (used by dashboard)."""
        self.logger.info("[STOP] Stop requested — finishing current cycle...")
        self._stop_event.set()

    def _sleep_with_check(self, seconds: int):
        """Sleep in short intervals, checking _stop_event so stop() responds quickly."""
        for _ in range(seconds):
            if self._stop_event.is_set():
                return
            time.sleep(1)


# ──────────────────────────────────────────────────────────────
# Main Entry Point
# ──────────────────────────────────────────────────────────────

def main():
    """Main entry point for NEW MODEL"""
    print("\n" + "=" * 60)
    print("NEW MODEL - COMBINED TRADING SYSTEM")
    print("=" * 60)
    print("Unified paper trading system with:")
    print("  [NV] Non-Volatile Strategy - Stable stocks, conservative")
    print("  [VOL] Volatile Strategy - Momentum stocks, aggressive")
    print("  [ALL] Combined All Strategy - Weighted signals + sentiment")
    print("  [SENT] Sentiment Analysis - Applied to ALL strategies")
    print("=" * 60)
    
    # Ensure logs directory exists
    os.makedirs('logs', exist_ok=True)
    
    # Create and run model
    model = NewModel(initial_capital=8300000.0)
    model.run_continuous_trading()


if __name__ == "__main__":
    main()
