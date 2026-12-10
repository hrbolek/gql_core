from __future__ import annotations

import datetime
import json
import os
import uuid

from uoishelpers.feeders import ImportModels

from src.DBDefinitions import (
    GroupModel,
    GroupTypeModel,
    MembershipModel,
    RoleModel,
    RoleTypeModel,
    StateMachineCategoryModel,
    StateMachineModel,
    StateMachineTypeModel,
    StateModel,
    StateTransitionModel,
    UserModel,
    UserTypeModel,
)


def get_demodata():
    def datetime_parser(json_dict):
        for (key, value) in json_dict.items():
            if key in ["startdate", "enddate", "lastchange", "created"]:
                if value is None:
                    dateValueWOtzinfo = None
                else:
                    try:
                        dateValue = datetime.datetime.fromisoformat(value)
                        dateValueWOtzinfo = dateValue.replace(tzinfo=None)
                    except Exception:
                        print("jsonconvert Error", key, value, flush=True)
                        dateValueWOtzinfo = None

                json_dict[key] = dateValueWOtzinfo

            if (key in ["id", "changedby", "createdby"]) or ("_id" in key):
                if key == "outer_id":
                    json_dict[key] = value
                elif value not in ["", None]:
                    json_dict[key] = uuid.UUID(value)
                else:
                    print(key, value)

        return json_dict

    with open("./systemdata.json", "r", encoding="utf-8") as f:
        jsonData = json.load(f, object_hook=datetime_parser)

    return jsonData


def _type_models():
    return [
        GroupTypeModel,
        RoleTypeModel,
        UserTypeModel,
        StateMachineCategoryModel,
        StateMachineTypeModel,
    ]


def _demo_models():
    return [
        StateMachineModel,
        UserModel,
        GroupModel,
        RoleModel,
        StateModel,
        StateTransitionModel,
        MembershipModel,
    ]


async def initDB(asyncSessionMaker):
    """Seed the database with type data and, in DEMODATA mode, demo entities."""
    DEMODATA = os.environ.get("DEMODATA", None) in ["True", "true"]

    dbModels = _type_models()
    if DEMODATA:
        dbModels.extend(_demo_models())

    jsonData = get_demodata()
    await ImportModels(asyncSessionMaker, dbModels, jsonData)


async def init_database_data(asyncSessionMaker) -> None:
    """Idempotent seed hook called from DatabaseRuntime.start()."""
    await initDB(asyncSessionMaker)


async def backupDB(asyncSessionMaker, filename="./systemdata.backup.json"):
    import dataclasses

    import sqlalchemy

    dbModels = [
        GroupTypeModel,
        RoleTypeModel,
        UserTypeModel,
        StateMachineCategoryModel,
        StateMachineTypeModel,
        StateMachineModel,
        UserModel,
        GroupModel,
        RoleModel,
        StateModel,
        StateTransitionModel,
        MembershipModel,
    ]
    data = {}
    async with asyncSessionMaker() as session:
        for model in dbModels:
            sqlquery = sqlalchemy.select(model)
            rows = await session.execute(sqlquery)
            rowsdict = {}
            for row in rows:
                asdict = dataclasses.asdict(row[0])
                id = asdict.get("id", None)
                if id is None:
                    continue
                rowsdict[id] = asdict
            ids = set(rowsdict.keys())
            current_chunk = set()
            already_chunked = set()
            chunk_id = 0
            while len(already_chunked) < len(ids):
                for row in rowsdict.values():
                    id = row.get("id", None)
                    if id in already_chunked:
                        continue
                    skip_this_id = False
                    keys_to_remove = []
                    for key, value in row.items():
                        if key in {"id", "rbacobject_id", "path"}:
                            continue
                        if isinstance(value, (dict, list)):
                            keys_to_remove.append(key)
                            continue
                        if value is None:
                            continue
                        if value not in ids:
                            continue
                        if isinstance(value, uuid.UUID):
                            print(f"{key}@{id} id UUID {value}")
                            if value not in already_chunked:
                                skip_this_id = True
                                break
                    if skip_this_id:
                        continue
                    for key in keys_to_remove:
                        del row[key]
                    row["_chunk"] = chunk_id
                    current_chunk.add(id)
                print(f"{model.__tablename__} chunk {chunk_id} todo/done/all {len(current_chunk)}/{len(already_chunked)}/{len(ids)}")
                if len(current_chunk) == 0:
                    break
                already_chunked = already_chunked.union(current_chunk)
                current_chunk = set()
                chunk_id += 1
            data[model.__tablename__] = list(rowsdict.values())

        with open(filename, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=4, ensure_ascii=False, default=str)

    print("backup done", flush=True)
