"""Prometheus metrics for reporting-service.

The metric *primitives* (``Counter`` / ``Histogram`` / ``start_http_server``)
and the no-op fallback used when ``prometheus_client`` is absent come from
``trading_commons.metrics`` (the shared shim previously duplicated here). The
named metric instances and the reporting-service-specific ``start_metrics_server``
(default port 9099) are defined locally.
"""

import logging
import os

from trading_commons.metrics import (
    HAS_PROMETHEUS as _PROMETHEUS_AVAILABLE,
    Counter,
    Histogram,
    start_http_server,
)

logger = logging.getLogger(__name__)

_DEFAULT_PORT = 9099

# ---------------------------------------------------------------------------
# Metric definitions
# ---------------------------------------------------------------------------
# Counter / Histogram are the real prometheus_client types when installed, or
# transparent no-op factories from trading_commons.metrics when not — so these
# definitions are safe either way and instrumented code never needs guards.
# ---------------------------------------------------------------------------

ANALYSIS_CYCLES = Counter(
    "reporting_analysis_cycles_total",
    "Analysis runs completed",
)

POSITIONS_ANALYZED = Counter(
    "reporting_positions_analyzed_total",
    "Positions analyzed",
    ["status"],
)

ANALYSIS_DURATION = Histogram(
    "reporting_analysis_duration_seconds",
    "Per-position analysis duration",
)

EXIT_CLASSIFICATIONS = Counter(
    "reporting_exit_classifications_total",
    "Exit type classifications",
    ["exit_type"],
)

RULE_EVALUATIONS = Counter(
    "reporting_rule_evaluations_total",
    "Rule evaluations at entry/exit",
    ["rule_name"],
)

SIGNAL_OUTCOMES_RESOLVED = Counter(
    "reporting_signal_outcomes_resolved_total",
    "Signals correlated with price outcomes",
)

DB_ERRORS = Counter(
    "reporting_db_errors_total",
    "Database operation failures",
)

MARKET_DATA_ERRORS = Counter(
    "reporting_market_data_errors_total",
    "TimescaleDB / market data load failures",
)


def start_metrics_server() -> None:
    """Start Prometheus metrics HTTP server on METRICS_PORT (default 9099)."""
    if not _PROMETHEUS_AVAILABLE:
        logger.warning("prometheus_client not installed — metrics endpoint disabled")
        return
    port = int(os.environ.get("METRICS_PORT", str(_DEFAULT_PORT)))
    start_http_server(port)
    logger.info(f"Metrics server listening on :{port}/metrics")
