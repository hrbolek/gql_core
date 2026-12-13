"""Base of every domain service.

The service layer sits between the GraphQL layer and the loaders. GraphQL
models never touch a loader directly; they call a service, and the service owns
the persistence rules (identifier generation, audit stamps, optimistic locking,
error reporting).

The shape follows ``gql_ug`` so both projects stay recognisable.
"""

from __future__ import annotations

import datetime
import inspect
import traceback
import typing
import uuid

import sqlalchemy
from uoishelpers.dataloaders.IDLoader import IDLoader

T = typing.TypeVar('T', bound=IDLoader)


class ServiceExceptionWithCode(Exception):
    """Service level failure carrying a stable machine readable code."""

    def __init__(self, msg: str, code: typing.Union[str, int] = 'unknown', location: str | None = None):
        super().__init__(msg)
        self.code = code
        self.location = location


class BaseCreateProtocol(typing.Protocol):
    id: uuid.UUID | None
    rbacobject_id: uuid.UUID | None
    createdby_id: uuid.UUID | None


class BaseUpdateProtocol(typing.Protocol):
    id: uuid.UUID
    lastchange: datetime.datetime
    rbacobject_id: uuid.UUID | None
    changedby_id: uuid.UUID | None


class BaseDeleteProtocol(typing.Protocol):
    id: uuid.UUID
    lastchange: datetime.datetime
    rbacobject_id: uuid.UUID | None


async def maybe_await(value):
    if inspect.isawaitable(value):
        return await value
    return value


def filter_kwargs_for_callable(callable_, kwargs: dict):
    target = callable_
    if inspect.isclass(callable_):
        target = callable_.__init__

    signature = inspect.signature(target)
    parameters = signature.parameters
    accepts_kwargs = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in parameters.values())
    if accepts_kwargs:
        return kwargs
    return {key: value for key, value in kwargs.items() if key in parameters}


class BaseService(typing.Generic[T]):
    """CRUD and lookup helpers shared by every domain service."""

    @classmethod
    async def getLoader(cls, ctx) -> T:
        raise NotImplementedError('getLoader method must be implemented by subclass of BaseService')

    @classmethod
    def getUserId(cls, ctx) -> uuid.UUID | None:
        """Acting user id from the service context (``None`` when anonymous)."""
        user = getattr(ctx, 'user', None)
        if user is None:
            return None
        user_id = user.get('id') if isinstance(user, dict) else getattr(user, 'id', None)
        if user_id is None:
            return None
        return uuid.UUID(user_id) if isinstance(user_id, str) else user_id

    @classmethod
    def EnsureId(cls, ctx, entity: BaseCreateProtocol) -> BaseCreateProtocol:
        if entity.id is None:
            entity.id = uuid.uuid4()
        return entity

    @classmethod
    async def Model(cls, ctx, **attributes) -> typing.Any:
        loader = await cls.getLoader(ctx)
        return loader.getModel()(**attributes)

    @classmethod
    async def Create(cls, ctx, entity, extraAttributes=None) -> typing.Any:
        extraAttributes = extraAttributes or {}
        loader = await cls.getLoader(ctx)
        entity_with_id = cls.EnsureId(ctx, entity)
        return await loader.insert(entity=entity_with_id, extraAttributes=extraAttributes)

    @classmethod
    async def ReadById(cls, ctx, id) -> typing.Any:
        loader = await cls.getLoader(ctx)
        return await loader.load(id)

    @classmethod
    async def ResolveReference(cls, ctx, id) -> typing.Any:
        """Load the row a federation reference points at.

        This is the single entry point GraphQL models use to turn an ``id``
        into a database row, so they never reach for a loader themselves.
        Returns ``None`` for a missing id or a missing row.
        """
        if id is None:
            return None
        _id = uuid.UUID(id) if isinstance(id, str) else id
        loader = await cls.getLoader(ctx)
        return await loader.load(_id)

    @classmethod
    async def ReadPage(
        cls,
        ctx,
        skip: int = 0,
        limit: int = 10,
        where: typing.Any = None,
        orderby: str = None,
        desc: bool = None,
        extendedfilter: dict = None,
    ) -> list[typing.Any]:
        loader = await cls.getLoader(ctx)
        return await loader.page(
            skip=skip,
            limit=limit,
            where=where,
            orderby=orderby,
            desc=desc,
            extendedfilter=extendedfilter,
        )

    @classmethod
    async def Update(cls, ctx, entity, extraValues=None) -> typing.Any:
        extraValues = extraValues or {}
        loader = await cls.getLoader(ctx)
        return await loader.update(entity=entity, extraValues=extraValues)

    @classmethod
    async def Delete(cls, ctx, entity) -> typing.Any:
        loader = await cls.getLoader(ctx)
        return await loader.delete(entity.id)

    @classmethod
    async def InsertEntity(cls, ctx, entity) -> typing.Any:
        """Insert an input model, stamping ``createdby_id`` from the context."""
        loader = await cls.getLoader(ctx)
        entity_ = entity
        if hasattr(entity_, 'intoModel'):
            try:
                entity_ = await maybe_await(entity_.intoModel(ctx))
            except NotImplementedError:
                # Input model without ``getLoader``; the loader can map the
                # input model attributes directly.
                entity_ = entity

        user_id = cls.getUserId(ctx)
        if user_id is not None:
            if getattr(entity_, 'rbacobject_id', None) is None and hasattr(entity_, 'rbacobject_id'):
                entity_.rbacobject_id = user_id
            entity_.createdby_id = user_id

        if getattr(entity_, 'id', None) is None:
            entity_.id = uuid.uuid4()

        return await loader.insert(entity_)

    @classmethod
    async def UpdateEntity(cls, ctx, entity) -> typing.Any:
        """Update an entity, stamping ``changedby_id`` from the context."""
        loader = await cls.getLoader(ctx)
        user_id = cls.getUserId(ctx)
        if user_id is not None:
            entity.changedby_id = user_id
        return await loader.update(entity)

    @classmethod
    async def DeleteEntity(cls, ctx, entity) -> typing.Any:
        """Delete an entity after the optimistic ``lastchange`` check."""
        loader = await cls.getLoader(ctx)
        row = await loader.load(entity.id)
        timestamp = getattr(row, 'lastchange', None)
        if timestamp is not None and timestamp != getattr(entity, 'lastchange', None):
            raise ServiceExceptionWithCode(
                'Someone changed entity',
                code='7163dd9c-752c-4d1d-a89e-0bdbc7988a8e',
                location='DeleteEntity',
            )
        await loader.delete(entity.id)
        return None

    @classmethod
    async def ExecuteServiceMethod(cls, coroutine, *, Error, OK=lambda result: result):
        """Run a service coroutine and map the outcome to an error or result object."""
        try:
            result = await coroutine
            if result is None:
                # Loaders signal a failed optimistic-lock check by returning
                # None. Passing that to ``OK`` would fail inside the mapping
                # callback instead of reporting a conflict.
                return await cls.call_callback(
                    Error,
                    msg="entity was not found or was changed by someone else",
                    code="7163dd9c-752c-4d1d-a89e-0bdbc7988a8e",
                )
            return await cls.call_callback(OK, result)

        except sqlalchemy.exc.SQLAlchemyError as e:
            return await cls.call_callback(
                Error,
                msg=f"Database error: {e} code({getattr(e, 'code', 'unknown')})",
                exception=e,
                code=getattr(e, 'code', 'unknown'),
            )

        except ServiceExceptionWithCode as e:
            return await cls.call_callback(
                Error,
                msg=f"Service error: {e} code({e.code})",
                exception=e,
                code=e.code,
            )

        except Exception as e:
            for origin in traceback.extract_tb(e.__traceback__):
                print(f"ERR\t{origin.filename}:{origin.lineno}")
            origin = traceback.extract_tb(e.__traceback__)[-1]
            code = getattr(e, 'code', 'unknown')
            return await cls.call_callback(
                Error,
                msg=f"{origin.filename}:{origin.lineno} => {type(e).__name__}: {e} code({code})",
                exception=e,
                filename=origin.filename,
                lineno=origin.lineno,
                code=code,
            )

    @classmethod
    async def call_callback(cls, callback, *args, **kwargs):
        safe_kwargs = filter_kwargs_for_callable(callback, kwargs)
        result = callback(*args, **safe_kwargs)
        return await maybe_await(result)

    @classmethod
    async def CreateError(
        cls,
        *,
        ErrorClass,
        code,
        location,
        msg,
        _input=None,
        _entity=None,
        exception=None,
        filename=None,
        lineno=None,
        extraParams=None,
    ):
        _entity = await maybe_await(_entity() if callable(_entity) else _entity)
        location_text = location if filename is None or lineno is None else f'{location} (File {filename}, line {lineno})'
        params = {
            'code': code,
            'location': location_text,
            'msg': msg,
            '_input': _input,
            '_entity': _entity,
            **(extraParams or {}),
        }
        safe_params = filter_kwargs_for_callable(ErrorClass, params)
        return ErrorClass(**safe_params)

    @classmethod
    def CreateErrorCallback(cls, *, ErrorClass, **predefinedParams):
        async def result(**args):
            allParams = {**predefinedParams, **args}
            return await cls.CreateError(ErrorClass=ErrorClass, **allParams)

        return result