from __future__ import annotations

import contextlib
import dataclasses
import typing

from sqlalchemy.ext.asyncio import AsyncSession

from src.DBDefinitions import ComposeConnectionString, startEngine


@dataclasses.dataclass(frozen=True)
class DatabaseSettings:
    connection_string: str | None = None
    make_drop: bool = False
    make_up: bool = True
    seed_data: bool = True
    #: Refuse to start when the materialized paths disagree with ``parent_id``.
    #: A pilot deployment must not serve authorization decisions derived from a
    #: broken topology, so this is on by default.
    check_paths: bool = True


class TopologyError(RuntimeError):
    """The item tree is inconsistent, so the service refuses to start."""

    def __init__(self, problems: list[dict]):
        self.problems = problems
        preview = ", ".join(str(problem["item_id"]) for problem in problems[:5])
        super().__init__(
            f"{len(problems)} item(s) have an inconsistent materialized path: {preview}"
            + (" ..." if len(problems) > 5 else "")
        )


class DatabaseRuntime:
    """Process-wide database runtime.

    The runtime owns the SQLAlchemy async session maker created during
    application startup. Individual GraphQL requests still get their own
    AsyncSession and LoaderMap; only the engine/session-maker is singleton-like.
    """

    _instance: typing.ClassVar[DatabaseRuntime | None] = None

    def __new__(cls) -> DatabaseRuntime:
        if cls._instance is None:
            cls._instance = super().__new__(cls)
            cls._instance._session_maker = None
            cls._instance._settings = None
        return cls._instance

    @property
    def is_started(self) -> bool:
        return self._session_maker is not None

    @property
    def session_maker(self):
        if self._session_maker is None:
            raise RuntimeError('DatabaseRuntime is not started. Call await DatabaseRuntime().start() first.')
        return self._session_maker

    async def start(self, settings: DatabaseSettings | None = None):
        if self._session_maker is not None:
            return self._session_maker

        settings = settings or DatabaseSettings()
        connection_string = settings.connection_string or ComposeConnectionString()
        session_maker = await startEngine(
            connection_string,
            makeDrop=settings.make_drop,
            makeUp=settings.make_up,
        )
        if session_maker is None:
            raise RuntimeError('Unable to create async session maker')

        self._session_maker = session_maker
        self._settings = settings

        try:
            if settings.seed_data:
                from src.DBDefinitions.seed import init_database_data
                await init_database_data(session_maker)

            if settings.check_paths:
                await self._verify_topology()
        except BaseException:
            # A refused start must not leave a half-started runtime behind: the
            # engine would stay open and the next start() would return it as if
            # the service were healthy.
            await self.stop()
            raise

        return self._session_maker

    async def _verify_topology(self) -> None:
        """Refuse to serve when the item tree is inconsistent.

        ``path`` is derived from ``parent_id`` and the authorization queries
        read it. A stale path would make the forward and reverse lookups
        disagree, so a pilot deployment checks the topology once at startup and
        stops instead of answering from damaged data.
        """
        from src.Dataloaders import LoaderMap
        from src.ServiceDefinitions import ServiceContext
        from src.ServiceDefinitions.Domain_Core.ItemService import ItemService

        async with self.session() as session:
            ctx = ServiceContext(loaders=LoaderMap(session), session=session)
            problems = await ItemService.CheckPaths(ctx)

        if problems:
            raise TopologyError(problems)

    @contextlib.asynccontextmanager
    async def session(self) -> typing.AsyncIterator[AsyncSession]:
        maker = self.session_maker
        session: AsyncSession = maker()
        try:
            yield session
        finally:
            await session.close()
            remove = getattr(maker, 'remove', None)
            if remove is not None:
                result = remove()
                if hasattr(result, '__await__'):
                    await result

    async def stop(self) -> None:
        maker = self._session_maker
        if maker is not None:
            remove = getattr(maker, 'remove', None)
            if remove is not None:
                result = remove()
                if hasattr(result, '__await__'):
                    await result
        self._session_maker = None
        self._settings = None


Database = DatabaseRuntime
