"""Réservoir de connexions PostgreSQL partagé par les routes.

Avant : chaque accès à la base ouvrait une connexion chiffrée vers Neon puis la refermait
(0,1 à 0,3 s à chaque fois, plusieurs fois par analyse). `connect()` garde la même forme
qu'`asyncpg.connect()` : l'objet renvoyé s'utilise de la même façon et `close()` rend la
connexion au réservoir au lieu de la fermer.

Garde-fous :
- un réservoir par adresse, options et boucle d'événements (une connexion asyncpg ne peut pas
  servir dans une autre boucle) ;
- une connexion inactive depuis 4 min est fermée, avant la mise en veille de Neon (5 min) qui
  coupe les connexions de son côté ; une coupure survenue malgré tout est rattrapée (ci-dessous) ;
- si Neon a coupé une connexion, la requête est relancée une fois sur une connexion neuve, hors
  transaction seulement ;
- `BAOBAB_DB_POOL=0` revient à une connexion par accès, sans redéploiement de code.
"""

from __future__ import annotations

import asyncio
import logging
import os
import threading

import asyncpg

_LOG = logging.getLogger("baobab.db_pool")
_POOLS: dict[tuple, asyncpg.Pool] = {}
_LOOPS: dict[tuple, asyncio.AbstractEventLoop] = {}
_LOCK: dict[int, asyncio.Lock] = {}
MAX_SIZE = 5
IDLE_SECONDS = 240.0  # sous la mise en veille de Neon (5 min sans activité)
_RETRIED = ("execute", "executemany", "fetch", "fetchrow", "fetchval")


def enabled() -> bool:
    return os.getenv("BAOBAB_DB_POOL", "1") != "0"


async def _pool(dsn: str, options: dict) -> asyncpg.Pool:
    loop = asyncio.get_running_loop()
    key = (dsn, tuple(sorted(options.items())), id(loop))
    pool = _POOLS.get(key)
    if pool is not None and not pool._closed:  # noqa: SLF001 - pas d'accesseur public
        return pool
    lock = _LOCK.setdefault(id(loop), asyncio.Lock())
    async with lock:
        pool = _POOLS.get(key)
        if pool is None or pool._closed:  # noqa: SLF001
            _drop_dead_loops()
            pool = await asyncpg.create_pool(
                dsn, min_size=0, max_size=MAX_SIZE, max_inactive_connection_lifetime=IDLE_SECONDS, **options
            )
            _POOLS[key] = pool
            _LOOPS[key] = loop
            # Trace de contrôle : un réservoir créé à chaque requête signalerait une boucle par requête.
            _LOG.info(
                "reservoir cree (%d actif(s)) boucle=%x fil=%s options=%s boucles_vivantes=%d",
                len(_POOLS), id(loop), threading.current_thread().name, sorted(options),
                len({id(lp) for lp in _LOOPS.values() if not lp.is_closed()}),
            )
    return pool


def _drop_dead_loops() -> None:
    """Ferme les réservoirs dont la boucle d'événements est terminée (leurs connexions resteraient
    ouvertes côté Neon sinon). `terminate()` ferme sans attendre, depuis n'importe quelle boucle."""
    for key, loop in list(_LOOPS.items()):
        if loop.is_closed():
            pool = _POOLS.pop(key, None)
            _LOOPS.pop(key, None)
            _LOCK.pop(key[2], None)
            if pool is not None:
                pool.terminate()


def _broken(conn: asyncpg.Connection, exc: BaseException) -> bool:
    return conn.is_closed() or isinstance(
        exc, (asyncpg.ConnectionDoesNotExistError, ConnectionResetError, BrokenPipeError)
    )


class PooledConnection:
    """Connexion empruntée au réservoir : même usage qu'une connexion asyncpg."""

    def __init__(self, pool: asyncpg.Pool, conn: asyncpg.Connection) -> None:
        self._pool = pool
        self._conn = conn
        self._released = False

    def __getattr__(self, name):
        attr = getattr(self._conn, name)
        if name not in _RETRIED:
            return attr

        async def call(*args, **kwargs):
            try:
                return await getattr(self._conn, name)(*args, **kwargs)
            except (asyncpg.PostgresConnectionError, asyncpg.InterfaceError, OSError) as exc:
                if not _broken(self._conn, exc) or self._conn.is_in_transaction():
                    raise
                # Connexion coupée par le serveur : une seule nouvelle tentative, sur une connexion neuve.
                await self._pool.release(self._conn)
                self._conn = await self._pool.acquire()
                return await getattr(self._conn, name)(*args, **kwargs)

        return call

    async def close(self) -> None:
        if not self._released:
            self._released = True
            await self._pool.release(self._conn)

    def is_closed(self) -> bool:
        return self._released or self._conn.is_closed()


async def connect(dsn: str, **options):
    """Comme `asyncpg.connect(dsn, **options)`, mais à partir du réservoir."""
    if not enabled():
        return await asyncpg.connect(dsn, **options)
    pool = await _pool(dsn, options)
    return PooledConnection(pool, await pool.acquire())
