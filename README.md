# gql_core

Základní datový model pro federaci UOIS. Obsahuje systémové entity, na kterých
staví ostatní kontejnery federace.

## Implementace

Služba existuje ve třech implementacích nad jedním kontraktem:

| Implementace | Technologie | Port | Zdroj |
| --- | --- | --- | --- |
| Python | FastAPI + SQLAlchemy | 8001 | [implementations/python](implementations/python) |
| C# | ASP.NET Core + Npgsql | 8002 | [implementations/dotnet](implementations/dotnet) |
| Rust | Axum + sqlx | 8003 | [implementations/rust](implementations/rust) |

Kontrakt je v [contract](contract): schéma databáze, OpenAPI a soubor
očekávaných autorizačních odpovědí. Všechny tři implementace procházejí stejným
conformance testem, takže se nemohou rozejít v sémantice.

```bash
cp .env.example .env      # upravte tajemství
./stack.sh up             # spustí všechny tři, každou s vlastní databází
./stack.sh status
./stack.sh conformance    # ověří kontrakt na všech třech
./stack.sh benchmark      # schodišťový zátěžový test všech tří v jednom běhu
```

Pro testovací nasazení bez konfigurace stačí jeden soubor:

```bash
mkdir auth_core_test && cd auth_core_test
curl -O https://raw.githubusercontent.com/hrbolek/gql_core/main/docker-compose.example.yml
mv docker-compose.example.yml docker-compose.yml
docker compose up -d
docker compose --profile loadtest up -d locust
```

`docker-compose.example.yml` nepotřebuje žádný mount ani env vars: schéma i
locustfile jsou zapečené v image a každá proměnná má testovací výchozí hodnotu.

Nasazení používá publikované image z GitHub Container Registry
(`ghcr.io/hrbolek/auth_core-{python,dotnet,rust,locust,schema}`). Verzi vybírá
`AUTH_CORE_TAG`:

```bash
AUTH_CORE_TAG=1.0.0 ./stack.sh pull
```

Image publikuje workflow
[.github/workflows/publish-images.yml](.github/workflows/publish-images.yml):
nejdřív ověří každou implementaci, pak publikuje, pak spustí publikované image
a ověří na nich kontrakt.

Podrobnosti: [IMPLEMENTATIONS.md](IMPLEMENTATIONS.md).

## Systémové entity

- **ITEM** (`items`)
  - základní entita, uzel stromu rodičů / dětí
  - představuje základ pro ostatní datové entity
- **Typ** (`item_types`)
  - pojmenovaný typ itemu, joined-table podtřída `ITEM`
  - typ je tedy také item a dědí role i strom
- **Link** (`links`)
  - propojuje dvě entity v režimu kontejner / obsah
- **Role** (`roles`)
  - představuje, že item (objekt) má roli vůči subjektu
- **RoleType** (`role_types`)
  - strom typů rolí
- **Operation** (`operations`)
  - scope, např. `User.Read` nebo `User.Update.Email`
  - `name` je primární klíč, model nemá `id` ani audit sloupce
  - s typem role je propojeno přes `role_type_operations`

## Skládání entit

Další datové entity jsou kompoziční pomocí sdíleného primárního klíče s `ITEM`.
Díky tomu lze definovat vztahy a platné role nad libovolným itemem.

Předpokládá se, že další kontejnery ve federaci využívají `ITEM`, který obalují.

## Oprávnění

Autorizační systém reprezentuje jednu logickou množinu efektivních oprávnění:

```text
EffectivePermissions(subject_id, item_id, operation_name)
```

Množina není fyzicky materializovaná. Každá veřejná metoda je jiný dotaz nad
toutéž množinou a všechny procházejí jedním místem (`RBACService._EffectiveRows`),
takže se nemohou rozejít.

Zdroj dat je tabulka `roles`:

```sql
select * from roles where item_id = :value
```

Protože je typ podtřída itemu a sdílí s ním primární klíč, funguje stejný dotaz
pro item i pro typ. Připojují se `role_types` a přes `role_type_operations`
i `operations`.

### Rozsahy

| Scope | Co se vyhodnocuje |
|---|---|
| `DIRECT` | jen role přidělené přímo na hodnoceném objektu |
| `ANCESTORS` | objekt a jeho předci; `Link` se nepoužívá |
| `CONTAINERS` | objekt, předci, kontejnery, do kterých je objekt přímo vložen, a jejich předci |

Povolené cesty:

```text
DIRECT:      item
ANCESTORS:   item -> ancestors
CONTAINERS:  item -> ancestors
             item -> container -> ancestors
```

### Omezení tranzitivity

Tato pravidla platí bez výjimky a hlídá je `ItemService.AncestorIdsOfContainers`:

- přes `Link` lze v jedné cestě přejít **maximálně jednou**; oprávnění získané
  přes `Link` se do dalšího `Link` nepřenáší (implementováno snímkem operací
  kontejnerů před průchodem, takže výsledek nezávisí na pořadí řádků),
- `Link` se vyhodnocuje jen pro původní objekt, ne pro jeho předky,
- členství předků se nepoužívají,
- kontejner se nenásleduje do dalšího kontejneru,
- oprávnění získané přes `Link` se nepřenáší na potomky člena,
- oprávnění se nepřenáší z typu objektu na instance,
- role přidělená skupině se nepřenáší na členy skupiny.

### Nezávislost rolí a členství

Role a `Link` jsou nezávislé. Ukončení platnosti `Link`:

- neodstraní roli,
- nezmění platnost role,
- neovlivní jinou autorizační cestu,
- způsobí, že oprávnění už nelze přes tento vztah odvodit.

### Časová platnost

Role i `Link` mají `startdate` a `enddate`. Chybějící mez znamená „bez omezení".
Jeden autorizační dotaz používá **jeden referenční čas** (`_now()`), takže se
nemůže stát, že by dvě části téhož dotazu viděly jiný okamžik.

### Service vrstva

```python
# popisně: co je uděleno a kdo to uděluje
await ctx.Services.RBACService.OperationsForItem(ctx, item_id)

# rychle: znám operaci, chci boolean
await ctx.Services.RBACService.IsGranted(ctx, item_id, "User.Read", PermissionScope.ANCESTORS)

# rozhodnutí pro konkrétní subjekt (subject_id je povinný)
await ctx.Services.RBACService.Authorize(ctx, item_id, "User.Read", subject_id=subject_id)

# všechny cesty, které oprávnění udělují
await ctx.Services.RBACService.Explain(ctx, subject_id, item_id, "User.Read")

# množiny identifikátorů pro filtry v externích systémech
await ctx.Services.RBACService.LookupItems(ctx, subject_id, "User.Read")
await ctx.Services.RBACService.LookupSubjects(ctx, item_id, "User.Read")
```

### Fail closed

Neznámý subjekt, neznámý objekt, neznámá operace i chybějící oprávnění vedou
k zamítnutí. Chybějící `subject_id` u autorizačního rozhodnutí je validační
chyba, nikdy kladné rozhodnutí.

### Integrita rolí

`roles.item_id`, `roles.subject_id` i `roles.roletype_id` jsou `NOT NULL` a mají
cizí klíč. Databáze sama odmítne roli, která ukazuje na neexistující objekt,
subjekt nebo typ role, takže osiřelý autorizační záznam nemůže vzniknout.

Dřívější verze `subject_id` cizí klíč neměl, protože `uoishelpers`
`prepareSelect` staví join bez `ON` klauzule a dva cizí klíče do `items` by ho
udělaly nejednoznačným. Ten filtr je nahrazen vlastní implementací
(`implementations/python/src/DBDefinitions/filters.py`), která joinuje přes `primaryjoin` relationship,
takže nejednoznačnost nevadí a integrita může být v databázi.

### Materializovaná cesta

`path` je odvozená data. `ItemService.Create` ji vždy přepočítá a dodanou
hodnotu ignoruje. `ItemService.Update` odmítne změnu `parent_id` i `path`;
přesun musí jít přes `ItemService.Move`, který hlídá cykly a přepisuje cesty
potomků.

## Vrstvy

```text
GraphQL resolver        (jiný kontejner federace)
  ↓ HTTP
ApiDefinitions          implementations/python/src/ApiDefinitions
  ↓
Service                 implementations/python/src/ServiceDefinitions
  ↓
Dataloader              implementations/python/src/Dataloaders
  ↓
DBDefinitions           implementations/python/src/DBDefinitions
```

GraphQL vrstva nesahá na loadery ani na DB modely, volá pouze service. Core běží
jako samostatná HTTP služba, takže ji kontejnery federace volají po síti.

## HTTP API

```bash
uvicorn src.ApiDefinitions.app:app --host 0.0.0.0 --port 8000
```

Konfigurace z prostředí: `CONNECTION_STRING` (nebo `POSTGRES_*`), `DB_MAKE_DROP`,
`DB_MAKE_UP`, `DB_SEED`.

Nejdůležitější endpointy:

```text
GET  /health
GET  /items/{id}/operations                      operace i s rolemi, které je udělují
GET  /items/{id}/operations/{operation}          je operace udělena? ?scope=direct|ancestors|containers
GET  /items/{id}/subjects/{sid}/operations       co smí subjekt na itemu, ?scope=
POST /authorize                                  mnoho itemů, jedna operace
POST /items/{id}/authorize                       jeden item, mnoho dvojic subject+operation
GET  /items/{id}/subjects                        kdo má na itemu roli, s operacemi
GET  /subjects/{id}/items                        na kterých itemech má subjekt roli
GET  /items/{id}/subjects/{sid}/operations       co může subjekt provést na itemu
GET  /lookup/items                               identifikátory itemů pro subjekt a operaci
GET  /lookup/subjects                            identifikátory subjektů pro item a operaci
GET  /subjects/{id}/items/page                   stránkované itemy subjektu
GET  /items/{id}/subjects/page                   stránkované subjekty itemu
GET  /items/{id}/subjects/{sid}/explain          všechny cesty, které oprávnění udělují
GET  /items/{id}/roles
GET  /containers/{id}/members
POST /roles
POST /operations
POST /roletypes/{id}/operations
```

Kompletní seznam je v OpenAPI na `/docs`.

### Administrační endpointy

Endpointy, které mění autorizační data, jsou oddělené pod prefixem `/admin` a
chráněné hlavičkou `X-Admin-Key`:

```text
POST   /admin/itemtypes
POST   /admin/items
POST   /admin/links
POST   /admin/roletypes
POST   /admin/operations
POST   /admin/roles
POST   /admin/roletypes/{id}/operations
DELETE /admin/roletypes/{id}/operations/{name}
POST   /admin/items/{id}/move
DELETE /admin/items/{id}
PATCH  /admin/links/{id}
DELETE /admin/links/{id}
DELETE /admin/roles/{id}
PATCH  /admin/roles/{id}
```

`DELETE /admin/items/{id}` odmítne smazání, pokud má objekt potomky, role nebo
odkazy. `POST /admin/items/{id}/move` odmítne cyklus a přepíše cesty potomků
v jedné transakci.

Klíč se nastavuje proměnnou `ADMIN_API_KEY`. Když proměnná není nastavená,
admin router se **vůbec nemountuje** — nasazení bez klíče tedy selže bezpečně
místo aby vystavilo zápis.

Mechanismus je záměrně jednoduchý a vyměnitelný: není to poskytovatel identity
a nenahrazuje ho. Předpoklady pro bezpečný provoz:

- služba běží v důvěryhodné síti, transportní bezpečnost je věc nasazení,
- admin klíč se distribuuje mimo pásmo a rotuje se redeployem,
- výsledky autorizačních dotazů prozrazují organizační strukturu, takže i
  dotazovací endpointy musí být na síťové úrovni omezené na důvěryhodné klienty,
- služba neověřuje identitu koncového uživatele; `subject_id` dodává volající.
  Kdo potřebuje ověřenou identitu, postaví před službu identity-aware proxy.

## Externí autorizační služba

Aplikaci lze použít jako autorizační službu pro jiné aplikace. Jsou dva tvary
dotazu, podle toho, co aplikace zrovna potřebuje.

### Mnoho itemů, jedna operace

Když aplikace vykresluje seznam a ptá se „co z toho smím", pošle seznam itemů:

```http
POST /authorize
{
  "operation": "User.Read",
  "item_ids": ["...", "..."],
  "scope": "ancestors",
  "subject_id": "...",
  "explain": false
}
```

```json
{
  "operation": "User.Read",
  "scope": "ancestors",
  "allowed": ["id1"],
  "denied": ["id2"],
  "grants": []
}
```

Naměřeno na 50 itemech: 50 samostatných kontrol = 197 ms, jeden dávkový dotaz
= 14 ms.

### Jeden item, mnoho dvojic subject + operation

Když aplikace vykresluje jeden záznam a ptá se „smí to A číst, smí to B
schválit", pošle dvojice:

```http
POST /items/{item_id}/authorize
{
  "queries": [
    {"subject_id": "...", "operation": "Invoice.Read"},
    {"subject_id": "...", "operation": "Invoice.Approve"}
  ],
  "scope": "direct",
  "explain": false
}
```

```json
{
  "item_id": "...",
  "scope": "direct",
  "decisions": [
    {"subject_id": "...", "operation": "Invoice.Read", "allowed": true, "grants": []},
    {"subject_id": "...", "operation": "Invoice.Approve", "allowed": false, "grants": []}
  ]
}
```

Všechny dvojice se rozhodnou **jedním dotazem**, takže cena nezávisí na jejich
počtu. `explain=true` přidá ke každému kladnému rozhodnutí role, které ho
udělily.

### Tři směry dotazu

Stejná data jdou číst ze tří stran. Každý směr má vlastní endpoint a vlastní
tvar odpovědi, protože odpovídá na jinou otázku.

**Kdo má na itemu roli** — `GET /items/{id}/subjects`

```json
{
  "item_id": "...",
  "scope": "direct",
  "subjects": [
    {"subject_id": "...", "operations": ["Doc.Read"]},
    {"subject_id": "...", "operations": ["Doc.Approve"]}
  ]
}
```

`subject_type_id` zúží výsledek na jeden typ subjektu (jen uživatelé, jen
skupiny).

**Na kterých itemech má subjekt roli** — `GET /subjects/{id}/items`

```json
{
  "subject_id": "...",
  "scope": "direct",
  "items": [
    {"item_id": "...", "operations": ["Doc.Read"]}
  ]
}
```

`item_type_id` zúží výsledek na jeden typ itemu. Se `scope=ancestors` obsahuje
i potomky každého itemu, na kterém subjekt roli má — role na rodiči platí i pro
děti.

**Co může subjekt provést na itemu** — `GET /items/{id}/subjects/{sid}/operations`

```json
{
  "item_id": "...",
  "subject_id": "...",
  "scope": "direct",
  "operations": ["Doc.Read"]
}
```

Orientace je vždy `subject -> operation -> item`: subjekt je aktér, item je
objekt, na kterém se jedná. Název endpointu je historický a čte se pozpátku;
význam je stejný jako u `GET /items/{id}/subjects/{sid}/operations`.

### Klientská knihovna

Pro integraci je k dispozici tenký klient `implementations/python/src/AuthzClient`:

```python
from src.AuthzClient import AuthzClient, PairQuery

async with AuthzClient("http://core:8000") as authz:
    # jedna kontrola
    if await authz.can(subject_id, "User.Read", item_id, scope="ancestors"):
        ...

    # mnoho itemů, jedna operace
    allowed = await authz.filter_allowed(subject_id, "User.Read", item_ids)

    # jeden item, mnoho dvojic
    result = await authz.authorize_pairs(item_id, [
        (subject_a, "Invoice.Read"),
        (subject_b, "Invoice.Approve"),
    ])
    for decision in result.decisions:
        print(decision.subject_id, decision.operation, decision.allowed)

    # s odůvodněním
    decision = await authz.explain(subject_id, "User.Read", item_id)
```

## Použití jako autorizační služba pro existující aplikaci

Tato část popisuje postup, jak existující aplikaci napojit na Core tak, aby
autorizace jejích záznamů šla přes Core a aplikace si nevedla vlastní tabulku
oprávnění.

Princip: **každý záznam aplikace, který má být chráněný, dostane protějšek
v `items`**. Core o záznamu nic neví, zná jen jeho identitu a role na ní. Co
záznam znamená, zůstává v aplikaci.

### Minimální scénář

Nejmenší funkční integrace má osm kroků. Následující skript je celý scénář
proti běžícímu stacku a je spustitelný tak, jak je:

```python
"""Minimální integrace: uživatel, dokument, operace, role, rozhodnutí."""
import json
import urllib.request

BASE = "http://localhost:8000"
ADMIN = {"X-Admin-Key": "<ADMIN_API_KEY>", "Content-Type": "application/json"}


def call(method, path, payload=None, headers=ADMIN):
    data = json.dumps(payload).encode() if payload is not None else None
    request = urllib.request.Request(BASE + path, data=data, method=method, headers=headers)
    with urllib.request.urlopen(request) as response:
        body = response.read().decode()
        return json.loads(body) if body else None


# 1. Registrace uživatele jako itemu.
user_type = call("POST", "/admin/itemtypes", {"name": "user"})
user = call("POST", "/admin/items", {"type_id": user_type["id"]})

# 2. Registrace chráněného objektu.
doc_type = call("POST", "/admin/itemtypes", {"name": "document"})
document = call("POST", "/admin/items", {"type_id": doc_type["id"]})

# 3. Definice operace.
call("POST", "/admin/operations", {"name": "Document.Read"})

# 4. Definice typu role.
role_type = call("POST", "/admin/roletypes", {"name": "reader"})

# 5. Přiřazení operace typu role.
call("POST", f"/admin/roletypes/{role_type['id']}/operations",
     {"operation_name": "Document.Read"})

# 6. Přidělení role subjektu na objektu.
role = call("POST", "/admin/roles", {
    "item_id": document["id"],
    "roletype_id": role_type["id"],
    "subject_id": user["id"],
})

# 7. Vyhodnocení oprávnění.
decision = call("POST", "/authorize", {
    "operation": "Document.Read",
    "item_ids": [document["id"]],
    "subject_id": user["id"],
}, headers={"Content-Type": "application/json"})
assert decision["allowed"] == [document["id"]], decision

# 8. Odebrání oprávnění.
call("DELETE", f"/admin/roles/{role['id']}")

after = call("POST", "/authorize", {
    "operation": "Document.Read",
    "item_ids": [document["id"]],
    "subject_id": user["id"],
}, headers={"Content-Type": "application/json"})
assert after["denied"] == [document["id"]], after
```

Kroky 1–6 jsou zápis přes administrační API (`X-Admin-Key`). Krok 7 je jediné
volání, které dělá aplikace za běhu, a nepotřebuje admin klíč. Krok 8 ukazuje,
že odebrání role se projeví v následujícím rozhodnutí.

### Krok 1 — rozhodněte, co je item

Item je cokoli, na co se ptáte „smí se s tím něco dělat". Typicky:

- záznam, který má vlastníka nebo řešitele (faktura, úkol, dokument),
- kontejner, do kterého záznamy patří (projekt, oddělení, složka),
- typ záznamu, pokud se oprávnění dědí z typu.

Pro každou takovou entitu založte v Core **item type**:

```http
POST /itemtypes
{"name": "invoice"}
```

### Krok 2 — vyřešte identitu záznamu

Core používá UUID. Aplikace často ne. Jsou tři možnosti, v tomto pořadí
vhodnosti.

#### A) Překladová tabulka (doporučeno)

Aplikace si vede vlastní tabulku, která mapuje její klíč na UUID itemu. Je to
jediné místo, kde se identita překládá, a je plně pod kontrolou aplikace.

```sql
CREATE TABLE item_identity (
    source_table TEXT NOT NULL,   -- 'invoice', 'order', ...
    source_pk    TEXT NOT NULL,   -- původní klíč, převedený na text
    item_id      TEXT NOT NULL,   -- UUID itemu v Core
    PRIMARY KEY (source_table, source_pk),
    UNIQUE (item_id)
);
```

Překlad při prvním použití:

```python
async def resolve(session, source_table: str, source_pk) -> uuid.UUID:
    row = await session.execute(text(
        "SELECT item_id FROM item_identity WHERE source_table=:t AND source_pk=:p"
    ), {"t": source_table, "p": str(source_pk)})
    found = row.first()
    if found:
        return uuid.UUID(found[0])

    new_id = uuid.uuid4()
    await session.execute(text(
        "INSERT INTO item_identity (source_table, source_pk, item_id) VALUES (:t,:p,:i)"
    ), {"t": source_table, "p": str(source_pk), "i": str(new_id)})
    await authz.create_item(new_id, type_id=invoice_type_id)
    return new_id
```

Výhody: klíč může být cokoli (int, string, složený), překlad je idempotentní,
lze jej kdykoli auditovat a při změně schématu aplikace se nic nerozbije.

Ověřeno: `invoice:42` a `invoice:43` dostanou různá UUID, opakované volání
vrátí totéž, `order:42` je jiný item než `invoice:42`.

#### B) Deterministické odvození (UUIDv5)

Když aplikace nechce další tabulku a klíč je stabilní, lze UUID odvodit:

```python
import uuid

NAMESPACE = uuid.UUID("6f9619ff-8b86-d011-b42d-00c04fc964ff")  # vaše konstanta

def item_id(source_table: str, source_pk) -> uuid.UUID:
    return uuid.uuid5(NAMESPACE, f"{source_table}:{source_pk}")
```

Stejný vstup vždy vrátí stejné UUID, takže se nic neukládá. Pozor na dvě věci:

- **klíč se nesmí změnit** — změna klíče znamená jiný item a ztrátu rolí,
- namespace je součástí kontraktu, nikdy jej neměňte.

Pro složené klíče je potřeba je nejdřív serializovat deterministicky, např.
`f"{source_table}:{year}|{number}"`.

#### C) Vlastní UUID v aplikaci (nejlepší, pokud to jde)

Nová aplikace může rovnou generovat UUID a používat je jako primární klíč.
Odpadá překlad i odvozování.

### Krok 3 — založte itemy

Item lze založit s vlastním `id`, takže UUID z překladové tabulky nebo
z UUIDv5 se použije přímo:

```http
POST /items
{"id": "e41e0086-ab48-4ed9-acd7-8d3e35a7fb4e", "type_id": "<invoice type id>"}
```

Když `id` chybí, Core vygeneruje nové. `path` se dopočítá z `parent_id`.

### Krok 4 — namapujte vztahy

Vztahy mezi záznamy se modelují dvěma způsoby:

| Vztah v aplikaci | V Core |
|---|---|
| záznam patří do kontejneru | `POST /links` s `container_id` = kontejner, `item_id` = záznam |
| záznam je podřízený záznamu | `POST /items` s `parent_id` = rodič |

Rozdíl je v tom, co chcete dědit. `parent_id` vytváří strom, ze kterého se
oprávnění dědí přes `scope=ancestors`. `links` vytváří vazbu kontejner / obsah,
která se do oprávnění promítne jen přes `scope=containers`.

### Krok 5 — zaveďte operace

Operace je to, co aplikace kontroluje. Pojmenujte je podle sebe, Core jim
nerozumí:

```http
POST /operations            {"name": "Invoice.Read"}
POST /operations            {"name": "Invoice.Update"}
POST /operations            {"name": "Invoice.Approve"}
```

Pak je přiřaďte typům rolí:

```http
POST /roletypes             {"name": "invoice-owner"}
POST /roletypes/{id}/operations   {"operation_name": "Invoice.Read"}
```

### Krok 6 — přidělte role

Role říká „tento item má tento typ role vůči tomuto subjektu":

```http
POST /roles
{
  "item_id": "<uuid itemu>",
  "roletype_id": "<uuid typu role>",
  "subject_id": "<uuid uživatele>"
}
```

`subject_id` je UUID uživatele. Když aplikace uživatele v Core nemá, použijte
překladovou tabulku i pro ně (viz krok 2).

### Krok 7 — volejte rozhodnutí

V aplikaci nahraďte vlastní kontrolu voláním Core:

```python
from src.AuthzClient import AuthzClient

async with AuthzClient("http://core:8000") as authz:
    if not await authz.can(user_id, "Invoice.Approve", invoice_item_id, scope="ancestors"):
        raise PermissionError("Invoice.Approve")
```

Pro seznamy volejte dávku, ne N requestů:

```python
allowed = await authz.filter_allowed(user_id, "Invoice.Read", item_ids)
visible = [row for row in rows if row.item_id in allowed]
```

Když naopak řešíte jeden záznam a více otázek najednou („smí to A číst, smí to
B schválit"), použijte dvojice:

```python
result = await authz.authorize_pairs(invoice_item_id, [
    (user_a, "Invoice.Read"),
    (user_b, "Invoice.Approve"),
])
for decision in result.decisions:
    if not decision.allowed:
        ...
```

### Volba scope

| Scope | Kdy jej použít |
|---|---|
| `direct` | oprávnění platí jen pro konkrétní záznam |
| `ancestors` | záznam dědí oprávnění z nadřízených záznamů (projekt → úkol) |
| `containers` | záznam dědí i z kontejnerů, do kterých je vložen |

Začněte s `direct`. `ancestors` a `containers` přidávejte, až když aplikace
skutečně potřebuje dědění — každý scope rozšiřuje množinu povolených, takže
zvyšuje riziko, že někdo projde, kudy nemá.

### Co zůstává v aplikaci

Core **není** úložiště záznamů ani uživatelů. Zůstává v aplikaci:

- vlastní data záznamů,
- uživatelé a jejich přihlášení,
- rozhodnutí, co která operace znamená,
- cache rozhodnutí (viz níže).

Core drží jen identity itemů, strom, vazby, role a operace.

### Cache rozhodnutí

Klient záměrně necachuje. Rozhodnutí závisí na čase, protože role mají
`startdate` a `enddate`, takže dobu platnosti zná jen volající aplikace.
Doporučení: krátká TTL v sekundách na klíč
`(subject_id, operation, item_id, scope)`. Po přidělení nebo odebrání role
cache v aplikaci zneplatněte.

### Kontrolní seznam integrace

```text
[ ] item type pro každou chráněnou entitu
[ ] vyřešená identita (překladová tabulka / UUIDv5 / vlastní UUID)
[ ] itemy založené s vlastním id
[ ] vztahy namapované na parent_id nebo links
[ ] operace pojmenované podle aplikace
[ ] typy rolí s přiřazenými operacemi
[ ] role přidělené na itemy
[ ] volání /authorize nebo AuthzClient v aplikaci
[ ] zvolený scope a zdůvodněný
[ ] TTL cache a její invalidace
```

### Oddělení autentizace a autorizace

Služba je **PDP** (Policy Decision Point): odpovídá na otázku „smí". Aplikace je
**PEP** (Policy Enforcement Point): rozhodnutí vynucuje. Služba neověřuje
identitu, tu dodává volající jako `subject_id`.

Z toho plyne zásadní pravidlo: **autorizační vrstvu nelze obejít**. Když aplikace
nabízí REST, GraphQL i OData nad stejnými daty, musí všech cestami projít stejná
kontrola. Jinak stačí použít jiný protokol a oprávnění se vyhnout.

### Odkud bere aplikace subject_id

`subject_id` **musí pocházet z ověřené identity volající aplikace**, nikdy
z požadavku koncového uživatele. Služba ho neověřuje a neimplementuje identity
provider; kdyby ho přebírala z těla požadavku tak, jak přišlo, mohl by si kdokoli
říct o cizí oprávnění.

```python
# správně: identita z ověřeného tokenu nebo session
subject_id = request.state.verified_user.id

# špatně: identita z parametru požadavku
subject_id = request.query_params["subject_id"]   # NIKDY
```

Když aplikace ověřenou identitu nemá, musí ji získat dřív, než zavolá Core —
typicky z ověřeného JWT, session nebo z identity-aware proxy před aplikací.

### Fail closed

Volající aplikace musí **selhat zavřeně**. Nedostupné API, chyba, timeout i
neplatná odpověď znamenají „není povoleno":

```python
async def is_allowed(subject_id, operation, item_id) -> bool:
    try:
        return await authz.can(subject_id, operation, item_id, scope="ancestors")
    except AuthzError:
        # Rozhodnutí neznáme. Odmítnout, nikdy nepovolit.
        return False
```

Opačné chování (`except: return True`) je nejčastější chyba integrace: při
výpadku autorizační služby se celá aplikace otevře.

### Příklad: REST

```python
@app.get("/invoices/{invoice_id}")
async def read_invoice(invoice_id: int, user=Depends(current_user)):
    item_id = await resolve_item_id("invoice", invoice_id)
    if not await authz.can(user.id, "Invoice.Read", item_id, scope="ancestors"):
        raise HTTPException(403)
    return await load_invoice(invoice_id)
```

### Příklad: GraphQL

```python
@strawberry.field
async def invoice(self, info, id: int) -> Invoice:
    item_id = await resolve_item_id("invoice", id)
    if not await authz.can(info.context.user.id, "Invoice.Read", item_id, scope="ancestors"):
        raise PermissionError("Invoice.Read")
    return await load_invoice(id)
```

### Příklad: OData

OData nemá místo, kam vložit kontrolu před dotazem, takže se filtruje seznam:

```python
allowed = await authz.lookup_items(user.id, "Invoice.Read", scope="ancestors")
query = query.where(Invoice.item_id.in_(allowed))
```

Tohle je přesně případ, pro který existuje `LookupItems`: vrátí identifikátory,
které se vloží do `WHERE`, takže databáze vrátí jen povolené řádky.

### Dávkové kontroly

Pro seznamy se nikdy nevolá kontrola per řádek:

```python
allowed = await authz.filter_allowed(user.id, "Invoice.Read", item_ids)
visible = [row for row in rows if row.item_id in allowed]
```

### Hledání vykonavatelů

Pro „kdo to má schválit" slouží `LookupSubjects`:

```python
approvers = await authz.lookup_subjects(invoice_item_id, "Invoice.Approve", scope="ancestors")
```

## Cizí domény

Core je samostatná GraphQL doména s vlastní databází. Doména, která patří jinam,
používá `ForeignBaseDBModel`:

- vlastní metadata, takže `create_all` core schématu na ni nesáhne
- `id` je prosté UUID bez FK na `items`
- není podtřída `ItemModel`, takže nemá `roles` ani `links`
- spojení s Core vzniká až v GraphQL vrstvě kompozicí nad externím `ItemGQLModel`

`Domain_UG` je ukázka takové domény (`UserModel`, `GroupModel`). Oprávnění se
u ní čtou z Core dotazem `select(RoleModel).where(RoleModel.item_id == user.id)`,
členství je core `LinkModel`.

## Struktura

```text
src/
  DBDefinitions/
    BaseModel.py
    main.py
    runtime.py
    seed.py
    Domain_Core/
      ItemModel.py
      ItemTypeModel.py
      LinkModel.py
      OperationModel.py
      RoleModel.py
      RoleTypeModel.py
      RoleTypeOperationModel.py
    Domain_UG/
      GroupModel.py
      UserModel.py
  Dataloaders/
    __init__.py
  ServiceDefinitions/
    BaseService.py
    ServiceContext.py
    Domain_Core/
      ItemService.py     itemy, typy, strom, linky
      RBACService.py     role, typy rolí, operace, oprávnění
  ApiDefinitions/
    app.py               FastAPI aplikace
    dependencies.py      ServiceContext pro request
    schemas.py           Pydantic modely
    routers/
      items.py
      rbac.py
  AuthzClient/
    client.py            tenký klient pro externí aplikace
tests/
```

## Spuštění

### Nasazení (pilot)

Repozitář obsahuje produkční `Dockerfile` a `docker-compose.yml` s PostgreSQL.
Stack se skládá ze dvou služeb: `auth_core` a `db`. Databáze **nemá
publikovaný port** — je dosažitelná jen ze sítě compose.

```bash
cp .env.example .env      # nahraďte hodnoty označené CHANGE ME
docker compose up -d --build
docker compose ps
curl http://localhost:8000/health
```

`docker-compose.yml` odmítne start bez `POSTGRES_PASSWORD` a `ADMIN_API_KEY`.
Chybějící hodnota je chyba konfigurace, ne důvod k tichému výchozímu heslu.

#### Konfigurace

| Proměnná | Význam | Výchozí |
| --- | --- | --- |
| `POSTGRES_PASSWORD` | heslo databázové role, povinné | — |
| `POSTGRES_USER` | databázová role | `auth_core` |
| `POSTGRES_DB` | jméno databáze | `auth_core` |
| `ADMIN_API_KEY` | klíč administračního API, povinné | — |
| `AUTH_CORE_PORT` | port publikovaný na hostiteli | `8000` |
| `API_REQUEST_TIMEOUT` | limit jednoho requestu v sekundách | `30` |
| `DB_MAKE_UP` | vytvořit chybějící schéma | `True` |
| `DB_MAKE_DROP` | zahodit schéma při startu | `False` |
| `DB_SEED` | vložit ukázková data | `False` |
| `DB_CHECK_PATHS` | ověřit integritu stromu při startu | `True` |

Produkční konfigurace nikdy nezahazuje databázi a nikdy nevkládá demonstrační
data. `DB_MAKE_DROP=True` a `DB_SEED=True` jsou určeny pouze pro vývoj.

#### Integrita stromu při startu

Při startu služba ověří, že materializovaná cesta každého objektu odpovídá
`parent_id`. Pokud ne, **služba se odmítne spustit**:

```text
src.DBDefinitions.runtime.TopologyError: 1 item(s) have an inconsistent
materialized path: ddbfaca2-...
ERROR:    Application startup failed. Exiting.
```

Je to záměr. Autorizační dotazy čtou `path`; nekonzistentní cesta by způsobila,
že dopředné a reverzní hledání odpovídají různě. Služba, která by v takovém
stavu odpovídala, by vydávala oprávnění z poškozené topologie.

Oprava je vědomý administrátorský krok, ne automatika při startu:

```bash
docker compose exec -T auth_core python -c "
import asyncio
from src.DBDefinitions import startEngine, ComposeConnectionString
from src.Dataloaders import LoaderMap
from src.ServiceDefinitions import ServiceContext
from src.ServiceDefinitions.Domain_Core.ItemService import ItemService

async def main():
    maker = await startEngine(ComposeConnectionString(), makeDrop=False, makeUp=False)
    async with maker() as session:
        ctx = ServiceContext(loaders=LoaderMap(session), session=session)
        print(await ItemService.CheckPaths(ctx))
        print(await ItemService.RepairPaths(ctx))
        await session.commit()
    await maker.kw['bind'].dispose()

asyncio.run(main())
"
docker compose restart auth_core
```

#### Healthcheck

`GET /health` vrací `200` jen tehdy, když je databáze skutečně dotázaná
(`SELECT 1`), ne jen když je proces naživu. Nedostupná databáze znamená `503`,
takže orchestrátor přestane posílat provoz.

```json
{"status": "ok", "database": true}
```

#### Záloha a obnova

Data jsou v pojmenovaném volume `auth_core_auth_core_data`. `docker compose down`
volume zachová, `docker compose down -v` ho smaže.

Záloha:

```bash
docker compose exec -T db pg_dump -U auth_core -Fc auth_core > auth_core.dump
```

Obnova do běžícího stacku:

```bash
docker compose stop auth_core
docker compose exec -T db pg_restore -U auth_core -d auth_core --clean --if-exists < auth_core.dump
docker compose start auth_core
```

Po obnově zkontrolujte integritu stromu (viz výše). Zálohu pořizujte mimo
transakci zápisu; `pg_dump` vytváří konzistentní snímek sám.

#### Omezení provozu

- Služba je **neveřejná infrastrukturní služba**. Dotazovací API nemá
  autentizaci uživatele a odhaluje organizační strukturu, takže musí být
  dostupné jen důvěryhodným klientům na síťové úrovni.
- `subject_id` musí pocházet z **ověřené identity** volající aplikace. Služba
  ho neověřuje; neimplementuje identity provider.
- Volající aplikace musí **selhat zavřeně**: chyba, timeout i nedostupné API
  znamenají „není povoleno“, nikdy „povoleno“.
- Jeden autorizační batch je omezen na `MAX_BATCH_SIZE` (1000) položek. Kdo
  potřebuje více, pošle více dávek.
- Jeden request je omezen `API_REQUEST_TIMEOUT`; překročení vrací `504`.

### Závislosti

```bash
pip install -r requirements.txt
pip install -r requirements-dev.txt
```

`requirements-dev.txt` obsahuje `pytest`, `pytest-asyncio`, `aiosqlite` a
`hypothesis`. Testy běží na SQLite v paměti, takže nepotřebují Postgres.

### Testy

Testy Python implementace žijí v `implementations/python/tests`. Spouštějí se
odtud:

```bash
cd implementations/python
python -m pytest
```

Celá sada, včetně property-based testů:

```bash
python -m pytest -q
```

Jen regresní testy pro konkrétní verzi:

```bash
python -m pytest tests/test_regressions_v05.py -q
```

Parita s referenčním algoritmem:

```bash
python -m pytest tests/test_reference_parity.py tests/test_property_parity.py -q
```

### Akceptační testy nad PostgreSQL

SQLite ve výchozím nastavení nevynucuje cizí klíče, takže se jím nedá ověřit
referenční integrita ani chování pod souběhem. Akceptační sada proto běží nad
skutečným PostgreSQL a je součástí repozitáře:

```bash
docker compose up -d db
docker compose exec -T db createdb -U auth_core auth_core_test

AUTH_CORE_TEST_POSTGRES='postgresql+asyncpg://auth_core:<heslo>@localhost:5432/auth_core_test' \
  python -m pytest tests/test_postgres_acceptance.py -v
```

Bez proměnné `AUTH_CORE_TEST_POSTGRES` se sada přeskočí, takže běžné `pytest`
nepotřebuje server. Databáze z proměnné se pro každý test zahodí a znovu
vytvoří — nikdy ji nesměrujte na data, o která nechcete přijít.

Sada ověřuje přímo akceptační kritéria pilotu: přímá a zděděná oprávnění,
odvození přes `Link`, zákaz více přechodů, časovou platnost rolí i vztahů,
odebrání oprávnění, přesun objektů, shodu `Authorize`/`LookupItems`/
`LookupSubjects`/`Explain`, dávkovou autorizaci, ochranu admin API a
referenční integritu.

### Benchmarky

```bash
python -m tests.benchmarks
```

Vypíše dobu, počet SQL dotazů, počet vstupů a výstupů pro každou autorizační
operaci a každý scope.

### CLI nad DB entitami

```bash
python -m src.DBDefinitions.main ItemType list '{}'
```

### Struktura testů

```text
tests/
  conftest.py                    fixtures, admin klíč pro testy
  reference/authz_reference.py   nezávislý referenční algoritmus (oracle)
  benchmarks.py                  reprodukovatelné benchmarky
  test_regressions_v05.py        regresní testy pro v05
  test_regressions_v04.py        regresní testy pro v04
  test_regressions.py            regresní testy pro v03
  test_reference_parity.py       parita produkce s referencí
  test_property_parity.py        property-based parita (Hypothesis)
  test_tree_integrity.py         integrita stromu
  test_lifecycle_api.py          životní cyklus přes HTTP
  test_lookups_api.py            lookupy, stránkování, explain
  test_admin_security.py         ochrana admin API
  test_api.py                    základní API
  test_authorize.py              dávková autorizace
  test_authorize_pairs.py        dvojice subject+operation
  test_authz_client.py           klientská knihovna
  test_permission_scopes.py      tři scopes
  test_permission_directions.py  tři směry dotazu
  test_services.py               service vrstva
  test_dbdefinitions.py          modely
  test_cli.py                    CLI
  test_runtime.py                runtime, startovní kontrola stromu
  test_postgres_acceptance.py    akceptační testy nad PostgreSQL
```

Podrobnosti k DB vrstvě, CLI, service vrstvě a konvencím modelů jsou v
[implementations/python/src/DBDefinitions/README.md](implementations/python/src/DBDefinitions/README.md).