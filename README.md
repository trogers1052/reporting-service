# reporting-service

Post-trade analysis and learning engine for an AI-assisted swing-trading
platform. The reporting service closes the feedback loop: after positions are
closed it classifies **how** each trade was exited, scores **rule compliance**,
correlates entry **signals to outcomes**, and tracks what would have happened to
the signals that were *not* traded.

It runs as a **daemon** (analyzing roughly every 5 minutes) and can also be
driven on demand from the CLI to generate reports or print statistics. It is the
platform's "LEARN AND ADAPT" layer — turning the trade journal into evidence
about which setups actually make money.

## Role / Architecture

The service reads closed positions from the trading-journal database, enriches
them with historical indicators from TimescaleDB, evaluates them against the
decision-engine's rules, writes analysis results back to the journal, and
publishes Prometheus metrics. It also reconciles untraded signals against
subsequent price action via stock-service.

```
trading-journal (Postgres) ──► TradeAnalyzer ──► writes analysis cols back to journal
                                   │
TimescaleDB (market_data)  ──────►┤   (indicators at entry/exit, price action)
                                   │
Redis  trading:rules:*     ──────►┤   (decision-engine rules / exit strategy)
                                   │
stock-service REST API     ◄─────►┤   (signal feedback in; resolved outcomes out)
                                   │
                                   └──► reports/ (JSON / Markdown) + Prometheus metrics
```

| Direction | System | Purpose |
|-----------|--------|---------|
| In  | trading-journal Postgres | Closed positions and trades to analyze |
| In  | TimescaleDB (`market_data`) | Historical indicators + price action |
| In  | Redis keys `trading:rules:*` | Decision-engine rules / exit strategy (with YAML fallback) |
| In/Out | stock-service REST API | Reads signal feedback; PUTs resolved signal outcomes |
| Out | trading-journal Postgres | Analysis columns (exit type, compliance, signal match) |
| Out | `reports/` directory | Deviation and signal-outcome reports (JSON/Markdown) |
| Out | Prometheus `/metrics` | Cycle, position, and outcome counters |

### What it analyzes

- **Exit classification** (`ExitClassifier`) — labels each close as
  `profit_target`, `stop_loss`, `trailing_stop`, `time_based`, `manual`, or
  `unknown`, using configurable thresholds and the live exit strategy from rules.
- **Rule compliance / deviation** (`DeviationAnalyzer`, `RuleEvaluator`) —
  replays decision-engine rules against the indicator values that existed at
  entry/exit, computes a compliance score, and flags where the trade deviated
  from what the rules recommended. When the decision-engine package is
  importable it uses the real rules; otherwise it falls back to a built-in
  evaluator.
- **Signal-to-outcome analysis** (`SignalOutcomeAnalyzer`) — buckets trades by
  signal type, rule, confidence band, and market condition to answer "which
  signals actually make money?"
- **Untraded-signal tracking** (`SignalPriceTracker`) — for signals that were
  never traded, checks subsequent TimescaleDB price action to classify them as
  `TARGET_1_HIT`, `TARGET_2_HIT`, `STOPPED_OUT`, or `EXPIRED`, and PUTs the
  result back to stock-service.

## Features

- **Daemon mode** that analyzes new closed positions on a fixed interval
  (default 300s) with graceful SIGTERM/SIGINT shutdown and DB auto-reconnect.
- **On-demand CLI**: `analyze`, `report`, `signal-report`, `stats`, and
  `track-outcomes` subcommands.
- **Report generation** in JSON and Markdown.
- **Prometheus metrics** server (`reporting_analysis_cycles_total`,
  `reporting_positions_analyzed_total`, analysis duration histogram, etc.),
  no-op if `prometheus_client` is missing.
- **HTTP health endpoint** (`/health`) for Docker healthchecks.
- **Graceful degradation**: continues with reduced functionality when
  TimescaleDB, Redis, the decision-engine package, or the risk-engine package
  are unavailable.
- **stock-service-backed feedback** (replaces the older Redis-based reader).

## Configuration

Configuration is loaded by `reporting_service.config.load_settings()` using
**pydantic-settings**. Precedence is **environment variables > YAML file >
code defaults** — env vars always win because settings are (re)instantiated with
the environment after YAML values are applied. YAML is searched at
`config/reporting_config.yaml` then `/etc/reporting-service/config.yaml` unless
an explicit `--config` path is given.

Environment variables use the `REPORTING_` prefix; nested config uses a `__`
delimiter (e.g. `REPORTING_DATABASE__JOURNAL_HOST`,
`REPORTING_ANALYSIS__PROFIT_TARGET_THRESHOLD`).

| Variable | Default | Description |
|----------|---------|-------------|
| `REPORTING_DATABASE__JOURNAL_HOST` | `localhost` | Trading-journal Postgres host |
| `REPORTING_DATABASE__JOURNAL_PORT` | `5432` | Journal Postgres port |
| `REPORTING_DATABASE__JOURNAL_DB` | `trading_journal` | Journal database name |
| `REPORTING_DATABASE__JOURNAL_USER` | `postgres` | Journal user — **placeholder** |
| `REPORTING_DATABASE__JOURNAL_PASSWORD` | _(empty)_ | Journal password — **placeholder, set in env** |
| `REPORTING_DATABASE__TIMESCALE_HOST` | `localhost` | TimescaleDB host |
| `REPORTING_DATABASE__TIMESCALE_PORT` | `5432` | TimescaleDB port |
| `REPORTING_DATABASE__TIMESCALE_DB` | `market_data` | TimescaleDB database |
| `REPORTING_DATABASE__TIMESCALE_USER` | `postgres` | TimescaleDB user — **placeholder** |
| `REPORTING_DATABASE__TIMESCALE_PASSWORD` | _(empty)_ | TimescaleDB password — **placeholder, set in env** |
| `REPORTING_REDIS_HOST` | `localhost` | Redis host (rules cache) |
| `REPORTING_REDIS_PORT` | `6379` | Redis port |
| `REPORTING_REDIS_DB` | `1` | Redis database number |
| `REPORTING_REDIS_PASSWORD` | _(empty)_ | Redis password — **placeholder, set in env** |
| `REPORTING_USE_REDIS_RULES` | `true` | Use Redis rules cache (else YAML fallback) |
| `DECISION_ENGINE_CONFIG_PATH` | `/app/config/rules.yaml` | Rules YAML fallback path |
| `RISK_ENGINE_CONFIG_PATH` | `/app/config/risk_config.yaml` | Risk config path |
| `REPORTING_STOCK_SERVICE_URL` | `http://stock-service:8081` | stock-service base URL |
| `REPORTING_REPORT_OUTPUT_DIR` | `./reports` | Report output directory |
| `REPORTING_DAEMON_INTERVAL` | `300` | Seconds between daemon analysis runs |
| `REPORTING_LOG_LEVEL` | `INFO` | Log level |
| `METRICS_PORT` | `9099` | Prometheus metrics port |
| `HEALTH_PORT` | `8080` | Health endpoint port |

Analysis thresholds (under the `analysis` group / `REPORTING_ANALYSIS__*`):
`profit_target_threshold=0.05`, `stop_loss_threshold=-0.03`,
`position_size_tolerance=0.20`, `indicator_lookback_minutes=60`,
`min_signal_confidence=0.50`.

## Running

Install and run via the console script (`reporting-service = reporting_service.runner:main`)
or `python -m reporting_service.runner`:

```bash
pip install -e ".[dev]"     # or: pip install -r requirements.txt

# One-shot analysis of newly-closed positions
python -m reporting_service.runner analyze

# Continuous daemon (default: every 300s)
python -m reporting_service.runner analyze --daemon

# Generate reports
python -m reporting_service.runner report --format markdown --since-days 30
python -m reporting_service.runner signal-report --format json

# Stats / untraded-signal reconciliation
python -m reporting_service.runner stats
python -m reporting_service.runner track-outcomes
```

### Docker

The image runs the daemon by default and exposes a healthcheck:

```bash
docker build -t reporting-service .
docker run --rm \
  -e REPORTING_DATABASE__JOURNAL_HOST=... \
  -e REPORTING_DATABASE__JOURNAL_PASSWORD=... \
  reporting-service
# default CMD: python -m reporting_service.runner analyze --daemon
```

Published images: `ghcr.io/trogers1052/reporting-service:latest` (multi-arch
`linux/amd64,linux/arm64`).

## Testing

```bash
pip install -e ".[dev]"     # or: pip install -r requirements.txt && pip install pytest pytest-cov
pytest tests/ -v --tb=short
```

The suite (~250 tests) covers the analyzers, exit classifier, deviation and
rule evaluators, signal-outcome analysis, the signal price tracker, models, and
report generation.

## Project layout

```
reporting_service/
├── runner.py              # CLI + daemon entry point (ReportingRunner, main)
├── analyzer.py            # TradeAnalyzer — orchestrates analysis + journal writes
├── config.py              # ReportingSettings (pydantic-settings) + YAML/env loading
├── metrics.py             # Prometheus metrics + metrics server
├── analysis/
│   ├── exit_classifier.py        # classify how a position was exited
│   ├── deviation_analyzer.py     # rule compliance / deviation
│   ├── rule_evaluator.py         # replay decision-engine rules on history
│   ├── signal_outcome_analyzer.py# signal/rule/confidence -> outcome correlation
│   └── signal_price_tracker.py   # untraded-signal outcome reconciliation
├── data/
│   ├── journal_repository.py     # trading-journal Postgres repo
│   ├── market_data.py            # TimescaleDB indicator/price loader
│   ├── rules_client.py           # Redis rules cache reader
│   └── stock_service_client.py   # stock-service REST feedback client
├── models/
│   ├── analysis.py        # ExitType, ComplianceLevel, TradeAnalysis, DeviationReport
│   ├── position.py        # Position, Trade, JournalEntry
│   └── signal_analysis.py # SignalOutcomeReport + per-bucket metrics
└── reports/
    └── generator.py       # JSON / Markdown report formatting
config/reporting_config.yaml  # default YAML config
tests/                        # pytest suite
Dockerfile                    # daemon image + healthcheck
pyproject.toml                # packaging, deps, console script, tooling
```

---

## Built with Claude Code

A large portion of this project — implementation, tests, and documentation — was written in pair-programming sessions with [Claude Code](https://claude.com/claude-code), Anthropic's agentic command-line tool.
