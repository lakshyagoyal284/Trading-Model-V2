# NEW MODEL — Combined Trading System

A unified **paper trading system** that runs **3 strategies in parallel** — Non-Volatile, Volatile, and Combined All — with shared sentiment analysis and market data feeds.

## Quick Start

```bash
# 1. Install dependencies
pip install yfinance

# 2. Run the system
cd "NEW MODELS ALL"
python NEW_MODEL.py
```

The system will start immediately with an initial capital of **₹83,00,000** (~$1M) and run continuous trading cycles every 2 minutes.

## What It Does

| # | Strategy | Focus | Style | Capital Split |
|---|----------|-------|-------|---------------|
| 1 | **Non-Volatile** | Stable stocks (utilities, FMCG, pharma) | Conservative — buys dips, 2% SL / 4% TP | 30% |
| 2 | **Volatile** | Momentum stocks (IT, banks, energy) | Aggressive — breakout + momentum signals, 5% SL / 12% TP | 30% |
| 3 | **Combined All** | Meta-strategy over all symbols | Weighted signals from both strategies + sentiment boost | 40% |

**Sentiment analysis** is applied to every strategy using `sentiment_analysis_engine` (or a built-in fallback).

## Output

- **Console**: Real-time trade logs (BUY/SELL with P&L) and per-cycle portfolio summaries
- **Logs**: `logs/new_model_YYYYMMDD.log`
- **Results**: `new_model_results/new_model_trading_YYYYMMDD_HHMMSS.json` (saved every 3 cycles)

## Configuration

Key settings in `NEW_MODEL.py` (adjust before running):

| Setting | Default | Location |
|---------|---------|----------|
| Initial capital | ₹83,00,000 | `NewModel(initial_capital=...)` |
| Cycle interval | 120 seconds | `time.sleep(120)` |
| Strategy capital split | 30/30/40 | `NonVolatileStrategy(...)` / `VolatileStrategy(...)` / `CombinedAllStrategy(...)` |
| Watchlist symbols | 25 (NV) + 35 (Vol) | `self.watchlist` in each strategy class |
| Real data | On | `UnifiedMarketDataProvider(use_real_data=True)` |
| Position sizes | 4–5% per trade | `self.position_size_percent` in each strategy |
| Stop loss / take profit | Strategy-specific | Varies per strategy (see source) |

## Data Sources

- **Primary**: Yahoo Finance (`yfinance`) — NSE stocks (`.NS` suffix appended automatically)
- **Fallback**: Synthetic mock data when real data is unavailable (e.g., market closed)

## Architecture

```
NewModel (orchestrator)
├── UnifiedSentimentAnalyzer (shared)
├── UnifiedMarketDataProvider (shared)
├── NonVolatileStrategy    → 25 symbols, conservative
├── VolatileStrategy        → 35 symbols, aggressive
└── CombinedAllStrategy     → 40 symbols, meta-weighted signals
```

Each strategy uses the same sentiment analyzer and market data provider but has its own capital pool, positions, and risk settings.

## Files

| File | Description |
|------|-------------|
| `NEW_MODEL.py` | Main trading system (single file, no other dependencies) |
| `logs/` | Auto-created — daily log files |
| `new_model_results/` | Auto-created — JSON results snapshots |

## Stopping

Press **Ctrl+C** to stop. A final summary is printed and results are saved.
