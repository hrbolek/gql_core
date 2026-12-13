# IMPLEMENTATION_PLAN – auth_core, cílová architektura

Stav k 2026-12-13, release candidate pro první pilotní nasazení. Projekt nebyl
nasazen, zpětná kompatibilita není požadována. Tento dokument popisuje výslednou
architekturu, ne historii změn.

## 1. Datový model

| Entita | Tabulka | Význam |
|---|---|---|
| `ItemModel` | `items` | objekt autorizace, uzel stromu |
| `ItemTypeModel` | `item_types` | typ objektu, joined-table podtřída `items` |
| `RoleModel` | `roles` | přiřazení typu role subjektu na objekt |
| `RoleTypeModel` | `role_types` | typ role, nese operace |
| `RoleTypeOperationModel` | `role_type_operations` | operace typu role |
| `OperationModel` | `operations` | scope, `name` je primární klíč |
| `LinkModel` | `links` | vazba kontejner / obsah |

### Integrita

Všechny tři identifikátory v `roles` jsou `NOT NULL` a mají cizí klíč:

```text
roles.item_id      -> items.id        NOT NULL
roles.subject_id   -> items.id        NOT NULL
roles.roletype_id  -> role_types.id   NOT NULL
```

Ověřeno na PostgreSQL: vložení role s neexistujícím subjektem skončí
`IntegrityError`. Osiřelý autorizační záznam tedy nemůže vzniknout.

**Zdůvodnění změny:** dřívější verze `subject_id` cizí klíč neměla, protože
`uoishelpers.dataloaders.prepareSelect` staví join bez `ON` klauzule a dva cizí
klíče do `items` by ho udělaly nejednoznačným. Filtr je nahrazen vlastní
implementací (`src/DBDefinitions/filters.py`), která joinuje přes `primaryjoin`
relationship. Integrita se tak přesouvá z aplikační kontroly do databáze, což je
priorita 2 (integrita datového modelu) před pohodlím knihovny.

### Indexy

```text
items:                parent_id, type_id, path
links:                item_id, container_id, (item_id, container_id), (container_id, item_id)
roles:                item_id, subject_id, roletype_id, (item_id, roletype_id), (subject_id, item_id)
role_type_operations: (role_type_id, operation_name) PK, operation_name
```

## 2. Autorizační sémantika

Jedna logická množina:

```text
EffectivePermissions(subject_id, item_id, operation_name)
```

Není materializovaná. Všechny metody jsou dotazy nad ní a procházejí jedním
místem (`RBACService._EffectiveRows`).

### Rozsahy

| Scope | Cesty |
|---|---|
| `DIRECT` | `item` |
| `ANCESTORS` | `item -> ancestors` |
| `CONTAINERS` | `item -> ancestors`, `item -> container -> ancestors` |

### Omezení tranzitivity

- přes `Link` maximálně jednou,
- `Link` jen pro původní objekt, ne pro jeho předky,
- kontejner se nenásleduje do dalšího kontejneru,
- oprávnění přes `Link` se nepřenáší na potomky člena,
- žádné odvozování z typu na instanci,
- žádné dědění rolí skupiny na členy.

### Nezávislost rolí a členství

Expirovaný `Link` odebere cestu, roli nemění.

## 3. Service vrstva

### `ItemService`

```text
Create, Update, InsertEntity, UpdateEntity, Delete, DeleteEntity
Move, DeleteSafely
SetLinkValidity, DeleteLink
Children, Subtypes, ItemsOfType
MembersOf, ContainersOf, ValidMembersOf
AncestorIds, AncestorIdsOfContainers
CheckPaths, RepairPaths
```

`Create` vždy přepočítá `path`. `Update` odmítne změnu `parent_id` a `path`.
`InsertEntity`, `UpdateEntity`, `DeleteEntity` a `Delete` jdou přes `Create`,
`Update` a `DeleteSafely`, takže integritu stromu nelze obejít.

### `RBACService`

Zápis:

```text
CreateRole, CreateRoleType, CreateOperation, EnsureOperation
AssignOperation, UnassignOperation
RevokeRole, SetRoleValidity
```

Čtení:

```text
OperationByName, AllOperations, AssignmentsOf, OperationNamesOf
RolesOnItem, RolesOfSubject, RolesWithOperations
```

Autorizace:

```text
Authorize, AuthorizeMany, AuthorizePairs     rozhodnutí pro konkrétní subjekt
IsGranted                                    vyhledávací dotaz, subjekt volitelný
OperationsForItem                            co je uděleno na itemu, s rolemi
OperationsForSubjectOnItem                   co smí subjekt na itemu
SubjectsOnItem, ItemsOfSubject               dva směry hledání
LookupItems, LookupSubjects                  množiny identifikátorů
ItemsOfSubjectPage, SubjectsOnItemPage       stránkování
Explain                                      všechny cesty rozhodnutí
```

**Odstraněno:** `OperationsOfItemOnSubject` (obrácený název, duplikát),
`OperationsDirect`, `OperationsWithAncestors`, `OperationsWithContainers`,
`HasOperationDirect`, `HasOperationWithAncestors`, `HasOperationWithContainers`
(všechny jen obaly jedné metody), `_PathOf` (nepoužívaná).

**Přejmenováno:** `HasOperation` → `IsGranted`, aby bylo zřejmé, že jde o
vyhledávací dotaz, ne o rozhodnutí.

## 4. HTTP API

### Dotazy

```text
GET  /health
GET  /itemtypes, /itemtypes/{id}, /itemtypes/{id}/subtypes, /itemtypes/{id}/items
GET  /items/{id}, /items/{id}/children, /items/{id}/containers
GET  /containers/{id}/members
GET  /roletypes, /roletypes/{id}/operations
GET  /operations, /operations/{name}
GET  /items/{id}/roles, /subjects/{id}/roles
GET  /items/{id}/operations                      co je uděleno, s rolemi
GET  /items/{id}/operations/{operation}          je uděleno? ?scope=
GET  /items/{id}/subjects/{sid}/operations       co smí subjekt
GET  /items/{id}/subjects, /subjects/{id}/items  dva směry
GET  /items/{id}/subjects/page, /subjects/{id}/items/page
GET  /lookup/items, /lookup/subjects
GET  /items/{id}/subjects/{sid}/explain
POST /authorize                                  mnoho itemů, jedna operace
POST /items/{id}/authorize                       jeden item, mnoho dvojic
```

### Administrace (`/admin`, hlavička `X-Admin-Key`)

```text
POST   /admin/itemtypes, /admin/items, /admin/links
POST   /admin/roletypes, /admin/operations, /admin/roles
POST   /admin/roletypes/{id}/operations
POST   /admin/items/{id}/move
PATCH  /admin/links/{id}, /admin/roles/{id}
DELETE /admin/links/{id}, /admin/roles/{id}
DELETE /admin/roletypes/{id}/operations/{name}
DELETE /admin/items/{id}
```

Bez `ADMIN_API_KEY` se admin router nemountuje.

### Chybové stavy

`ServiceExceptionWithCode` se mapuje na HTTP v `app.py`:

```text
404  reference_not_found, operation_not_found, role_not_found, role_type_operation_not_found
409  operation_duplicate, role_type_operation_duplicate, tree_*, item_has_*, item_is_*
422  reference_missing, subject_required, permission_scope_unknown, *_invalid_window
```

## 5. Klientská knihovna

```text
authorize, can, explain, filter_allowed, authorize_pairs
lookup_items, lookup_subjects, explain_paths
items_of_subject, subjects_on_item, operations_for_subject_on_item
items_of_subject_page, subjects_on_item_page
permissions
```

`authorize` vyžaduje `subject_id`; chybějící subjekt vyhodí `AuthzError` před
odesláním requestu.

## 5b. Nasazení

```text
Dockerfile              produkční image, neprivilegovaný uživatel, tini
docker-compose.yml      auth_core + db (PostgreSQL 17), pojmenovaný volume
.env.example            šablona konfigurace, .env je v .gitignore
```

Provozní pravidla:

* Databáze nemá publikovaný port; je dosažitelná jen ze sítě compose.
* `docker-compose.yml` odmítne start bez `POSTGRES_PASSWORD` a `ADMIN_API_KEY`.
* Produkční konfigurace nikdy nezahazuje databázi ani nevkládá demo data.
* `GET /health` dotazuje databázi (`SELECT 1`); nedostupná databáze → `503`.
* Startovní kontrola `CheckPaths`; nekonzistentní topologie → služba se
  nespustí (`TopologyError`).
* `MAX_BATCH_SIZE` = 1000 položek na dávku, `API_REQUEST_TIMEOUT` = 30 s.

## 6. Testy

| Soubor | Rozsah |
|---|---|
| `tests/reference/authz_reference.py` | nezávislý referenční algoritmus |
| `test_reference_parity.py` | parita produkce s referencí, 36 testů |
| `test_property_parity.py` | property-based parita, 4 × 25 světů |
| `test_regressions*.py` | regresní testy pro každou opravenou chybu |
| `test_tree_integrity.py` | integrita stromu, obejití přes `extraValues` |
| `test_lifecycle_api.py` | životní cyklus přes HTTP |
| `test_lookups_api.py` | lookupy, stránkování, explain |
| `test_admin_security.py` | ochrana admin API |
| `test_permission_scopes.py`, `test_permission_directions.py` | scopes a směry |
| `test_services.py`, `test_dbdefinitions.py`, `test_cli.py`, `test_runtime.py` | vrstvy, CLI, startovní kontrola |
| `test_postgres_acceptance.py` | akceptační testy nad PostgreSQL, 27 testů |

Spuštění: `python -m pytest`. Benchmarky: `python -m tests.benchmarks`.

Akceptační sada nad PostgreSQL se přeskočí, pokud není nastavená
`AUTH_CORE_TEST_POSTGRES`; viz README.

## 7. Akceptační kritéria

| Kritérium | Stav | Důkaz |
|---|---|---|
| Regresní testy procházejí | HOTOVO | 281 passed, 27 skipped |
| Produkce = reference | HOTOVO | `test_reference_parity.py`, `test_property_parity.py` |
| Explain odpovídá rozhodnutí | HOTOVO | `test_fix01_explain_matches_authorize`, `test_explain_is_empty_exactly_when_authorize_denies` |
| Nezávislost na pořadí řádků | HOTOVO | `test_fix01_result_does_not_depend_on_row_order` |
| Integritu stromu nelze obejít | HOTOVO | `test_fix04_*`, `test_extra_values_cannot_move_an_item`, `test_cli_cannot_move_an_item` |
| Žádné osiřelé záznamy | HOTOVO | FK v DB + `test_fix05_*`, `test_delete_is_refused_*` |
| Terminologie konzistentní | HOTOVO | `RoleModel`, endpointy, README, klient |
| Dokumentace odpovídá chování | HOTOVO | README, CHANGELOG, tento plán |

### Kritéria pilotního nasazení (v07)

| Kritérium | Stav | Důkaz |
|---|---|---|
| Lze spustit celý stack | HOTOVO | `docker compose up -d --build`, obě služby healthy |
| Autorizační API rozhoduje správně | HOTOVO | 19/19 akceptačních kontrol proti PostgreSQL |
| Změny oprávnění se projeví | HOTOVO | `test_revocation_takes_effect`, 8krokový scénář |
| Zápisové operace zachovávají integritu | HOTOVO | `test_paths_stay_consistent_through_the_api`, startovní kontrola |
| Integrační testy procházejí | HOTOVO | `test_postgres_acceptance.py`, 27 passed |
| Nasazení a správa zdokumentovány | HOTOVO | README: nasazení, záloha, obnova, integrace |

## 8. Zbývající technický dluh

* Stránkování probíhá v paměti nad deduplikovaným výsledkem.
* `Explain` u `CONTAINER_ANCESTOR` vrací kontejner, ne celou mezicestu.
* Property-based testy běží s 25 příklady.
* Serializace stromu je procesní `asyncio.Lock`; při více replikách by bylo
  potřeba databázové zamčení. Pilot běží jako jedna instance.

## 9. Mimo rozsah

Materializovaná efektivní oprávnění, distribuovaná cache, externí autorizační
engine, nové autorizační modely, identity provider.
