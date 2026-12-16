"""Réservoir de connexions (baobab.db_pool) : réutilisation, connexion coupée, désactivation."""

import asyncio

import asyncpg
import pytest

from baobab import db_pool


class FakeConn:
    def __init__(self, n, broken=False):
        self.n = n
        self.broken = broken
        self.closed = False
        self.in_tx = False

    def is_closed(self):
        return self.closed

    def is_in_transaction(self):
        return self.in_tx

    async def fetchval(self, query):
        if self.broken:
            self.closed = True
            raise asyncpg.ConnectionDoesNotExistError("connexion coupée par le serveur")
        return f"conn{self.n}:{query}"

    def transaction(self):
        return "tx"


class FakePool:
    def __init__(self, broken_first=False):
        self.created = 0
        self.free: list[FakeConn] = []
        self.released: list[int] = []
        self.broken_first = broken_first
        self._closed = False

    async def acquire(self):
        if self.free:
            return self.free.pop()
        self.created += 1
        return FakeConn(self.created, broken=self.broken_first and self.created == 1)

    async def release(self, conn):
        self.released.append(conn.n)
        if not conn.closed:
            self.free.append(conn)


@pytest.fixture
def fake_pools(monkeypatch):
    pools = []

    async def create_pool(dsn, **kwargs):
        pool = FakePool(broken_first=dsn == "coupee")
        pool.kwargs = kwargs
        pools.append(pool)
        return pool

    monkeypatch.setattr(db_pool.asyncpg, "create_pool", create_pool)
    monkeypatch.setattr(db_pool, "_POOLS", {})
    monkeypatch.delenv("BAOBAB_DB_POOL", raising=False)
    return pools


def test_connection_is_reused_after_close(fake_pools):
    async def run():
        a = await db_pool.connect("db", statement_cache_size=0)
        assert await a.fetchval("1") == "conn1:1"
        await a.close()
        await a.close()  # deux close() ne rendent la connexion qu'une fois
        b = await db_pool.connect("db", statement_cache_size=0)
        assert await b.fetchval("2") == "conn1:2"
        await b.close()

    asyncio.run(run())
    pool = fake_pools[0]
    assert len(fake_pools) == 1 and pool.created == 1 and pool.released == [1, 1]
    assert pool.kwargs["statement_cache_size"] == 0 and pool.kwargs["max_inactive_connection_lifetime"] == 240.0


def test_options_get_separate_pools(fake_pools):
    async def run():
        a = await db_pool.connect("db", statement_cache_size=0)
        b = await db_pool.connect("db")
        await a.close()
        await b.close()

    asyncio.run(run())
    assert len(fake_pools) == 2


def test_broken_connection_is_retried_once_on_a_fresh_one(fake_pools):
    async def run():
        conn = await db_pool.connect("coupee")
        value = await conn.fetchval("SELECT 1")
        await conn.close()
        return value

    assert asyncio.run(run()) == "conn2:SELECT 1"


def test_no_retry_inside_a_transaction(fake_pools):
    async def run():
        conn = await db_pool.connect("coupee")
        conn._conn.in_tx = True
        with pytest.raises(asyncpg.ConnectionDoesNotExistError):
            await conn.fetchval("UPDATE")
        await conn.close()

    asyncio.run(run())


def test_other_attributes_are_delegated(fake_pools):
    async def run():
        conn = await db_pool.connect("db")
        assert conn.transaction() == "tx"
        await conn.close()
        assert conn.is_closed()

    asyncio.run(run())


def test_pool_can_be_disabled(fake_pools, monkeypatch):
    calls = []

    async def direct(dsn, **kwargs):
        calls.append((dsn, kwargs))
        return "connexion directe"

    monkeypatch.setenv("BAOBAB_DB_POOL", "0")
    monkeypatch.setattr(db_pool.asyncpg, "connect", direct)
    assert asyncio.run(db_pool.connect("db", statement_cache_size=0)) == "connexion directe"
    assert calls == [("db", {"statement_cache_size": 0})] and fake_pools == []


def test_pools_of_finished_event_loops_are_terminated(fake_pools, monkeypatch):
    monkeypatch.setattr(db_pool, "_LOOPS", {})
    terminated = []
    FakePool.terminate = lambda self: terminated.append(self)

    async def run():
        conn = await db_pool.connect("db")
        await conn.close()

    asyncio.run(run())  # première boucle, terminée ensuite
    asyncio.run(run())  # seconde boucle : le réservoir de la première est fermé
    assert len(fake_pools) == 2 and terminated == [fake_pools[0]] and len(db_pool._POOLS) == 1
