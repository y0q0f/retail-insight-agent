"""Redis-backed distributed rate limiting, global concurrency semaphore, and session sync."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from hmac import compare_digest
from uuid import uuid4

from pydantic import Field
from redis import Redis
from redis.exceptions import RedisError

from ..delivery.models import DeliveryIssue
from ..query.models import StrictModel
from .models import ChatResponse, HistoryItem

_SLIDING_WINDOW_LUA = """
local key = KEYS[1]
local window_ms = tonumber(ARGV[1])
local limit = tonumber(ARGV[2])
local member = ARGV[3]
local now = redis.call('TIME')
local now_ms = tonumber(now[1]) * 1000 + math.floor(tonumber(now[2]) / 1000)

redis.call('ZREMRANGEBYSCORE', key, '-inf', now_ms - window_ms)
local count = redis.call('ZCARD', key)
if count >= limit then
    local oldest = redis.call('ZRANGE', key, 0, 0, 'WITHSCORES')
    local retry_ms = window_ms
    if oldest[2] ~= nil then
        retry_ms = math.max(1, tonumber(oldest[2]) + window_ms - now_ms)
    end
    return {0, 0, retry_ms}
end

redis.call('ZADD', key, now_ms, member)
redis.call('PEXPIRE', key, window_ms)
return {1, limit - count - 1, 0}
"""

_SEMAPHORE_ACQUIRE_LUA = """
local key = KEYS[1]
local max_slots = tonumber(ARGV[1])
local ttl_ms = tonumber(ARGV[2])
local lease_id = ARGV[3]
local now = redis.call('TIME')
local now_ms = tonumber(now[1]) * 1000 + math.floor(tonumber(now[2]) / 1000)

redis.call('ZREMRANGEBYSCORE', key, '-inf', now_ms)
local active = redis.call('ZCARD', key)
if active >= max_slots then
    return {0, active}
end

redis.call('ZADD', key, now_ms + ttl_ms, lease_id)
redis.call('PEXPIRE', key, ttl_ms + 5000)
return {1, active + 1}
"""

_SEMAPHORE_RELEASE_LUA = """
return redis.call('ZREM', KEYS[1], ARGV[1])
"""

_LOCK_RELEASE_LUA = """
if redis.call('GET', KEYS[1]) == ARGV[1] then
    return redis.call('DEL', KEYS[1])
end
return 0
"""

_SESSION_CREATE_LUA = """
local index_key = KEYS[1]
local session_key = KEYS[2]
local max_sessions = tonumber(ARGV[1])
local ttl_seconds = tonumber(ARGV[2])
local session_id = ARGV[3]
local token = ARGV[4]
local now = redis.call('TIME')
local now_sec = tonumber(now[1])

local expired = redis.call('ZRANGEBYSCORE', index_key, '-inf', now_sec)
if #expired > 0 then
    redis.call('ZREM', index_key, unpack(expired))
end

local active = redis.call('ZCARD', index_key)
if active >= max_sessions then
    return 0
end

redis.call('ZADD', index_key, now_sec + ttl_seconds, session_id)
redis.call('EXPIRE', index_key, ttl_seconds + 60)
redis.call('HSET', session_key, 'token', token, 'title', '', 'updated_at', tostring(now_sec))
redis.call('EXPIRE', session_key, ttl_seconds)
return 1
"""


class RedisSettings(StrictModel):
    """Configuration for Redis distributed rate limiting and concurrency control."""

    url: str = Field(min_length=1, max_length=512)
    namespace: str = Field(default="retailinsight", pattern=r"^[A-Za-z0-9:_-]{1,64}$")
    rate_limit_requests: int = Field(default=30, ge=1, le=100_000)
    rate_limit_window_seconds: int = Field(default=10, ge=1, le=3600)
    global_max_concurrency: int = Field(default=4, ge=1, le=1024)
    semaphore_ttl_seconds: float = Field(default=35.0, gt=0, le=600)
    session_lock_ttl_seconds: float = Field(default=35.0, gt=0, le=600)
    session_ttl_seconds: int = Field(default=3600, ge=1, le=604800)
    max_sessions: int = Field(default=64, ge=1, le=10_000)
    socket_timeout_seconds: float = Field(default=1.0, gt=0, le=10)
    fail_open: bool = False


def redis_settings_from_env() -> RedisSettings | None:
    """Build RedisSettings from environment variables when RETAIL_REDIS_URL is configured."""
    url = os.environ.get("RETAIL_REDIS_URL", "").strip()
    if not url:
        return None
    return RedisSettings(
        url=url,
        namespace=os.environ.get("RETAIL_REDIS_NAMESPACE", "retailinsight"),
        rate_limit_requests=int(os.environ.get("RETAIL_RATE_LIMIT_REQUESTS", "30")),
        rate_limit_window_seconds=int(
            os.environ.get("RETAIL_RATE_LIMIT_WINDOW_SECONDS", "10")
        ),
        global_max_concurrency=int(
            os.environ.get("RETAIL_GLOBAL_MAX_CONCURRENCY", "4")
        ),
        semaphore_ttl_seconds=float(
            os.environ.get("RETAIL_SEMAPHORE_TTL_SECONDS", "35")
        ),
        session_lock_ttl_seconds=float(
            os.environ.get("RETAIL_SESSION_LOCK_TTL_SECONDS", "35")
        ),
        session_ttl_seconds=int(os.environ.get("RETAIL_SESSION_TTL_SECONDS", "3600")),
        max_sessions=int(os.environ.get("RETAIL_MAX_SESSIONS", "64")),
        socket_timeout_seconds=float(
            os.environ.get("RETAIL_REDIS_TIMEOUT_SECONDS", "1.0")
        ),
        fail_open=os.environ.get("RETAIL_REDIS_FAIL_OPEN", "0") == "1",
    )


@dataclass(frozen=True)
class RateLimitDecision:
    """Result of evaluating a sliding-window rate limit check."""

    allowed: bool
    remaining: int
    retry_after_seconds: int


class RedisSemaphore:
    """Global distributed counting semaphore backed by a TTL-bounded Redis ZSET."""

    def __init__(
        self,
        client: Redis,
        key: str,
        max_concurrency: int,
        ttl_seconds: float,
        *,
        fail_open: bool = False,
    ):
        self.client = client
        self.key = key
        self.max_concurrency = max_concurrency
        self.ttl_ms = max(1, int(ttl_seconds * 1000))
        self.fail_open = fail_open
        self._acquire = client.register_script(_SEMAPHORE_ACQUIRE_LUA)
        self._release = client.register_script(_SEMAPHORE_RELEASE_LUA)

    def acquire(self, lease_id: str | None = None) -> str | None:
        """Acquire one global slot immediately; raise DeliveryIssue when full."""
        token = lease_id or uuid4().hex
        try:
            allowed, _ = self._acquire(
                keys=[self.key],
                args=[self.max_concurrency, self.ttl_ms, token],
            )
        except RedisError as error:
            if self.fail_open:
                return None
            raise DeliveryIssue(
                "coordinator_unavailable", "分布式并发协调服务暂不可用，请稍后重试。"
            ) from error
        if not int(allowed):
            raise DeliveryIssue(
                "concurrency_limit",
                "全局并发请求已达上限，请稍后重试。",
                retry_after=1,
            )
        return token

    def release(self, lease_id: str | None) -> None:
        """Release a previously acquired lease if present."""
        if not lease_id:
            return
        try:
            self._release(keys=[self.key], args=[lease_id])
        except RedisError:
            # TTL expiration guarantees eventual slot reclamation even on transient errors.
            return

    def active_count(self) -> int:
        """Return currently active non-expired lease count for diagnostics."""
        now_sec, now_usec = self.client.time()
        now_ms = int(now_sec) * 1000 + int(now_usec) // 1000
        self.client.zremrangebyscore(self.key, "-inf", now_ms)
        return int(self.client.zcard(self.key))


class RedisRateLimiter:
    """Atomic Redis Lua sliding-window rate limiter using Redis server TIME."""

    def __init__(
        self,
        client: Redis,
        prefix: str,
        limit: int,
        window_seconds: int,
        *,
        fail_open: bool = False,
    ):
        self.client = client
        self.prefix = prefix
        self.limit = limit
        self.window_ms = window_seconds * 1000
        self.fail_open = fail_open
        self._check = client.register_script(_SLIDING_WINDOW_LUA)

    def check(self, scope: str = "global") -> RateLimitDecision:
        """Consume one unit in the sliding window or return retry-after metadata."""
        member = uuid4().hex
        try:
            allowed, remaining, retry_ms = self._check(
                keys=[f"{self.prefix}:{scope}"],
                args=[self.window_ms, self.limit, member],
            )
        except RedisError as error:
            if self.fail_open:
                return RateLimitDecision(True, self.limit, 0)
            raise DeliveryIssue(
                "coordinator_unavailable", "分布式限流服务暂不可用，请稍后重试。"
            ) from error
        retry_after = max(1, (int(retry_ms) + 999) // 1000) if not int(allowed) else 0
        return RateLimitDecision(bool(int(allowed)), int(remaining), retry_after)


class RedisCoordinator:
    """Cross-instance coordinator for rate limits, global concurrency, and session state."""

    def __init__(self, settings: RedisSettings, *, client: Redis | None = None):
        self.settings = settings
        self.client = client or Redis.from_url(
            settings.url,
            decode_responses=True,
            socket_timeout=settings.socket_timeout_seconds,
            socket_connect_timeout=settings.socket_timeout_seconds,
        )
        ns = settings.namespace
        self.rate_limiter = RedisRateLimiter(
            self.client,
            f"{ns}:rl",
            settings.rate_limit_requests,
            settings.rate_limit_window_seconds,
            fail_open=settings.fail_open,
        )
        self.semaphore = RedisSemaphore(
            self.client,
            f"{ns}:sem:chat",
            settings.global_max_concurrency,
            settings.semaphore_ttl_seconds,
            fail_open=settings.fail_open,
        )
        self.gate_semaphore = RedisSemaphore(
            self.client,
            f"{ns}:sem:callgate",
            settings.global_max_concurrency,
            settings.semaphore_ttl_seconds,
            fail_open=settings.fail_open,
        )
        self._release_lock = self.client.register_script(_LOCK_RELEASE_LUA)
        self._create_session = self.client.register_script(_SESSION_CREATE_LUA)

    def ping(self) -> bool:
        """Verify Redis connectivity on startup."""
        return bool(self.client.ping())

    def close(self) -> None:
        """Close the underlying Redis connection pool."""
        self.client.close()

    def _index_key(self) -> str:
        return f"{self.settings.namespace}:sessions:index"

    def _session_key(self, session_id: str) -> str:
        return f"{self.settings.namespace}:session:{session_id}"

    def _lock_key(self, session_id: str) -> str:
        return f"{self.settings.namespace}:session_lock:{session_id}"

    def _request_key(self, session_id: str, request_id: str) -> str:
        return f"{self.settings.namespace}:request:{session_id}:{request_id}"

    def _history_key(self, session_id: str) -> str:
        return f"{self.settings.namespace}:history:{session_id}"

    def enforce_rate_limit(self, scope: str = "chat:global") -> RateLimitDecision:
        """Enforce distributed sliding-window rate limiting with fail-fast 429."""
        decision = self.rate_limiter.check(scope)
        if not decision.allowed:
            raise DeliveryIssue(
                "rate_limited",
                "请求过于频繁，已触发分布式限流，请稍后重试。",
                retry_after=decision.retry_after_seconds,
            )
        return decision

    def create_session(self, session_id: str, token: str) -> None:
        """Register a new session globally under max_sessions capacity bounds."""
        try:
            created = self._create_session(
                keys=[self._index_key(), self._session_key(session_id)],
                args=[
                    self.settings.max_sessions,
                    self.settings.session_ttl_seconds,
                    session_id,
                    token,
                ],
            )
        except RedisError as error:
            if self.settings.fail_open:
                return
            raise DeliveryIssue(
                "coordinator_unavailable", "分布式会话服务暂不可用。"
            ) from error
        if not int(created):
            raise DeliveryIssue(
                "session_capacity",
                "服务端会话已满。请在历史会话中删除不用的会话，或等待闲置会话过期。",
            )

    def verify_session(self, session_id: str, token: str) -> str:
        """Validate session existence and token across instances, returning its title."""
        try:
            key = self._session_key(session_id)
            record = self.client.hgetall(key)
            if not record or not compare_digest(
                record.get("token", "").encode(), token.encode()
            ):
                raise DeliveryIssue("session_not_found", "会话不存在或凭证无效。")
            self.client.expire(key, self.settings.session_ttl_seconds)
            now_sec = int(self.client.time()[0])
            self.client.zadd(
                self._index_key(),
                {session_id: now_sec + self.settings.session_ttl_seconds},
            )
            return record.get("title", "")
        except DeliveryIssue:
            raise
        except RedisError as error:
            if self.settings.fail_open:
                return ""
            raise DeliveryIssue(
                "coordinator_unavailable", "分布式会话服务暂不可用。"
            ) from error

    def acquire_session_lock(self, session_id: str, request_id: str) -> None:
        """Acquire cross-instance mutual exclusion for an active session turn."""
        ttl_ms = max(1, int(self.settings.session_lock_ttl_seconds * 1000))
        try:
            acquired = self.client.set(
                self._lock_key(session_id), request_id, nx=True, px=ttl_ms
            )
        except RedisError as error:
            if self.settings.fail_open:
                return
            raise DeliveryIssue(
                "coordinator_unavailable", "分布式会话锁服务暂不可用。"
            ) from error
        if not acquired:
            raise DeliveryIssue("session_busy", "请等待本轮查询完成。")

    def release_session_lock(self, session_id: str, request_id: str) -> None:
        """Release the cross-instance session lock only if still owned by request_id."""
        try:
            self._release_lock(keys=[self._lock_key(session_id)], args=[request_id])
        except RedisError:
            return

    def is_session_busy(self, session_id: str) -> bool:
        """Check whether another instance holds the active lock for session_id."""
        try:
            return bool(self.client.exists(self._lock_key(session_id)))
        except RedisError as error:
            if self.settings.fail_open:
                return False
            raise DeliveryIssue(
                "coordinator_unavailable", "分布式会话锁服务暂不可用。"
            ) from error

    def rename_session(self, session_id: str, title: str) -> None:
        """Update session title in Redis."""
        try:
            self.client.hset(self._session_key(session_id), "title", title)
        except RedisError as error:
            if not self.settings.fail_open:
                raise DeliveryIssue(
                    "coordinator_unavailable", "分布式会话服务暂不可用。"
                ) from error

    def delete_session(self, session_id: str) -> None:
        """Remove distributed session state and history after checking active lock."""
        if self.is_session_busy(session_id):
            raise DeliveryIssue("session_busy", "请等查询完成后再删除此会话。")
        try:
            pipe = self.client.pipeline()
            pipe.delete(self._session_key(session_id), self._history_key(session_id))
            pipe.zrem(self._index_key(), session_id)
            pipe.execute()
        except RedisError as error:
            if not self.settings.fail_open:
                raise DeliveryIssue(
                    "coordinator_unavailable", "分布式会话服务暂不可用。"
                ) from error

    def save_request(self, session_id: str, response: ChatResponse) -> None:
        """Persist request status/progress for cross-instance polling."""
        try:
            self.client.set(
                self._request_key(session_id, response.request_id),
                response.model_dump_json(),
                ex=self.settings.session_ttl_seconds,
            )
        except RedisError:
            return

    def get_request(self, session_id: str, request_id: str) -> ChatResponse | None:
        """Load request state from Redis for cross-instance status checks."""
        try:
            raw = self.client.get(self._request_key(session_id, request_id))
        except RedisError as error:
            if self.settings.fail_open:
                return None
            raise DeliveryIssue(
                "coordinator_unavailable", "分布式会话服务暂不可用。"
            ) from error
        if not raw:
            return None
        return ChatResponse.model_validate_json(raw)

    def save_history(
        self, session_id: str, history: list[HistoryItem], max_turns: int
    ) -> None:
        """Persist bounded turn history in Redis for cross-instance follow-ups."""
        trimmed = history[-max_turns:]
        payload = json.dumps(
            [item.model_dump(mode="json") for item in trimmed], ensure_ascii=False
        )
        try:
            self.client.set(
                self._history_key(session_id),
                payload,
                ex=self.settings.session_ttl_seconds,
            )
        except RedisError:
            return

    def get_history(self, session_id: str) -> list[HistoryItem]:
        """Load session history from Redis if present."""
        try:
            raw = self.client.get(self._history_key(session_id))
        except RedisError as error:
            if self.settings.fail_open:
                return []
            raise DeliveryIssue(
                "coordinator_unavailable", "分布式会话服务暂不可用。"
            ) from error
        if not raw:
            return []
        try:
            return [HistoryItem.model_validate(item) for item in json.loads(raw)]
        except Exception:  # noqa: BLE001 - guard against corrupted payload
            return []
