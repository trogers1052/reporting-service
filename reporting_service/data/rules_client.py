"""
Rules client for reading rules from Redis cache.

Reads rules published by decision-engine for trade analysis.

The Redis connection lifecycle (client creation, socket timeouts, ping,
reconnect, close) is provided by :class:`trading_commons.redisx.RedisBase`.
Per-method error handling is unchanged: a transient failure is caught and the
method returns its cached value / default rather than retrying, preserving the
original (retry-free) semantics.
"""

import json
import logging
from datetime import datetime
from typing import Dict, List, Optional

import redis
from trading_commons.redisx import RedisBase

from ..config import ReportingSettings

logger = logging.getLogger(__name__)

# Redis keys (must match decision-engine's rules_cache.py)
RULES_CONFIG_KEY = "trading:rules:config"
RULES_UPDATED_KEY = "trading:rules:updated_at"
SYMBOL_RULES_PREFIX = "trading:rules:symbol:"
EXIT_STRATEGY_KEY = "trading:rules:exit_strategy"


class RulesClient(RedisBase):
    """
    Client for reading rules from Redis cache.

    Used by reporting-service to get rules configuration for
    trade compliance analysis.
    """

    def __init__(self, settings: ReportingSettings):
        super().__init__(
            host=settings.redis_host,
            port=settings.redis_port,
            db=settings.redis_db,
            password=settings.redis_password if settings.redis_password else None,
            socket_connect_timeout=5,
            socket_timeout=10,
            # v0.1.0 RedisBase hardcoded retry_on_timeout=True; v0.2.0 defaults
            # it to False, so set it explicitly to keep behavior identical.
            retry_on_timeout=True,
            # No reconnect loop: methods catch RedisError and return the cached
            # value / default. _with_retry is never used here.
            max_retries=0,
        )
        self.settings = settings
        self._config_cache: Optional[Dict] = None
        self._cache_time: Optional[datetime] = None
        self._cache_ttl_seconds = 60  # Refresh from Redis every 60 seconds

    @property
    def _redis(self) -> Optional[redis.Redis]:
        """The live Redis client, or ``None`` when not connected.

        Kept as the historical attribute name used throughout this module.
        """
        return self._client

    @_redis.setter
    def _redis(self, value: Optional[redis.Redis]) -> None:
        self._client = value

    def connect(self) -> bool:
        """Connect to Redis."""
        ok = super().connect()
        if ok:
            logger.info(
                f"Rules client connected to Redis at "
                f"{self.host}:{self.port}"
            )
        else:
            logger.error("Failed to connect to Redis for rules")
        return ok

    def get_config(self, force_refresh: bool = False) -> Optional[Dict]:
        """
        Get the full rules configuration.

        Args:
            force_refresh: Force reload from Redis

        Returns:
            Full rules config dict or None
        """
        if not self._redis:
            return self._config_cache

        # Check cache
        now = datetime.utcnow()
        if (
            not force_refresh
            and self._config_cache
            and self._cache_time
            and (now - self._cache_time).total_seconds() < self._cache_ttl_seconds
        ):
            return self._config_cache

        try:
            data = self._redis.get(RULES_CONFIG_KEY)
            if data:
                self._config_cache = json.loads(data)
                self._cache_time = now
                return self._config_cache
        except (redis.RedisError, json.JSONDecodeError) as e:
            logger.error(f"Error loading rules config: {e}")

        return self._config_cache

    def get_exit_strategy(self, symbol: str) -> Dict[str, float]:
        """
        Get exit strategy for a symbol.

        Args:
            symbol: Stock symbol

        Returns:
            Dict with profit_target and stop_loss percentages
        """
        default = {"profit_target": 0.07, "stop_loss": 0.05}

        if not self._redis:
            logger.debug("Redis not connected, using default exit strategy")
            return default

        try:
            # Check symbol-specific first
            symbol_data = self._redis.get(f"{SYMBOL_RULES_PREFIX}{symbol}")
            if symbol_data:
                override = json.loads(symbol_data)
                if "exit_strategy" in override:
                    logger.debug(
                        f"Using symbol-specific exit strategy for {symbol}"
                    )
                    return override["exit_strategy"]

            # Fall back to default
            default_data = self._redis.get(EXIT_STRATEGY_KEY)
            if default_data:
                return json.loads(default_data)

        except (redis.RedisError, json.JSONDecodeError) as e:
            logger.error(f"Error getting exit strategy: {e}")

        return default

    def get_stop_loss_pct(self, symbol: str) -> float:
        """Get stop loss percentage for a symbol."""
        exit_strategy = self.get_exit_strategy(symbol)
        return exit_strategy.get("stop_loss", 0.05)

    def get_profit_target_pct(self, symbol: str) -> float:
        """Get profit target percentage for a symbol."""
        exit_strategy = self.get_exit_strategy(symbol)
        return exit_strategy.get("profit_target", 0.07)

    def get_enabled_rules(self) -> List[str]:
        """Get list of enabled rule names."""
        config = self.get_config()
        if not config:
            return []

        rules = config.get("rules", {})
        return [
            name for name, settings in rules.items()
            if settings.get("enabled", False)
        ]

    def get_rule_settings(self, rule_name: str) -> Optional[Dict]:
        """Get settings for a specific rule."""
        config = self.get_config()
        if not config:
            return None

        return config.get("rules", {}).get(rule_name)

    def get_symbol_config(self, symbol: str) -> Optional[Dict]:
        """
        Get symbol-specific configuration.

        Args:
            symbol: Stock symbol

        Returns:
            Symbol config or None
        """
        if not self._redis:
            return None

        try:
            data = self._redis.get(f"{SYMBOL_RULES_PREFIX}{symbol}")
            if data:
                return json.loads(data)
        except (redis.RedisError, json.JSONDecodeError) as e:
            logger.error(f"Error getting symbol config: {e}")

        return None

    def get_last_updated(self) -> Optional[datetime]:
        """Get when rules were last updated."""
        if not self._redis:
            return None

        try:
            data = self._redis.get(RULES_UPDATED_KEY)
            if data:
                return datetime.fromisoformat(data)
        except (redis.RedisError, ValueError):
            pass

        return None
