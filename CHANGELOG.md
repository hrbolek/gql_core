# Changelog

## 2026-12-13 – auth_core v07, příprava prvního nasazení

Cílem nebyla nová funkcionalita, ale provozuschopnost. Autorizační sémantika se
nemění.

### Integrita stromu

* **`extraValues` obcházel ochranu stromu.** `IDLoader.update` aplikuje
  `extraValues` přes `setattr` až po zkopírování entity, takže se dostal mimo
  kontroly v `ItemService.Update`. Reprodukováno: `parent_id` se změnil a `path`
  zůstal starý. Opraveno – `ItemService.Update` odmítá `parent_id` i `path`
  v `extraValues`.
* **CLI obcházelo ochranu stromu.** `python -m src.DBDefinitions.main Item update`
  zapisuje řádek přímo. Reprodukováno: přes CLI šlo přesunout objekt a nechat
  všechny cesty pod ním nekonzistentní. Opraveno – `op_create` i `op_update`
  volají stejné pravidlo jako service vrstva.
* Pravidlo je nově na jednom místě: `src/DBDefinitions/Domain_Core/tree.py`
  (`TREE_ATTRIBUTES`, `rejectTreeAttributes`, `TreeAttributeError`). Service
  vrstva i CLI ho sdílejí, místo aby si každá implementovala vlastní.
* **Startovní kontrola topologie.** `DatabaseRuntime.start` volá
  `ItemService.CheckPaths` a při nekonzistenci vyhodí `TopologyError`; služba se
  odmítne spustit. Řízeno `DB_CHECK_PATHS` (výchozí `True`). Ověřeno na
  PostgreSQL: poškozená cesta → `Application startup failed. Exiting.`
* **Selhaný start nezůstane napůl spuštěný.** Dřív zůstal otevřený engine a
  `is_started` hlásilo `True`, takže další `start()` vrátil poškozený runtime
  jako zdravý. Nyní se `start()` při výjimce uklidí přes `stop()`.
* **Serializace operací měnících strom.** `Create`, `Move` a `DeleteSafely`
  drží procesní `asyncio.Lock`. Dvě souběžné operace mohly každá vidět
  konzistentní strom a přesto vytvořit nekonzistentní (přesun pod uzel, který se
  právě maže; dva přesuny tvořící cyklus).

### API

* `RoleCreate.subject_id` je povinný (`uuid.UUID`, ne `| None`). Databázový
  sloupec je `NOT NULL`; chybějící subjekt je nyní validační chyba `422`, ne
  chyba serveru.
* `RBACService.CreateRole` vyžaduje `subject_id` i na service vrstvě.
* `MAX_BATCH_SIZE` (1000) omezuje `AuthorizeRequest.item_ids` i
  `PairsAuthorizeRequest.queries`. Odpověď i práce v paměti rostou se vstupem,
  takže jeden request nesmí být neomezený.
* `API_REQUEST_TIMEOUT` (výchozí 30 s) omezuje jeden request; překročení vrací
  `504` s kódem `request_timeout`.
* `GET /health` databázi skutečně dotazuje (`SELECT 1`), ne jen kontroluje
  runtime. Nedostupná databáze → `503`. Dřív hlásil `ok` i když se služba k
  databázi nedostala.
* Odstraněno použití zastaralé konstanty `HTTP_422_UNPROCESSABLE_ENTITY`.

### Nasazení

* `Dockerfile` – produkční image, kód se kopíruje (nemountuje), neprivilegovaný
  uživatel, `tini`, healthcheck přes `/health`.
* `docker-compose.yml` – `auth_core` + `db` (PostgreSQL 17), pojmenovaný volume,
  healthcheck databáze, `depends_on: service_healthy`. Databáze **nemá
  publikovaný port**.
* `.env.example` – šablona konfigurace. `docker-compose.yml` odmítne start bez
  `POSTGRES_PASSWORD` a `ADMIN_API_KEY`; chybějící hodnota je chyba konfigurace,
  ne důvod k tichému výchozímu heslu.
* Produkční konfigurace nikdy nezahazuje databázi (`DB_MAKE_DROP=False`) ani
  nevkládá demo data (`DB_SEED=False`).
* `.env` přidán do `.gitignore`.

### Testy

```text
281 passed, 27 skipped   (bez AUTH_CORE_TEST_POSTGRES)
308 passed               (s AUTH_CORE_TEST_POSTGRES)
```

Nové sady:

* `tests/test_postgres_acceptance.py` – 27 akceptačních testů nad skutečným
  PostgreSQL. Ověřují přímá a zděděná oprávnění, odvození přes `Link`, zákaz
  více přechodů, časovou platnost rolí i vztahů, odebrání oprávnění, přesun
  objektů, shodu `Authorize`/`LookupItems`/`LookupSubjects`/`Explain`, dávkovou
  autorizaci, ochranu admin API a referenční integritu. Bez proměnné
  `AUTH_CORE_TEST_POSTGRES` se přeskočí.
* Regresní testy pro obě obejití integrity stromu (`test_tree_integrity.py`,
  `test_cli.py`), pro startovní kontrolu topologie (`test_runtime.py`), pro
  povinný `subject_id` a pro limit dávky (`test_api.py`, `test_authorize.py`).

### Ověřeno na PostgreSQL

Celý stack byl spuštěn a ověřen proti reálné databázi:

* 8krokový integrační scénář z README proběhl doslova tak, jak je dokumentován.
* 19 akceptačních kritérií (scope, `Link`, platnost, revocation, `Move`,
  shoda dotazů, dávky, admin API, cykly) – vše prošlo.
* Restart aplikace zachová data.
* Poškozená cesta → služba se odmítne spustit; po `RepairPaths` a restartu
  naskočí zdravá.

### Nekompatibility

* `RoleCreate.subject_id` je povinný.
* `ItemService.Update` odmítá `parent_id` a `path` v `extraValues`.
* CLI odmítá `parent_id` a `path` v payloadu `create` i `update`.
* Služba se nespustí nad nekonzistentní topologií, dokud ji administrátor
  neopraví.

---
## 2026-12-12 – cílová architektura

Projekt nebyl nasazen, zpětná kompatibilita nebyla požadována. Tato sekce
popisuje výslednou architekturu, ne historii.

### Datový model

* `roles.item_id`, `roles.subject_id` a `roles.roletype_id` jsou `NOT NULL` a mají cizí klíč. Dřív `subject_id` cizí klíč neměl, protože `uoishelpers` `prepareSelect` staví join bez `ON` klauzule a dva cizí klíče do `items` by ho udělaly nejednoznačným.
* `uoishelpers.dataloaders.prepareSelect` nahrazen vlastní implementací `src/DBDefinitions/filters.py`, která joinuje přes `primaryjoin` relationship. Integrita rolí se tak přesouvá z aplikační kontroly do databáze.
* Přidán index `ix_role_type_operations_operation`.
* `ItemModel.roles_as_subject` jako protějšek k `RoleModel.subject`.

Ověřeno na PostgreSQL: vložení role s neexistujícím subjektem skončí
`IntegrityError`.

### Service vrstva

Odstraněno (všechny jen obaly jedné metody nebo duplikáty):

```text
OperationsOfItemOnSubject      obrácený název, duplikát OperationsForSubjectOnItem
OperationsDirect               obal OperationsForItem se scope DIRECT
OperationsWithAncestors        obal se scope ANCESTORS
OperationsWithContainers       obal se scope CONTAINERS
HasOperationDirect             obal IsGranted se scope DIRECT
HasOperationWithAncestors      obal se scope ANCESTORS
HasOperationWithContainers     obal se scope CONTAINERS
_PathOf                        nepoužívaná po přepisu Explain
```

Přejmenováno:

```text
HasOperation -> IsGranted      vyhledávací dotaz, ne rozhodnutí
```

`ItemService` nově obsahuje `CheckPaths` a `RepairPaths` pro kontrolu a opravu
materializovaných cest.

### HTTP API

Odstraněny duplicitní endpointy:

```text
GET /items/{id}/permissions                     -> GET /items/{id}/operations
GET /items/{id}/permissions/{operation}         -> GET /items/{id}/operations/{operation}
GET /items/{id}/permissions/subject/{sid}       -> GET /items/{id}/subjects/{sid}/operations
GET /items/{id}/subjects/{sid}/operations       odstraněn duplikát, zůstala jedna cesta
```

Výsledný počet dotazovacích endpointů: 31 (bez admin).

### AuthzClient

Cesty aktualizovány na nové URI. `authorize` vyžaduje `subject_id` a chybějící
subjekt vyhodí `AuthzError` před odesláním requestu.

### Testy

```text
269 passed
```

Testy aktualizovány na nové API. Testy, které ověřovaly staré chování
(role bez subjektu, service validace referencí), přepsány: integritu teď
vynucuje databáze, takže testy ověřují `IntegrityError` místo
`ServiceExceptionWithCode`.

### Nekompatibility

Tato verze není kompatibilní s předchozími:

* `roles.subject_id` je `NOT NULL` s cizím klíčem; role bez subjektu nebo
  s neexistujícím subjektem nelze vložit.
* `RBACService.HasOperation` přejmenováno na `IsGranted`.
* Odstraněny zkratkové metody `OperationsDirect`, `OperationsWithAncestors`,
  `OperationsWithContainers`, `HasOperationDirect`, `HasOperationWithAncestors`,
  `HasOperationWithContainers`, `OperationsOfItemOnSubject`.
* HTTP cesty `/permissions*` nahrazeny `/operations*` a `/subjects/{sid}/operations`.
* `uoishelpers.dataloaders.prepareSelect` nahrazen `src.DBDefinitions.filters.buildFilterStatement`.

---
## 2026-12-12 – auth_core v05

### Nalezené chyby

| ID | Popis | Reprodukce |
|---|---|---|
| FIX-01 | `Explain` počítal předky i pro scope `DIRECT`, takže tvrdil oprávnění, které `Authorize` zamítá | `paths=1` při `Authorize=False` |
| FIX-02 | Kontejner je svým vlastním předkem, takže role na kontejneru se evidovala jako `CONTAINER` i `CONTAINER_ANCESTOR` | 4 záznamy místo 2 |
| FIX-03 | `AncestorIds` důvěřoval `path` bez validace; `_AuthorizationItemIdsMany` a `_DeriveItems` čtly `path` přímo | `path=NULL` nebo neplatné UUID vedly k chybě nebo k neplatné množině |
| FIX-04 | `InsertEntity`, `UpdateEntity`, `DeleteEntity` a `Delete` z `BaseService` obcházely `Create`/`Update`/`DeleteSafely` | cesta se nespočítala, role zůstaly osiřelé |
| FIX-05 | `DeleteSafely` nekontroloval role držené subjektem ani použití jako `type_id` | osiřelé autorizační záznamy |

### Provedené opravy

* **FIX-01** – `Explain` bere kandidáty z `_AuthorizationItemIds`, tedy ze stejné funkce jako `Authorize`. Pro `DIRECT` je kandidátem jen hodnocený objekt. Platí: `Explain` je neprázdný právě tehdy, když je rozhodnutí kladné.
* **FIX-02** – `container_ancestors` vynechává vlastní kontejner; `seen` množina brání duplicitě totožných cest. Více platných `Link` mezi stejnými objekty dá jeden záznam na link.
* **FIX-03** – `ItemService._ParsePath` validuje cestu: segmenty musí být UUID, cesta musí končit hodnoceným itemem, nesmí obsahovat duplicity. Nevalidní cesta spadne na průchod `parent_id`. `_AuthorizationItemIdsMany` a `_DeriveItems` používají stejnou validaci. Přidány `CheckPaths` a `RepairPaths` pro historická data.
* **FIX-04** – `ItemService` přepisuje `InsertEntity`, `UpdateEntity`, `DeleteEntity` i `Delete` tak, aby šly přes `Create`, `Update` a `DeleteSafely`. Žádná veřejná metoda neumožní nekontrolovanou změnu `parent_id` nebo `path`.
* **FIX-05** – `DeleteSafely` kontroluje potomky, role na itemu, role držené itemem jako subjektem, linky v obou směrech a použití jako `type_id`. Řádek zamyká přes `SELECT ... FOR UPDATE`.
* **FIX-06** – `AuthorizeMany` vyžaduje `subject_id`; pár bez subjektu se v `AuthorizePairs` zahodí, nikdy se neinterpretuje jako „libovolný subjekt".
* **CORE-01** – `_PathOf` odstraněna; `Explain` a `Authorize` sdílejí `_AuthorizationItemIds`.
* **CORE-02** – `_RoleOperationStatement(now)` obsahuje join, platnost role i existenci subjektu. Volající přidávají jen své filtry.
* **CORE-03** – `_DeriveItems`, `Explain` a `AncestorIdsOfContainers` filtrují platnost `Link` v SQL přes `valid_at_expression`.
* **DOC-01** – `RoleModel` dokumentuje `subject_id` jako držitele role, `item_id` jako objekt. `OperationsOfItemOnSubject`, endpoint i README používají orientaci `subject -> operation -> item`.

### Nově implementované funkcionality

* `ItemService.CheckPaths` – report nekonzistentních cest
* `ItemService.RepairPaths` – přepočet cest z `parent_id`, detekce cyklů
* `ItemService._ParsePath` – validace materializované cesty
* `ItemService.DeleteSafely` rozšířena o role jako subjekt a `type_id`

### Nekompatibility

* `ItemService.InsertEntity`, `UpdateEntity`, `DeleteEntity` a `Delete` nyní procházejí přes `Create`, `Update` a `DeleteSafely`. Volání, které dřív obešlo kontrolu stromu, teď dostane `tree_use_move` nebo `item_has_*`.
* `ItemService.AncestorIds` vrací `[item]` místo `[]` pro nevalidní cestu, protože spadne na průchod `parent_id`.

### Výsledky testů

```text
270 passed
```

Nové soubory:

```text
tests/test_regressions_v05.py    24 testů na FIX-01..06, CORE-03
```

Rozšířené soubory:

```text
tests/test_reference_parity.py   +9 testů (Explain, OperationsForSubjectOnItem, AuthorizePairs)
tests/test_property_parity.py    +1 property-based test (Explain)
```

### Výsledky benchmarků

SQLite, 100 itemů, 5 subjektů:

```text
Authorize (1 item)               8.18 ms   1 SQL
AuthorizeMany (10 items)         3.14 ms   1 SQL
AuthorizeMany (100 items)        7.72 ms   1 SQL
ItemsOfSubject (ancestors)      24.08 ms   3 SQL
ItemsOfSubject (containers)     32.74 ms   4 SQL
Explain (1 path)                 4.13 ms   1 SQL
```

Počet dotazů je konstantní; čas roste s velikostí výsledku.

### Zbývající technický dluh

* Stránkování probíhá v paměti nad deduplikovaným výsledkem.
* `Explain` u `CONTAINER_ANCESTOR` vrací kontejner, ne celou mezicestu.
* Property-based testy běží s 25 příklady.

---
## 2026-12-12 – auth_core v04

### Nalezené chyby

| ID | Popis | Reprodukce |
|---|---|---|
| FIX-01 | `_DeriveItems` četl i zapisoval do stejné struktury, takže oprávnění získané přes `Link` putovalo dalším `Link`. Výsledek závisel na pořadí řádků. | `C has Read = True` v jednom pořadí, `False` v opačném |
| FIX-02 | `POST /authorize` bez `subject_id` vynechal filtr subjektu | `allowed: True` |
| FIX-03 | Role s neexistujícím `subject_id` udělovala oprávnění | `ghost subject allowed: True` |
| FIX-04 | `ItemModel(path="forged")` se uložil; `Update` mohl změnit `parent_id` mimo `Move` | hierarchie se rozešla s cestou |
| FIX-05 | `Explain` nerozlišoval kontejner od předka kontejneru a nevracel `link_id` | špatná klasifikace cesty |

### Provedené opravy

* **FIX-01** – `_DeriveItems` zmrazí operace kontejnerů do `snapshot` (`frozenset`) před průchodem `Link`. Nová oprávnění jdou do `result`. Přes `Link` se přejde maximálně jednou, nezávisle na pořadí řádků. Časová platnost `Link` se filtruje v SQL přes `valid_at_expression`.
* **FIX-02** – `subject_id` je povinný v `AuthorizeRequest`, v `AuthzClient.authorize` (chyba před odesláním requestu) i v `AuthorizeMany` (`subject_required`). `HasOperation` zůstává vyhledávací operací a je dokumentováno, že není autorizační rozhodnutí.
* **FIX-03** – `_EffectiveRows` i `ItemsOfSubject` vyžadují `EXISTS` na `items` pro `subject_id`. Role s neexistujícím subjektem neudělí nic v žádném směru.
* **FIX-04** – `ItemService.Create` vždy přepočítá `path`, dodaná hodnota se ignoruje. `ItemService.Update` odmítne změnu `parent_id` (`tree_use_move`) i `path` (`tree_path_readonly`); čte uložené hodnoty přes `no_autoflush`.
* **FIX-05** – `PermissionPath` má čtyři hodnoty: `direct`, `ancestor`, `container`, `container_ancestor`. `Explain` vrací `link_id` a `container_id`; jedna role dosažitelná přes víc kontejnerů vrátí všechny cesty.
* **FIX-06** – `OperationsOfItemOnSubject` deleguje na `OperationsForSubjectOnItem`, orientace je vždy `subject -> operation -> item`.
* **CORE-01** – `_RoleOperationStatement` je společný základ dotazů.
* **PERF-01** – `_AuthorizationItemIdsMany` načítá cesty, platné odkazy a cesty kontejnerů množinově. Počet dotazů je konstantní.

### Nově implementované funkcionality

* `ItemService.Move`, `DeleteSafely`, `SetLinkValidity`, `DeleteLink`
* `RBACService.RevokeRole`, `SetRoleValidity`
* `Explain` s klasifikací cesty a identifikací `Link` a kontejneru
* `AuthzClient.items_of_subject`, `subjects_on_item`, `operations_for_subject_on_item`, `items_of_subject_page`, `subjects_on_item_page`
* `ServiceExceptionWithCode` handler v `app.py` s mapou kód → HTTP status
* `hmac.compare_digest` pro porovnání admin klíče
* `tests/reference/authz_reference.py` – referenční algoritmus
* `tests/test_property_parity.py` – property-based testy (Hypothesis)
* `tests/benchmarks.py` – reprodukovatelné benchmarky

### Změny API

```text
POST   /admin/items/{id}/move
DELETE /admin/items/{id}
PATCH  /admin/links/{id}
DELETE /admin/links/{id}
DELETE /admin/roles/{id}
PATCH  /admin/roles/{id}
```

### Nekompatibility

* `POST /authorize` vyžaduje `subject_id`; bez něj vrací 422.
* `AuthzClient.authorize` vyžaduje `subject_id` jako keyword argument.
* `ItemService.Create` ignoruje dodaný `path`.
* `ItemService.Update` odmítne změnu `parent_id` a `path`.
* Chybové odpovědi mají nově tvar `{"detail", "code", "location"}`.

### Výsledky testů

```text
236 passed
```

Nové soubory:

```text
tests/test_regressions_v04.py    17 testů na FIX-01..05
tests/test_property_parity.py     3 property-based testy, 25 příkladů každý
tests/test_lifecycle_api.py      14 testů životního cyklu a mapování chyb
```

### Výsledky benchmarků

SQLite, 200 itemů, 1 subjekt:

```text
AuthorizeMany (10 items)    32.62 ms   3 SQL
AuthorizeMany (100 items)   32.83 ms   3 SQL
AuthorizeMany (200 items)   57.85 ms   3 SQL
```

Počet dotazů je konstantní; čas roste s velikostí výsledku.

### Zbývající technický dluh

* Stránkování probíhá v paměti nad deduplikovaným výsledkem (PERF-03).
* `Explain` u `CONTAINER_ANCESTOR` vrací kontejner, ne celou mezicestu.
* Property-based testy běží s 25 příklady.

---
## 2026-12-12 – stabilizace a rozšíření auth_core

### Nalezené chyby

| ID | Popis | Dopad |
|---|---|---|
| FIX-01 | `ItemService.AncestorIdsOfContainers` nerespektoval časovou platnost `Link` | Expirovaný vztah dál uděloval oprávnění přes kontejner |
| FIX-02 | `RBACService.ItemsOfSubject` filtroval `item_type_id` před rozšířením o potomky | Role na složce neudělila oprávnění na dokumentu, když se výsledek filtroval na dokumenty |
| FIX-03 | `_ExpandToDescendants` pro `CONTAINERS` používal `AncestorIdsOfContainers`, tedy opačný směr | Reverzní dotaz nenašel člena kontejneru |
| FIX-04 | `AuthorizeMany` bez `subject_id` vynechal filtr subjektu | Přiznání oprávnění na základě role jiného subjektu |

### Provedené opravy

* **FIX-01** – `LinkModel.valid_at(now)` a `RoleModel.valid_at(now)`; `AncestorIdsOfContainers` bere `now` a neplatné vztahy přeskakuje. Role a vztahy jsou nezávislé: expirace vztahu roli nemění.
* **FIX-02** – `ItemsOfSubject` má pevné pořadí: role → operace → odvození dle scope → filtr typu → deduplikace.
* **FIX-03** – `_DeriveItems` jde `role_item → descendants → linked members`; po překročení `Link` nepokračuje do potomků člena.
* **FIX-04** – `AuthorizeMany` vyžaduje `subject_id`, jinak `ServiceExceptionWithCode(code="subject_required")`.
* **FIX-05** – `OperationsOfItemOnSubject` deleguje na `OperationsForSubjectOnItem`; orientace je vždy `subject → operation → item`.
* **FIX-06** – `CreateRole` ověřuje existenci `item_id`, `subject_id` (pokud je zadán) a `roletype_id`; `AssignOperation` ověřuje existenci operace.
* **FIX-07** – `ItemService.Move` zakazuje cyklus a vlastního rodiče, přepisuje cesty potomků v jedné transakci; `_composePath` odmítne neexistujícího rodiče.

### Nově implementované funkcionality

* `RBACService._EffectiveRows` – jediné místo, kde je definováno efektivní oprávnění. Všechny veřejné metody jdou přes něj.
* `RBACService.Explain` – všechny cesty, které oprávnění udělují, včetně zdrojové role a typu cesty.
* `RBACService.LookupItems` / `LookupSubjects` – množiny identifikátorů pro filtry v externích systémech.
* `RBACService.ItemsOfSubjectPage` / `SubjectsOnItemPage` – stránkování s deterministickým řazením.
* Filtr `operation_names` v `SubjectsOnItem` a `ItemsOfSubject`.
* `RBACService.RevokeRole`, `SetRoleValidity` – životní cyklus rolí.
* `ItemService.Move` – přesun v stromu s přepisem cest.
* `src/ApiDefinitions/security.py` – volitelná ochrana administračního API klíčem `X-Admin-Key`.
* `tests/reference/authz_reference.py` – referenční algoritmus jako testovací oracle.
* `tests/benchmarks.py` – reprodukovatelné benchmarky.

### Změny API

Nové endpointy:

```text
GET  /lookup/items
GET  /lookup/subjects
GET  /subjects/{id}/items/page
GET  /items/{id}/subjects/page
GET  /items/{id}/subjects/{sid}/explain
```

Write endpointy se přesunuly pod `/admin`:

```text
POST   /admin/itemtypes      (dříve /itemtypes)
POST   /admin/items          (dříve /items)
POST   /admin/links          (dříve /links)
POST   /admin/roletypes      (dříve /roletypes)
POST   /admin/operations     (dříve /operations)
POST   /admin/roles          (dříve /roles)
POST   /admin/roletypes/{id}/operations
DELETE /admin/roletypes/{id}/operations/{name}
```

### Nekompatibility

* `POST /authorize` vyžaduje `subject_id`. Volání bez něj vrací chybu, dříve vracelo kladné rozhodnutí.
* Write endpointy jsou pod `/admin` a vyžadují hlavičku `X-Admin-Key`. Bez nastavené proměnné `ADMIN_API_KEY` se admin router vůbec nemountuje.
* `RBACService.CreateRole` odmítne roli s neexistujícím `item_id`, `subject_id` nebo `roletype_id`.
* `ItemService.Create` odmítne neexistujícího rodiče, dříve vytvořil kořen.

### Výsledky testů

```text
202 passed
```

Nové testovací soubory:

```text
tests/reference/authz_reference.py     referenční algoritmus
tests/test_regressions.py              16 regresních testů na FIX-01..06, SEC-01
tests/test_reference_parity.py         27 testů parity s referencí, TEST-01/02
tests/test_tree_integrity.py            8 testů stromu, FIX-07
tests/test_lookups_api.py              13 testů lookupů, stránkování, explain
tests/test_admin_security.py            5 testů ochrany admin API
```

### Výsledky benchmarků

SQLite, 100 itemů, 5 subjektů:

```text
ItemsOfSubject (ancestors)   174.88 ms / 101 SQL  →  39.31 ms / 3 SQL
ItemsOfSubject (containers)  175.47 ms / 102 SQL  →  36.58 ms / 4 SQL
```

Ostatní dotazy zůstaly na jednom SQL. Čísla jsou relativní, měřená v paměti;
rozhodující je, že počet dotazů neroste s počtem objektů.

### Zbývající technický dluh

* `_AuthorizationItemIdsMany` načítá `path` per item. U dávek stovek itemů by šlo
  načíst cesty jedním dotazem.
* `Explain` nenaplňuje `link_id` a `container_id`.
* Property-based testy (Hypothesis) nejsou nasazené.
