import datetime
import uuid

import pytest
from sqlalchemy import select
from sqlalchemy.orm import configure_mappers, selectinload

from src.DBDefinitions import (
    BaseDBModel,
    ForeignBaseDBModel,
    GroupModel,
    ItemModel,
    ItemTypeModel,
    LinkModel,
    OperationModel,
    RoleModel,
    RoleTypeModel,
    RoleTypeOperationModel,
    UserModel,
)


def test_core_tables_are_registered():
    assert sorted(BaseDBModel.metadata.tables) == [
        "item_types",
        "items",
        "links",
        "operations",
        "role_type_operations",
        "role_types",
        "roles",
    ]


def test_foreign_tables_have_their_own_metadata():
    """The user domain is a separate subgraph with its own database."""
    assert sorted(ForeignBaseDBModel.metadata.tables) == [
        "groups",
        "users",
    ]
    assert set(BaseDBModel.metadata.tables).isdisjoint(ForeignBaseDBModel.metadata.tables)


def test_mappers_configure_without_errors():
    configure_mappers()


def test_audit_columns_have_no_local_foreign_key():
    """Users live in another federation container, so no FK may be emitted."""
    for column_name in ("createdby_id", "changedby_id", "rbacobject_id"):
        column = ItemModel.__table__.c[column_name]
        assert column.foreign_keys == set()


def test_item_has_no_domain_attributes():
    """ItemModel carries only the core columns, names live on the type."""
    assert set(ItemModel.__table__.c.keys()) == {
        "id",
        "created",
        "lastchange",
        "createdby_id",
        "changedby_id",
        "rbacobject_id",
        "path",
        "parent_id",
        "type_id",
    }


def test_item_type_tree_is_self_referential():
    parent = ItemTypeModel(name="group")
    child = ItemTypeModel(name="faculty", parent_id=parent.id)
    setattr(child, "parent", parent)

    assert child.parent is parent
    assert child in parent.children


def test_item_type_is_an_item():
    """A type is a joined-table subclass of an item, so it inherits roles."""
    item_type = ItemTypeModel(name="group")

    assert isinstance(item_type, ItemModel)
    assert hasattr(item_type, "roles")
    assert hasattr(item_type, "parent")
    assert hasattr(item_type, "children")


def test_user_and_group_are_foreign_entities():
    """User and Group live in another subgraph, so they are not items."""
    user = UserModel(email="a@b.c")
    group = GroupModel(email="g@b.c")

    assert not isinstance(user, ItemModel)
    assert not isinstance(group, ItemModel)
    assert not hasattr(user, "roles")
    assert not hasattr(group, "roles")


def test_user_and_group_add_only_their_own_columns():
    user_columns = set(UserModel.__table__.c.keys())
    group_columns = set(GroupModel.__table__.c.keys())

    assert user_columns == {
        "id", "created", "lastchange",
        "createdby_id", "changedby_id", "rbacobject_id",
        "email", "givenname", "surname",
    }
    assert group_columns == {
        "id", "created", "lastchange",
        "createdby_id", "changedby_id", "rbacobject_id",
        "email", "abbreviation",
    }


def test_foreign_models_have_no_foreign_key_to_items():
    """The row lives in another database, only the identifier is shared."""
    for model in (UserModel, GroupModel):
        assert model.__table__.c.id.foreign_keys == set()


@pytest.mark.asyncio
async def test_item_type_and_item_roundtrip(session):
    item_type = ItemTypeModel(name="group")
    item = ItemModel(type_id=item_type.id)
    setattr(item, "type", item_type)

    session.add(item)
    await session.commit()

    loaded = await session.get(ItemModel, item.id)
    assert loaded.type.name == "group"


@pytest.mark.asyncio
async def test_link_connects_two_items(session):
    item_type = ItemTypeModel(name="group")
    container = ItemModel(type_id=item_type.id)
    content = ItemModel(type_id=item_type.id)
    session.add_all([container, content])
    await session.commit()

    link = LinkModel(item_id=content.id, container_id=container.id)
    session.add(link)
    await session.commit()

    loaded = await session.get(LinkModel, link.id)
    assert loaded.item.id == content.id
    assert loaded.container.id == container.id


@pytest.mark.asyncio
async def test_role_connects_item_subject_and_roletype(session):
    item_type = ItemTypeModel(name="group")
    item = ItemModel(type_id=item_type.id)
    subject = ItemModel(type_id=item_type.id)
    role_type = RoleTypeModel(name="teacher")
    session.add_all([item, subject, role_type])
    await session.commit()

    role = RoleModel(item_id=item.id, subject_id=subject.id, roletype_id=role_type.id)
    session.add(role)
    await session.commit()

    loaded = await session.get(RoleModel, role.id)
    assert loaded.item.id == item.id
    assert loaded.subject.id == subject.id
    assert loaded.roletype.name == "teacher"


@pytest.mark.asyncio
async def test_role_type_operation_assignment(session):
    role_type = RoleTypeModel(name="teacher")
    operation = OperationModel(name="User.Read")
    session.add_all([role_type, operation])
    await session.commit()

    session.add(
        RoleTypeOperationModel(role_type_id=role_type.id, operation_name=operation.name)
    )
    await session.commit()

    role_type_id = role_type.id
    session.expire_all()

    statement = (
        select(RoleTypeModel)
        .where(RoleTypeModel.id == role_type_id)
        .options(selectinload(RoleTypeModel.operations))
    )
    loaded = await session.scalar(statement)
    assert [operation.name for operation in loaded.operations] == ["User.Read"]


@pytest.mark.asyncio
async def test_valid_property_matches_sql_expression(session):
    now = datetime.datetime.now()
    cases = [
        (None, None, True),
        (now - datetime.timedelta(days=1), None, True),
        (None, now + datetime.timedelta(days=1), True),
        (now - datetime.timedelta(days=1), now + datetime.timedelta(days=1), True),
        (now + datetime.timedelta(days=1), None, False),
        (None, now - datetime.timedelta(days=1), False),
    ]

    for startdate, enddate, expected in cases:
        link = LinkModel(startdate=startdate, enddate=enddate)
        session.add(link)
        await session.commit()

        sql_value = await session.scalar(
            select(LinkModel.valid).where(LinkModel.id == link.id)
        )
        assert link.valid is expected
        assert bool(sql_value) is expected


@pytest.mark.asyncio
async def test_loader_map_serves_core_and_ug_models(session):
    from src.Dataloaders import LoaderMap

    item_type = ItemTypeModel(name="group")
    user = UserModel(email="a@b.c")
    session.add_all([item_type, user])
    await session.commit()

    loaders = LoaderMap(session)
    assert (await loaders.ItemTypeModel.load(item_type.id)).name == "group"
    assert (await loaders.UserModel.load(user.id)).email == "a@b.c"


@pytest.mark.asyncio
async def test_prepare_select_filters_roles_through_relationship(session):
    """The RBAC query path: roles joined from an item and from a type."""
    from src.DBDefinitions.filters import buildFilterStatement

    item_type = ItemTypeModel(name="group")
    item = ItemModel(type_id=item_type.id)
    subject = ItemModel(type_id=item_type.id)
    role_type = RoleTypeModel(name="admin")
    session.add_all([item_type, item, subject, role_type])
    await session.commit()

    session.add(RoleModel(item_id=item_type.id, roletype_id=role_type.id, subject_id=subject.id))
    session.add(RoleModel(item_id=item.id, roletype_id=role_type.id, subject_id=subject.id))
    await session.commit()

    statement = buildFilterStatement(ItemModel, {"roles": {"roletype": {"name": {"_eq": "admin"}}}})
    result = await session.execute(statement)
    assert sorted(row.id for row in result.scalars()) == sorted([item.id, item_type.id])

    statement = buildFilterStatement(ItemTypeModel, {"roles": {"roletype": {"name": {"_eq": "admin"}}}})
    result = await session.execute(statement)
    assert [row.id for row in result.scalars()] == [item_type.id]


@pytest.mark.asyncio
async def test_roles_are_queryable_by_item_id_for_item_and_type(session):
    """``select * from roles where item_id = X`` works for items and types."""
    item_type = ItemTypeModel(name="group")
    item = ItemModel(type_id=item_type.id)
    subject = ItemModel(type_id=item_type.id)
    role_type = RoleTypeModel(name="admin")
    session.add_all([item_type, item, subject, role_type])
    await session.commit()

    session.add(RoleModel(item_id=item_type.id, roletype_id=role_type.id, subject_id=subject.id))
    session.add(RoleModel(item_id=item.id, roletype_id=role_type.id, subject_id=subject.id))
    await session.commit()

    for target_id in (item_type.id, item.id):
        statement = select(RoleModel).where(RoleModel.item_id == target_id)
        result = await session.execute(statement)
        assert len(result.scalars().all()) == 1


@pytest.mark.asyncio
async def test_role_subject_points_at_an_item(session):
    item_type = ItemTypeModel(name="group")
    item = ItemModel(type_id=item_type.id)
    role_type = RoleTypeModel(name="admin")
    session.add_all([item, role_type])
    await session.commit()

    role = RoleModel(item_id=item.id, subject_id=item.id, roletype_id=role_type.id)
    session.add(role)
    await session.commit()

    loaded = await session.get(RoleModel, role.id)
    assert loaded.subject.id == item.id


@pytest.mark.asyncio
async def test_membership_is_a_link_between_user_and_group(session):
    """Membership has no table of its own: it is a Link container/content pair."""
    user = UserModel(email="a@b.c")
    group = GroupModel(email="g@b.c")
    session.add_all([user, group])
    await session.commit()

    session.add(LinkModel(item_id=user.id, container_id=group.id))
    await session.commit()

    members = await session.execute(select(LinkModel).where(LinkModel.container_id == group.id))
    assert [link.item_id for link in members.scalars()] == [user.id]

    memberships = await session.execute(select(LinkModel).where(LinkModel.item_id == user.id))
    assert [link.container_id for link in memberships.scalars()] == [group.id]


@pytest.mark.asyncio
async def test_roles_of_a_foreign_entity_are_read_from_core(session):
    """User is not an item, so permissions are queried from the core domain."""
    user = UserModel(email="a@b.c")
    group = GroupModel(email="g@b.c")
    role_type = RoleTypeModel(name="member")
    session.add_all([user, group, role_type])
    await session.commit()

    session.add(RoleModel(item_id=group.id, subject_id=user.id, roletype_id=role_type.id))
    await session.commit()

    statement = (
        select(RoleModel)
        .where(RoleModel.item_id == group.id)
        .options(selectinload(RoleModel.roletype))
    )
    roles = (await session.execute(statement)).scalars().all()
    assert [role.roletype.name for role in roles] == ["member"]
    assert roles[0].subject_id == user.id