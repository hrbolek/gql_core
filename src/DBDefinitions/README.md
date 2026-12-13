
# DBDefinitions

Adresář `DBDefinitions` obsahuje databázovou vrstvu aplikace.

Tato vrstva definuje SQLAlchemy modely, společný základ databázových entit, vytvoření databázového spojení a testovací/seedovací příkazovou řádku pro práci s databázovými entitami.

DB vrstva nesmí záviset na GraphQL vrstvě ani na service vrstvě.

---

## Účel adresáře

`DBDefinitions` slouží k definici databázových struktur aplikace.

Obsahuje:

* společný základ všech DB modelů,
* doménové SQLAlchemy modely,
* pomocné typy pro UUID sloupce a foreign keys,
* funkci pro vytvoření async databázového engine,
* funkci pro sestavení connection stringu z environment proměnných,
* testovací/seedovací CLI nástroj nad DB entitami.

Typický tok aplikace je:

```text
GraphQL resolver
  ↓
Service
  ↓
Dataloader
  ↓
DBDefinitions / SQLAlchemy model
```

Adresář `DBDefinitions` je tedy nejnižší vrstva backendu.

---

## Struktura

```text
DBDefinitions/
  __init__.py
  BaseModel.py
  main.py
  runtime.py
  seed.py

  Domain_Core/
    __init__.py
    ItemModel.py
    ItemTypeModel.py
    LinkModel.py
    OperationModel.py
    RoleModel.py
    RoleTypeModel.py
    RoleTypeOperationModel.py
    utils.py

  Domain_UG/
    __init__.py
    GroupModel.py
    UserModel.py
```

### `BaseModel.py`

Obsahuje společné SQLAlchemy základy.

Exportuje:

```python
BareBase
BaseModel
BaseDBModel
ForeignBaseDBModel
IDType
UUIDColumn
UUIDFKey
```

Hierarchie:

```text
BareBase                 bez atributů, jen MappedAsDataclass + DeclarativeBase
  ├── BaseDBModel        id, created, lastchange, createdby_id, changedby_id, rbacobject_id
  │     └── ItemModel    + path, parent_id, type_id
  └── (OperationModel)   vlastní string PK, žádné audit sloupce
```

`BareBase` je bezatributový základ. Používá se pro modely, které nechtějí `id` ani audit sloupce — typicky číselníky s přirozeným klíčem.

`BaseDBModel` je základní třída pro entity **této** domény a obsahuje:

```text
id
created
lastchange
createdby_id
changedby_id
rbacobject_id
```

`ForeignBaseDBModel` je základ pro entity **cizí** domény. Má stejné sloupce, ale **vlastní metadata** a primární klíč bez FK na `items`.

Čtyři věci jsou u základů podstatné:

* Všechny jsou deklarované jako `MappedAsDataclass` s `kw_only=True`. Bez `kw_only` by jakýkoli sloupec podtřídy bez defaultu rozbil generovaný `__init__` chybou `non-default argument follows default argument`.
* `BaseDBModel` musí mít `__abstract__ = True`. Jinak SQLAlchemy hlásí `does not have __table__ or __tablename__`.
* `createdby_id`, `changedby_id` a `rbacobject_id` jsou pouhá UUID bez lokální FK constraintu. Uživatel i RBAC objekt patří jinému kontejneru federace, takže tabulka `users` v této databázi neexistuje a FK by znemožnila `create_all`.
* `ForeignBaseDBModel` má vlastní metadata, protože cizí doména je samostatný subgraph s vlastní databází. Kdyby sdílela metadata s `BaseDBModel`, `create_all` a `drop_all` core schématu by sahly i na cizí tabulky.

---

## Doménové modely

Doménové modely jsou seskupené do doménových adresářů.

* `Domain_Core` obsahuje systémové entity z root `README.md`.
* `Domain_UG` obsahuje ukázkovou doménu postavenou nad `Domain_Core`.

### `ItemModel` — tabulka `items`

Základ celého systému. Ostatní datové entity se skládají přes sdílený primární klíč s `items`, takže vztahy a role lze definovat nad libovolnou entitou.

```text
Item
  id
  path
  parent_id      -> items.id
  type_id        -> items.id
```

Item je zároveň uzel stromu (`parent_id`) a má přiřazený typ (`type_id`). Vlastní jméno nenese, to patří typu.

`type_id` míří na `items.id`, nikoli na `item_types.id`, protože typ je sám item (viz níže). Z toho plyne užitečná vlastnost: **typ nemá typ**, takže `type_id IS NULL` označuje typy a `type_id IS NOT NULL` čisté itemy.

#### Materializovaná cesta

`path` je materializovaná cesta od kořene, např. `root-id/a-id/b-id`. Plní ji `ItemService.Create` při vložení, z `path` rodiče:

```python
root.path = str(root.id)
a.path    = f"{root.path}/{a.id}"
b.path    = f"{a.path}/{b.id}"
```

`parent_id` se **nikdy nemění**, takže se `path` nikdy nemusí přepočítávat. To je celý smysl: oprávnění přes rodiče pak stojí jeden dotaz s `IN` nad ids z `path`, místo rekurzivního průchodu stromem.

Když `path` chybí (řádek vznikl dřív, než se plnil), `ItemService.AncestorIds` spadne na průchod přes `parent_id`. Je to pomalejší, ale funguje to.

### `ItemTypeModel` — tabulka `item_types`

Pojmenovaný typ itemu. Je to **joined-table podtřída** `ItemModel`:

```text
ItemType
  id             PK i FK -> items.id
  name
  (zděděno)      path, parent_id, type_id
```

Řádek typu leží v `items` a typová část v `item_types`, obě sdílejí primární klíč. Protože je typ item, **dědí `roles`, `parent`, `children` i `type`**. Díky tomu lze oprávnění odvodit z itemu i z typu stejným dotazem:

```sql
select * from roles where item_id = :value
```

Typový strom je strom itemů omezený na typy, takže `parent_id` ukazuje na `items.id`. Pro pohodlí nabízí `ItemTypeModel.subtypes` typovou obdobu `children` a `ItemTypeModel.items` obsahuje itemy daného typu.

Důsledek dědičnosti: `select(ItemModel)` vrací i instance `ItemTypeModel`. Kdo chce jen čisté itemy, filtruje `ItemModel.type_id.is_not(None)`.

### `LinkModel` — tabulka `links`

Propojuje dvě entity v režimu kontejner / obsah.

```text
Link
  id
  item_id        -> items.id   (obsah)
  container_id   -> items.id   (kontejner)
  startdate
  enddate
```

`valid` je hybridní property. Platí, že chybějící datum znamená „bez omezení", takže link bez obou dat je platný. Python výraz i SQL výraz vracejí stejný výsledek.

### `RoleModel` — tabulka `roles`

Říká, že item má roli určitého typu vůči subjektu.

```text
Role
  id
  item_id        -> items.id        (objekt, na kterém je role deklarovaná)
  subject_id        items.id        (subjekt, vůči kterému role platí)
  roletype_id    -> role_types.id
  deputy
  startdate
  enddate
```

`item_id` má skutečný FK constraint, takže `roles` lze joinovat z `ItemModel` i `ItemTypeModel` přes `prepareSelect`.

`subject_id` je **prosté UUID bez FK constraintu**, i když hodnota je `items.id`. Důvod je praktický: `prepareSelect` staví join bez `ON` clause a druhý FK do `items` by udělal každý takový join nejednoznačný (`AmbiguousForeignKeysError`). Dodržení, že `subject_id` ukazuje na existující item, proto hlídá service vrstva.

### `RoleTypeModel` — tabulka `role_types`

Strom typů rolí.

```text
RoleType
  id
  path
  parent_id      -> role_types.id
  name
  name_en
```

### `OperationModel` — tabulka `operations`

Scope, který typ role uděluje, například `User.Read` nebo `User.Update.Email`.

```text
Operation
  name           PRIMARY KEY, přirozený klíč
  description
```

Operace je číselník, ne dokument: **název je primární klíč**, není žádné `id` ani audit sloupce. Model proto dědí z `BareBase`, ne z `BaseDBModel`.

Důsledek: `uoishelpers` `IDLoader` filtruje na `dbModel.id`, takže `OperationModel` **nemůže mít loader**. Čte se přes `select` v `OperationService`:

```python
await ctx.Services.OperationService.ByName(ctx, "User.Read")
await ctx.Services.OperationService.All(ctx)
await ctx.Services.OperationService.CreateNamed(ctx, "User.Read")
```

### `RoleTypeOperationModel` — tabulka `role_type_operations`

Přiřazuje operation typu role.

```text
RoleTypeOperation
  role_type_id    -> role_types.id
  operation_name  -> operations.name
  PRIMARY KEY (role_type_id, operation_name)
```

Operace se odkazuje **názvem**, takže dvojice `(role_type_id, operation_name)` je primární klíč. Duplicitní přiřazení tím není možné na úrovni databáze, bez samostatného unique constraintu.

I tento model dědí z `BareBase`, takže nemá loader. Zápis i čtení jdou přes service:

```python
await ctx.Services.RoleTypeOperationService.Assign(ctx, role_type_id, "User.Read")
await ctx.Services.RoleTypeOperationService.OperationNamesOf(ctx, role_type_id)
```

`RoleTypeModel.operations` a `OperationModel.role_types` jsou `viewonly` vazby přes `secondary="role_type_operations"`. Zápis vazby se tedy děje vytvořením řádku `RoleTypeOperationModel`, ne přidáním do kolekce.

---

## `Domain_UG` — ukázková cizí doména

`Domain_UG` ukazuje, jak vypadá doména, která **patří jinam**. Obsahuje `UserModel` a `GroupModel`.

Core je samostatná GraphQL doména s vlastní databází. User a Group patří do jiné domény, takže:

* mají **vlastní metadata** (`ForeignBaseDBModel`),
* jejich `id` je prosté UUID **bez FK na `items`**,
* nejsou podtřídy `ItemModel`, takže **nemají** `roles` ani `links`.

```text
User                          Group
  id    UUID (bez FK)           id    UUID (bez FK)
  email                         email
  givenname                     abbreviation
  surname
  created, lastchange,          created, lastchange,
  createdby_id, changedby_id,   createdby_id, changedby_id,
  rbacobject_id                 rbacobject_id
```

Identifikátor je s Core **sdílený**. Řádek `items` se stejným `id` nese pozici ve stromu, typ a role. Spojení vzniká až v GraphQL vrstvě kompozicí nad externím `ItemGQLModel`:

```graphql
type ItemGQLModel @key(fields: "id") {
  id: UUID!
  typeId: UUID
}

type UserGQLModel @key(fields: "id") {
  id: UUID!
  email: String
  givenname: String
  surname: String
  item: ItemGQLModel
}
```

### Členství

Členství nemá vlastní tabulku. Je to core `LinkModel` v režimu kontejner / obsah:

```text
Link
  container_id   -> items.id   (skupina)
  item_id        -> items.id   (člen)
```

Členové skupiny:

```python
select(LinkModel).where(LinkModel.container_id == group.id)
```

Skupiny uživatele:

```python
select(LinkModel).where(LinkModel.item_id == user.id)
```

### Oprávnění

Protože User ani Group nejsou itemy, **nemají** `user.roles`. Role se čtou z Core dotazem:

```python
select(RoleModel).where(RoleModel.item_id == group.id)
```

Role, kterou má uživatel vůči skupině, má `item_id` skupiny a `subject_id` uživatele.

### Důsledek pro `create_all`

`startEngine` zakládá obě metadata, aby se demo dalo spustit jedním voláním. V reálném nasazení by cizí doména měla vlastní databázi a její část by se zde nespouštěla.

---

## Relationship mezi DB modely

Vztahy uvnitř domény jsou deklarované pomocí SQLAlchemy `relationship()`.

**Relationship se záměrně nedeklaruje s anotací `Mapped[...]`:**

```python
class ItemModel(BaseModel):
    __tablename__ = "items"

    # správně
    type = relationship("ItemTypeModel", back_populates="items")
```

a nikoli:

```python
    # špatně
    type: Mapped["ItemTypeModel"] = relationship("ItemTypeModel", back_populates="items")
```

Důvod: `BaseDBModel` je `MappedAsDataclass`, takže anotovaný relationship se stane dataclass fieldem. `uoishelpers.dataloaders.detach_entity()` pak při ukládání do globální cache prochází všechny dataclass fieldy a snaží se načíst i relationship. To se děje mimo async kontext a skončí to chybou:

```text
sqlalchemy.exc.MissingGreenlet: greenlet_spawn has not been called
```

Bez anotace relationship dataclass fieldem není, `detach_entity()` ho přeskočí a vše funguje. Toto je i konvence použitá v `gql_ug`.

Relationship je důležitý i pro testovací/seedovací CLI, protože umožňuje vytvářet vnořené entity.

### Stromové operace

`uoishelpers` má pro stromy dvě pomůcky, které čtou class atributy `path_attribute_name`, `parent_attribute_name`, `parent_id_attribute_name` a `children_attribute_name`:

* `TreeInputStructureMixin` v `uoishelpers.resolvers.Insert`
* `move_subtree` v `uoishelpers.dataloaders`

Tyto atributy **nejsou** v modelech deklarované. Stromové operace se v tomto projektu implementují nově, takže se na konvence `uoishelpers` nevážeme. Kdyby se `move_subtree` nebo `TreeInputStructureMixin` použily, je potřeba atributy doplnit.

---

## Odvozování oprávnění

Zdrojem informace o oprávněních je tabulka `roles`. Pro libovolný item i typ se ptáme stejně:

```sql
select * from roles where item_id = :value
```

a připojují se další tabulky:

```sql
select r.*, rt.name as roletype_name, o.name as operation_name
from roles r
join role_types rt on rt.id = r.roletype_id
left join role_type_operations rto on rto.role_type_id = rt.id
left join operations o on o.id = rto.operation_id
where r.item_id = :value
```

Tento dotaz funguje pro `items.id` i pro `item_types.id`, protože typ je podtřída itemu a sdílí s ním primární klíč.

V SQLAlchemy se stejný dotaz staví takto:

```python
from sqlalchemy import select
from src.DBDefinitions import RoleModel, RoleTypeModel

statement = (
    select(RoleModel)
    .where(RoleModel.item_id == value)
)
```

Role s navázaným typem role a jeho operacemi:

```python
from sqlalchemy.orm import selectinload

statement = (
    select(RoleModel)
    .where(RoleModel.item_id == value)
    .options(
        selectinload(RoleModel.roletype).selectinload(RoleTypeModel.operations)
    )
)
```

Filtrovat lze i z druhé strany, přes `prepareSelect`:

```python
from uoishelpers.dataloaders import prepareSelect

# všechny itemy, které mají roli "admin"
prepareSelect(ItemModel, {"roles": {"roletype": {"name": {"_eq": "admin"}}}})

# totéž pro typy
prepareSelect(ItemTypeModel, {"roles": {"roletype": {"name": {"_eq": "admin"}}}})
```

### Co je potřeba dodržet

* `RoleModel.item_id` musí mít FK constraint na `items.id`. `prepareSelect` staví join z FK, ne z `primaryjoin`.
* `RoleModel.subject_id` FK mít nesmí. Druhý FK do `items` by způsobil `AmbiguousForeignKeysError` u každého joinu `items ↔ roles`.
* `ItemModel.type_id` míří na `items.id`, ne na `item_types.id`. Typ je item, takže i typ má `parent_id` v `items`.
* `ItemModel.type` je `viewonly` vazba s `primaryjoin`. Přes `prepareSelect` se filtrovat nedá, protože mezi `items` a `items` vede víc FK; pro filtrování podle typu se používá `type_id`.

---

## Service vrstva

`src/ServiceDefinitions` leží mezi GraphQL vrstvou a loadery. GraphQL model nikdy nesahá na loader přímo; volá service a ta vlastní pravidla persistence.

```text
ServiceDefinitions/
  BaseService.py       CRUD, optimistický zámek, mapování chyb
  ServiceContext.py    ServiceContext + ServiceRegistry
  Domain_Core/
    ItemService.py     itemy, typy, strom, linky
    RBACService.py     role, typy rolí, operace, oprávnění
```

Jsou jen **dvě** services. Dělicí linie není „jedna entita = jedna service", ale:

* `ItemService` — co odpovídá na otázky o itemech a vztazích mezi nimi,
* `RBACService` — co odpovídá na otázky o oprávněních.

`ItemTypeModel` je podtřída `ItemModel`, takže typy obsluhují stejné dotazy jako itemy. Kdyby měl každý model vlastní service, vznikly by tři services s totožným jednořádkovým tělem (`Children`, `Subtypes`, `Subtypes`).

### `ServiceContext`

Nese loadery aktuálního requestu, přihlášeného uživatele a registry služeb:

```python
from src.Dataloaders import LoaderMap
from src.ServiceDefinitions import ServiceContext

ctx = ServiceContext(loaders=LoaderMap(session), user={"id": str(user_id)})
```

Chová se zároveň jako mapping, protože to `uoishelpers` input modely očekávají (`ctx["loaders"]`, `ctx.get("loaders")`, `"loaders" in ctx`).

### `BaseService`

Poskytuje `Create`, `ReadById`, `ReadPage`, `Update`, `Delete`, `ResolveReference`, `InsertEntity`, `UpdateEntity`, `DeleteEntity` a `ExecuteServiceMethod`.

Optimistický zámek: `UpdateEntity` a `DeleteEntity` porovnávají `lastchange`. Když se liší, skončí to `ServiceExceptionWithCode` s kódem `7163dd9c-752c-4d1d-a89e-0bdbc7988a8e`.

### `RBACService`

Oprávnění lze počítat ve třech rozsazích (`PermissionScope`):

| Scope | Co zahrne | Jak se počítá |
|---|---|---|
| `DIRECT` | jen role na itemu | `where item_id = :id` |
| `ANCESTORS` | item + všichni rodiče | ids z `items.path`, jeden dotaz s `IN` |
| `CONTAINERS` | item + rodiče + kontejnery a jejich rodiče | ids z `path` itemu i kontejnerů |

#### Popisný dotaz

`OperationsForItem` vrací **všechny** operace udělené na itemu i s tím, kdo je uděluje:

```python
grants = await ctx.Services.RBACService.OperationsForItem(ctx, item_id)
for grant in grants:
    grant.operation      # "User.Read"
    grant.role_ids       # které role to udělují
    grant.roletype_ids   # jejich typy
    grant.subject_ids    # vůči komu
    grant.item_ids       # na kterých itemech
```

#### Rychlé ověření

Když je známá hledaná operace, je rychlejší ji dát přímo do dotazu — databáze se zastaví na prvním shodném řádku:

```python
await ctx.Services.RBACService.HasOperation(ctx, item_id, "User.Read", PermissionScope.DIRECT)
await ctx.Services.RBACService.HasOperation(ctx, item_id, "User.Read", PermissionScope.ANCESTORS)
await ctx.Services.RBACService.HasOperation(ctx, item_id, "User.Read", PermissionScope.CONTAINERS)
```

Zkratky pro časté případy:

```python
await ctx.Services.RBACService.HasOperationDirect(ctx, item_id, "User.Read")
await ctx.Services.RBACService.HasOperationWithAncestors(ctx, item_id, "User.Read")
await ctx.Services.RBACService.HasOperationWithContainers(ctx, item_id, "User.Read")
```

#### Množinové dotazy pro každý scope

```python
await ctx.Services.RBACService.OperationsDirect(ctx, item_id)
await ctx.Services.RBACService.OperationsWithAncestors(ctx, item_id)
await ctx.Services.RBACService.OperationsWithContainers(ctx, item_id)
await ctx.Services.RBACService.OperationsForSubjectOnItem(ctx, item_id, subject_id, scope)
```

Počítají se jen **platné** role, takže expirovaná role neuděluje nic. Funguje to pro item i typ, protože typ je podtřída itemu.

### `ItemService`

Vše o itemech a vazbách mezi nimi:

```python
await ctx.Services.ItemService.Create(ctx, ItemModel(type_id=type_id))
await ctx.Services.ItemService.Children(ctx, item_id)
await ctx.Services.ItemService.Subtypes(ctx, type_id)
await ctx.Services.ItemService.ItemsOfType(ctx, type_id)
await ctx.Services.ItemService.MembersOf(ctx, container_id)
await ctx.Services.ItemService.ContainersOf(ctx, item_id)
await ctx.Services.ItemService.ValidMembersOf(ctx, container_id)
```

`Create` je v této service přepsaný: `BaseService.Create` jde přes `getLoader`, který je vázaný na `ItemModel`, ale tato service vkládá i typy a linky. Entity se proto přidávají přímo do session.

### Operace v `RBACService`

`OperationModel` nemá `id`, takže operace nejdou přes loader:

```python
await ctx.Services.RBACService.OperationByName(ctx, "User.Read")
await ctx.Services.RBACService.AllOperations(ctx)
await ctx.Services.RBACService.EnsureOperation(ctx, "User.Read")        # idempotentní
await ctx.Services.RBACService.CreateOperation(ctx, "User.Read")        # odmítne duplicitu
await ctx.Services.RBACService.AssignOperation(ctx, role_type_id, "User.Read")
await ctx.Services.RBACService.UnassignOperation(ctx, role_type_id, "User.Read")
await ctx.Services.RBACService.OperationNamesOf(ctx, role_type_id)
```

### Role v `RBACService`

```python
await ctx.Services.RBACService.CreateRole(ctx, RoleModel(...))
await ctx.Services.RBACService.CreateRoleType(ctx, RoleTypeModel(...))
await ctx.Services.RBACService.RolesOnItem(ctx, item_id)
await ctx.Services.RBACService.RolesOfSubject(ctx, subject_id)
await ctx.Services.RBACService.RolesWithOperations(ctx, item_id)
```

### Modely bez loaderu

`IDLoader` je typovaný `DataLoader[uuid.UUID, T]` a v `batch_load_fn` filtruje na `dbModel.id`. Model, který dědí z `BareBase` a má vlastní klíč, proto **nemůže** mít loader:

* `OperationModel` — primární klíč je `name`
* `RoleTypeOperationModel` — primární klíč je `(role_type_id, operation_name)`

Tyto modely nejsou v `LoaderMap` a čtou se přes `select` ve své service. `LoaderMapBase` by jim loader vytvořil automaticky, protože prochází celý registry, takže je potřeba je z `LoaderMap` vynechat.

### Poznámka k `filter_by`

`IDLoader.filter_by` s jediným filtrem jde přes foreign-key loader, který hodnotu bere jako seznam klíčů. Pro textový sloupec to nefunguje, proto services používají `select(...)` a `loader.execute_select(...)`.

---

## `__init__.py`

Soubor `DBDefinitions/__init__.py` exportuje základní prvky DB vrstvy a importuje doménové modely.

```python
from .BaseModel import BareBase, BaseDBModel, BaseModel, ForeignBaseDBModel, IDType, UUIDColumn, UUIDFKey
from .Domain_Core import (
    ItemModel,
    ItemTypeModel,
    LinkModel,
    OperationModel,
    RoleModel,
    RoleTypeModel,
    RoleTypeOperationModel,
)
```

Import doménových modelů je důležitý.

SQLAlchemy registry zná pouze ty modely, které byly importované. Testovací CLI používá implicitní introspekci přes:

```python
BaseDBModel.registry.mappers
```

Nový model tedy není potřeba ručně registrovat v CLI, ale musí být importovaný v `DBDefinitions/__init__.py`.

---
## Vytvoření databázového spojení

Funkce:

```python
ComposeConnectionString()
```

sestaví connection string z environment proměnných.

Používané proměnné:

```text
POSTGRES_USER
POSTGRES_PASSWORD
POSTGRES_DB
POSTGRES_HOST
CONNECTION_STRING
```

Výchozí hodnoty:

```text
POSTGRES_USER=postgres
POSTGRES_PASSWORD=example
POSTGRES_DB=data
POSTGRES_HOST=localhost:5432
```

Výsledný výchozí connection string:

```text
postgresql+asyncpg://postgres:example@localhost:5432/data
```

Proměnná `CONNECTION_STRING` má přednost před jednotlivými proměnnými.

Příklad:

```bash
export CONNECTION_STRING='postgresql+asyncpg://postgres:example@localhost:5432/data'
```

Na Windows PowerShell:

```powershell
$env:CONNECTION_STRING = "postgresql+asyncpg://postgres:example@localhost:5432/data"
```

---

## Inicializace engine

Funkce:

```python
async def startEngine(connectionstring, makeDrop=False, makeUp=True):
    ...
```

vytvoří asynchronní SQLAlchemy engine a vrátí async session maker.

Parametry:

```text
connectionstring
  databázový connection string

makeDrop
  pokud je True, provede BaseModel.metadata.drop_all

makeUp
  pokud je True, provede BaseModel.metadata.create_all
```

Funkce je určena hlavně pro lokální vývoj, testování a seedování.

V produkčním prostředí je vhodnější používat migrace, například Alembic.

### SQLite

Pro testy a lokální běh bez Postgresu lze použít SQLite:

```powershell
$env:CONNECTION_STRING = "sqlite+aiosqlite:///./local.db"
```

`startEngine` pozná SQLite podle prefixu connection stringu a vynechá parametry poolu (`pool_size`, `max_overflow`), které SQLite dialekt odmítá.

### Diagnostické výpisy

`startEngine` i seed zapisují průběh na `stderr`, nikoli na `stdout`. Výstup CLI tak zůstává čistý JSON a je strojově zpracovatelný.

---

## Seedování

Soubor `seed.py` obsahuje `init_database_data(asyncSessionMaker)`.

Funkce načte seed soubor a vloží data přes `uoishelpers.feeders.ImportModels`.

Cesta k seed souboru:

```text
SYSTEMDATA_PATH, výchozí ./systemdata.json
```

Když soubor neexistuje, seed se přeskočí a vypíše se informace na `stderr`. Prázdná databáze tedy není chyba.

Seedované modely:

```text
typy:      ItemTypeModel, RoleTypeModel, OperationModel
demodata:  ItemModel, LinkModel, RoleModel, RoleTypeOperationModel
```

Demodata se seedují pouze když je `DEMODATA=True`.

---

## Runtime

Soubor `runtime.py` obsahuje `DatabaseRuntime`, procesně sdílený runtime, který vlastní session maker.

```python
from src.DBDefinitions.runtime import DatabaseRuntime, DatabaseSettings

runtime = DatabaseRuntime()
await runtime.start(DatabaseSettings(make_drop=True, make_up=True, seed_data=True))

async with runtime.session() as session:
    ...

await runtime.stop()
```

`DatabaseSettings`:

```text
connection_string   None znamená ComposeConnectionString()
make_drop           drop_all před create_all
make_up             create_all
seed_data           zavolat init_database_data
```

---

# Testovací / seedovací CLI

Soubor:

```text
DBDefinitions/main.py
```

obsahuje testovací příkazovou řádku nad DB entitami.

CLI je určeno pro:

* lokální testování DB modelů,
* ruční vytvoření seed dat,
* ověření relationship vazeb,
* rychlou kontrolu obsahu databáze.

Není to aplikační API.

Aplikační přístup k datům má stále probíhat přes:

```text
GraphQL resolver → Service → Dataloader → DB
```

---


## Spuštění CLI

Z rootu projektu:

```bash
python -m src.DBDefinitions.main ItemType list '{}'
```

Root projektu je adresář, který obsahuje složku `src`.

Příklad:

```text
project-root/
  src/
    DBDefinitions/
      main.py
```

Pak:

```bash
cd project-root
python -m src.DBDefinitions.main ItemType list '{}'
```

---

## Obecný tvar příkazu

```bash
python -m src.DBDefinitions.main <entity> <operation> <payload>
```

Kde:

```text
entity
  název entity, název modelu nebo název tabulky

operation
  create, get, list, update, delete

payload
  JSON objekt nebo odkaz na JSON soubor pomocí @soubor.json
```

Příklady názvu entity:

```text
Item
ItemModel
items
ItemType
ItemTypeModel
item_types
RoleType
RoleTypeModel
role_types
```

Entity se dohledávají implicitně přes SQLAlchemy registry.

CLI tedy nepotřebuje ruční výčet entit.

---

## Doporučený způsob předávání payloadu

Pro jednoduché payloady lze JSON předat přímo:

```bash
python -m src.DBDefinitions.main ItemType list '{}'
```

Pro složitější payloady je doporučené použít JSON soubor:

```bash
python -m src.DBDefinitions.main ItemType list @filter.json
```

To je bezpečnější zejména na Windows, kde shell jinak často rozbije JSON na více argumentů.

Soubory se čtou jako `utf-8-sig`, takže fungují i soubory s BOM, které zapisuje Windows PowerShell 5.1.

---

## Create

Vytvoření jednoduché entity:

```bash
python -m src.DBDefinitions.main ItemType create @itemtype_create.json
```

`itemtype_create.json`:

```json
{
  "name": "group",
  "name_en": "group"
}
```

---

## Create s vnořenými entitami

Pokud je v DB modelu deklarovaný SQLAlchemy relationship, lze vytvářet i vnořené entity.

Příklad — typ role s podtypy:

```bash
python -m src.DBDefinitions.main RoleType create @roletype_with_subtypes.json
```

`roletype_with_subtypes.json`:

```json
{
  "name": "teacher",
  "name_en": "teacher",
  "subtypes": [
    {
      "name": "lecturer"
    },
    {
      "name": "assistant"
    }
  ]
}
```

CLI vytvoří jeden `RoleTypeModel` a k němu dva `RoleTypeModel` potomky.

---

## Get / Read single

Načtení jedné entity podle primárního klíče:

```bash
python -m src.DBDefinitions.main ItemType get @itemtype_get.json
```

`itemtype_get.json`:

```json
{
  "id": "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
}
```

Identifikátory se v payloadu předávají jako string a CLI je před použitím převede na `uuid.UUID`. Totéž platí pro `datetime` sloupce.

Načtení včetně relationship:

```json
{
  "id": "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa",
  "include": ["subtypes", "items"]
}
```

---

## List / Read multi

Načtení více entit bez filtru:

```bash
python -m src.DBDefinitions.main ItemType list '{}'
```

Načtení s limitem, offsetem a řazením:

```bash
python -m src.DBDefinitions.main ItemType list @itemtype_list.json
```

`itemtype_list.json`:

```json
{
  "limit": 10,
  "offset": 0,
  "order_by": "name"
}
```

`order_by` je název sloupce. Prefix `-` znamená sestupné řazení:

```json
{
  "order_by": "-created"
}
```

---

## List s filtrem

Pro filtrování se používá funkce `prepareSelect` z `uoishelpers`.

Pokud `where` není uvedené nebo je prázdné, CLI použije jednoduché:

```python
select(Model)
```

Pokud `where` uvedené je, CLI použije:

```python
prepareSelect(Model, where)
```

Filtr musí odpovídat rigidní struktuře `prepareSelect`.

Správný jednoduchý filtr:

```json
{
  "where": {
    "name": {
      "_ilike": "%group%"
    }
  }
}
```

Příklad spuštění:

```bash
python -m src.DBDefinitions.main ItemType list @itemtype_filter.json
```

`itemtype_filter.json`:

```json
{
  "where": {
    "name": {
      "_ilike": "%group%"
    }
  },
  "limit": 10,
  "offset": 0
}
```

---

## Logické operátory ve filtru

`prepareSelect` podporuje logické operátory `_and` a `_or`.

Příklad:

```json
{
  "where": {
    "_and": [
      {
        "name": {
          "_ilike": "%group%"
        }
      },
      {
        "name_en": {
          "_eq": "group"
        }
      }
    ]
  }
}
```

Příklad s `_or`:

```json
{
  "where": {
    "_or": [
      {
        "name": {
          "_eq": "alpha"
        }
      },
      {
        "name": {
          "_eq": "beta"
        }
      }
    ]
  }
}
```

Každý uzel filtru musí mít právě jeden klíč.

---

## Podporované operátory filtru

Podle implementace `prepareSelect` jsou podporované například:

```text
_eq
_lt
_le
_gt
_ge
_in
_like
_ilike
_startswith
_endswith
```

Příklad:

```json
{
  "where": {
    "name": {
      "_startswith": "tea"
    }
  }
}
```

Příklad `_in`:

```json
{
  "where": {
    "name": {
      "_in": ["teacher", "lecturer", "assistant"]
    }
  }
}
```

---

## Filtrování přes relationship

Pokud má model deklarovaný SQLAlchemy relationship **s FK constraintem**, lze přes něj filtrovat.

Příklad — itemy, které mají roli daného typu:

```json
{
  "where": {
    "roles": {
      "roletype": {
        "name": {
          "_eq": "admin"
        }
      }
    }
  }
}
```

V takovém případě `prepareSelect` vytvoří potřebný join na cílový model relationship.

### Kdy filtrovat přes sloupec místo relationship

`prepareSelect` staví join z FK constraintu a bez `ON` clause. Proto nefunguje tam, kde mezi dvěma tabulkami vede víc FK:

```json
{
  "where": {
    "type": {
      "name": {
        "_eq": "group"
      }
    }
  }
}
```

`items` má dvě FK do `items` (`parent_id`, `type_id`), takže tento filtr skončí `AmbiguousForeignKeysError`. Filtrujte přes sloupec:

```json
{
  "where": {
    "type_id": {
      "_eq": "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
    }
  }
}
```

Stejné pravidlo platí pro `RoleModel.item` a `RoleModel.subject`: obě ukazují na `items`, takže filtrujte přes `item_id` a `subject_id`.

---

## Update

Aktualizace entity podle primárního klíče:

```bash
python -m src.DBDefinitions.main ItemType update @itemtype_update.json
```

`itemtype_update.json`:

```json
{
  "id": "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa",
  "name": "renamed"
}
```

---

## Delete

Smazání entity podle primárního klíče:

```bash
python -m src.DBDefinitions.main ItemType delete @itemtype_delete.json
```

`itemtype_delete.json`:

```json
{
  "id": "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
}
```

---
## Přepínače CLI

### `--drop`

Smaže všechny tabulky a znovu je vytvoří před provedením operace.

```bash
python -m src.DBDefinitions.main ItemType list '{}' --drop
```

Používat pouze proti lokální testovací databázi.

### `--no-makeup`

Nevytváří tabulky přes `BaseModel.metadata.create_all`.

```bash
python -m src.DBDefinitions.main ItemType list '{}' --no-makeup
```

---

## Přidání nové DB entity

Při přidání nové entity je potřeba:

1. vytvořit model v příslušné doméně,
2. zajistit, že dědí z `BaseDBModel`,
3. importovat model v doménovém `__init__.py`,
4. importovat doménový model v `DBDefinitions/__init__.py`.

Příklad:

```python
from .Domain_Core import ItemModel, ItemTypeModel
```

Díky tomu se model dostane do SQLAlchemy registry a CLI jej najde automaticky.

Není potřeba přidávat entitu do žádného explicitního seznamu v `main.py`.

Při psaní modelu platí:

* relationship deklaruj bez anotace `Mapped[...]` (viz sekce Relationship),
* každý sloupec, který nemá default, musí být `nullable=True` s `default=None`, nebo musí mít default,
* FK na tabulku, která v této databázi neexistuje, použij jen tehdy, když ji sem také přidáš.

---

## HTTP API

`src/ApiDefinitions` vystavuje core services jako samostatnou HTTP službu. GraphQL kontejnery v jiných procesech ji volají místo toho, aby importovaly services.

```text
ApiDefinitions/
  app.py             FastAPI aplikace, lifespan nad DatabaseRuntime
  dependencies.py    ServiceContext pro jeden request
  schemas.py         Pydantic modely requestů a odpovědí
  routers/
    items.py         itemy, typy, strom, linky
    rbac.py          role, typy rolí, operace, oprávnění
```

### Spuštění

```bash
uvicorn src.ApiDefinitions.app:app --host 0.0.0.0 --port 8000
```

Konfigurace jde z prostředí, stejné proměnné jako u DB vrstvy:

```text
CONNECTION_STRING   nebo POSTGRES_*
DB_MAKE_DROP        výchozí False
DB_MAKE_UP          výchozí True
DB_SEED             výchozí False
```

### Endpointy

| Metoda | Cesta | Význam |
|---|---|---|
| `GET` | `/health` | liveness a stav databáze |
| `POST` | `/itemtypes` | vytvořit typ |
| `GET` | `/itemtypes` | seznam typů |
| `GET` | `/itemtypes/{id}` | jeden typ |
| `GET` | `/itemtypes/{id}/subtypes` | podtypy |
| `GET` | `/itemtypes/{id}/items` | itemy typu |
| `POST` | `/items` | vytvořit item |
| `GET` | `/items/{id}` | jeden item |
| `GET` | `/items/{id}/children` | potomci |
| `POST` | `/links` | vytvořit vazbu kontejner / obsah |
| `GET` | `/containers/{id}/members` | členové, `?valid_only=true` |
| `GET` | `/items/{id}/containers` | kontejnery itemu |
| `POST` | `/roletypes` | vytvořit typ role |
| `GET` | `/roletypes` | seznam typů rolí |
| `POST` | `/operations` | vytvořit operaci |
| `GET` | `/operations` | seznam operací |
| `GET` | `/operations/{name}` | operace podle názvu |
| `POST` | `/roletypes/{id}/operations` | přiřadit operaci typu role |
| `GET` | `/roletypes/{id}/operations` | operace typu role |
| `DELETE` | `/roletypes/{id}/operations/{name}` | odebrat přiřazení |
| `POST` | `/roles` | vytvořit roli |
| `GET` | `/items/{id}/roles` | role na itemu |
| `GET` | `/subjects/{id}/roles` | role subjektu |
| `GET` | `/items/{id}/permissions` | operace udělené na item i s rolemi |
| `GET` | `/items/{id}/permissions/{name}` | má item operaci? `?scope=direct\|ancestors\|containers` |
| `GET` | `/items/{id}/permissions/subject/{sid}` | co smí subjekt, `?scope=` |

### Chybové stavy

```text
404   entita nenalezena
409   duplicita (operace, přiřazení)
422   neplatný vstup (např. UUID, neznámý scope)
```

### Transakce

Každý request dostane vlastní `AsyncSession` a `LoaderMap`. Endpoint, který zapisuje, volá `commit()` sám, takže neúspěšný request po sobě nic nezanechá.

### Co v API není

Autentizace. První verze předpokládá důvěru v síť. Kdyby bylo potřeba, `uoishelpers.authenticationMiddleware` se nasadí stejně jako v `gql_ug`.

---

## Použití jako externí autorizační služba

Aplikace umí odpovědět na otázku „smí subjekt X provést operaci Y na itemu Z". Externí aplikace ji volá místo vlastní implementace autorizace.

### Rozhodovací endpoint

```http
POST /authorize
Content-Type: application/json

{
  "operation": "User.Read",
  "item_ids": ["...", "...", "..."],
  "scope": "ancestors",
  "subject_id": "...",
  "explain": false
}
```

```json
{
  "operation": "User.Read",
  "scope": "ancestors",
  "allowed": ["id1", "id3"],
  "denied": ["id2"],
  "grants": []
}
```

`item_ids` je pole, takže seznam se rozhodne **jedním dotazem**. Naměřeno na 50 itemech:

```text
50 samostatných kontrol   197 ms
jeden dávkový dotaz        14 ms
```

`explain: true` přidá do `grants` role, které kladné rozhodnutí udělily — pro audit a ladění.

### Klientská knihovna

`src/AuthzClient` je tenký klient, který řeší URL, timeout a chyby:

```python
from src.AuthzClient import AuthzClient, AuthzError

async with AuthzClient("http://core:8000", timeout=5.0) as authz:
    # jedna kontrola
    if await authz.can(subject_id, "User.Read", item_id, scope="ancestors"):
        ...

    # seznam najednou
    allowed = await authz.filter_allowed(subject_id, "User.Read", item_ids)

    # s odůvodněním
    decision = await authz.explain(subject_id, "User.Read", item_id)
    decision.grants[0].roletype_ids

    # co je na itemu uděleno
    operations = await authz.permissions(item_id)
```

Transportní chyby a nenulové stavy se překládají na `AuthzError`.

### Jak to zapojit do cizí aplikace

1. Aplikace zná `subject_id` (uživatele) a `item_id` (objekt, na který se ptá).
2. Zavolá `POST /authorize` s operací, kterou chce provést.
3. Podle `allowed` / `denied` pustí nebo odmítne akci.

Pro seznamy se používá jedna dávka, ne N requestů. Pro stránkování stačí rozhodnout jen itemy na stránce.

### Cache

Klient záměrně necachuje. Rozhodnutí závisí na čase (role mají `startdate`/`enddate`), takže dobu platnosti zná jen volající aplikace. Doporučená strategie je krátká TTL (sekundy) na klíč `(subject_id, operation, item_id, scope)`.

---

## Architektonická pravidla

DB vrstva:

* smí používat SQLAlchemy,
* smí definovat tabulky, sloupce, foreign keys a relationship,
* smí obsahovat testovací/seedovací CLI,
* nesmí importovat GraphQL typy,
* nesmí importovat resolver vrstvu,
* nesmí importovat service vrstvu.

Service vrstva:

* smí importovat DB modely a loadery,
* nesmí importovat GraphQL typy ani resolver vrstvu,
* vlastní pravidla persistence: generování `id`, audit stopy, optimistický zámek, mapování chyb.

API vrstva (`src/ApiDefinitions`):

* smí importovat service vrstvu,
* nesmí importovat DB modely pro zápis business pravidel — jen pro čtení jednoduchých dotazů,
* nesmí obsahovat business pravidla, ta patří do service.

GraphQL vrstva nesmí typově ani importně odkazovat na DB modely ani na loadery. Volá pouze service.

Propojení mezi DB, loader, service a GQL vrstvou se řeší přes explicitní registry, názvy loaderů a Protocol anotace ve vyšších vrstvách.

---

## Doporučené použití

Tento adresář je vhodný používat pro:

```text
definici databázového schématu
lokální vytvoření tabulek
seedování testovacích dat
rychlé ověření relationship vazeb
ladění prepareSelect filtrů
```

Není určen jako hlavní aplikační rozhraní.

Pro aplikační logiku používej service vrstvu v `src/ServiceDefinitions`.

Pro HTTP přístup k services používej `src/ApiDefinitions`.

Pro GraphQL API používej resolver vrstvu.
