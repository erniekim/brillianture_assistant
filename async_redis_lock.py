import asyncio
import uuid
import redis.asyncio as aioredis

# Redis eval script: release only if it is my lock (prevents releasing another process's lock by mistake)
_RELEASE_SCRIPT = """
if redis.call("get", KEYS[1]) == ARGV[1] then
    return redis.call("del", KEYS[1])
else
    return 0
end
"""


class AsyncRedisLock:
    """
    Redis 기반 분산 락. asyncio 환경(async with)에서 사용.
    - 락을 쥔 프로세스가 죽어도 timeout(TTL) 후 자동 해제됨
    - 여러 컨테이너/프로세스 간에도 동일하게 동작
    """
    def __init__(self, redis_client: aioredis.Redis, name: str, timeout: float = 300, poll_interval: float = 0.1):
        self._redis = redis_client
        self.key = f"llm_lock:{name}"
        self.timeout = timeout          # TTL before auto-release if the holder dies (seconds)
        self.poll_interval = poll_interval
        self._token = None              # token identifying the lock acquired by this instance

    async def __aenter__(self):
        await self.acquire()
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        await self.release()

    async def acquire(self):
        """락을 획득할 때까지 대기 (blocking acquire의 async 버전)"""
        token = str(uuid.uuid4())
        while True:
            ok = await self._redis.set(self.key, token, nx=True, ex=int(self.timeout))
            if ok:
                self._token = token
                return True
            await asyncio.sleep(self.poll_interval)

    async def release(self):
        """내가 획득한 락만 안전하게 해제"""
        if self._token is None:
            return
        try:
            await self._redis.eval(_RELEASE_SCRIPT, 1, self.key, self._token)
        except Exception as e:
            print(f"DEBUG: Redis lock release failed: {e}")
        finally:
            self._token = None

    async def locked(self) -> bool:
        """현재 락이 잠겨있는지 논블로킹으로 확인"""
        try:
            return await self._redis.exists(self.key) == 1
        except Exception as e:
            print(f"DEBUG: Lock check failed: {e}")
            return False