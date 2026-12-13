# Changelog

## 2026-12-13 – auth_core v12, oprava CI

Cílem nebyla nová autorizační funkcionalita. Autorizační sémantika se nemění.

### `docker compose down -v` selhalo v CI

`conformance` job měl `POSTGRES_PASSWORD` a `ADMIN_API_KEY` na úrovni stepu
`start the stack`, ale úklidový step `stop the stack` je neměl. Compose
interpoluje celý soubor před každým příkazem, takže `docker compose down -v`
skončil na:

```text
error while interpolating x-postgres.environment.POSTGRES_PASSWORD:
required variable POSTGRES_PASSWORD is missing a value
```

Opraveno přesunem obou proměnných na úroveň jobu. Tím je vidí každý step, který
se souboru dotkne — včetně úklidu, který běží i po selhání.

### Zastaralé akce

`actions/checkout@v4` a `actions/setup-dotnet@v4` běžely na Node.js 20, který je
deprecated. Povýšeno na aktuální verze:

```text
actions/checkout@v4           -> actions/checkout@v7
actions/setup-python@v5       -> actions/setup-python@v7
actions/setup-dotnet@v4       -> actions/setup-dotnet@v6
docker/setup-buildx-action@v3 -> docker/setup-buildx-action@v4
docker/login-action@v3        -> docker/login-action@v4
docker/metadata-action@v5     -> docker/metadata-action@v6
docker/build-push-action@v6   -> docker/build-push-action@v7
```

### Ověření

Chyba reprodukována v prázdném adresáři bez `.env`:

```text
error while interpolating services.auth-python.environment.POSTGRES_PASSWORD:
required variable POSTGRES_PASSWORD is missing a value
exit=1
```

Po opravě se stejnými proměnnými na úrovni jobu:

```text
docker compose down -v   -> exit=0
```

Simulace celého conformance jobu: stack z publikovaných image nastartován,
`/health` na všech třech vrací 200, úklid projde.

Python sada v CI podmínkách (bez `.env`, bez běžícího stacku): 281 passed,
45 skipped.

---
## 2026-12-13 – auth_core v11, samostatně dostatečný testovací compose

Cílem nebyla nová autorizační funkcionalita. Autorizační sémantika se nemění.

### `docker-compose.example.yml`

Nový soubor, který je sám o sobě dostatečný pro testovací nasazení s Locustem:

* **žádné bind mounty** – schéma je zapečené v image
  `ghcr.io/hrbolek/auth_core-schema`, locustfile v image
  `ghcr.io/hrbolek/auth_core-locust`,
* **žádné povinné env vars** – každá má testovací výchozí hodnotu
  (`POSTGRES_PASSWORD=auth_core_test`, `ADMIN_API_KEY=test-admin-key`),
* **žádný checkout na hostu** – stačí jeden soubor.

```bash
mkdir auth_core_test && cd auth_core_test
curl -O https://raw.githubusercontent.com/hrbolek/gql_core/main/docker-compose.example.yml
mv docker-compose.example.yml docker-compose.yml
docker compose up -d
docker compose --profile loadtest up -d locust
```

Výchozí hodnoty jsou testovací, ne tajné, a jsou záměrně viditelné: testovací
nasazení, které by si tiše vygenerovalo náhodné heslo, by se nedalo zkontrolovat.
Produkční nasazení je nastavuje přes prostředí – to je `docker-compose.yml`.

Projekt se jmenuje `auth_core_test`, takže oba soubory mohou běžet na stejném
hostu vedle sebe bez kolize portů i volume.

### Schema image

`contract/Dockerfile` zapeče `schema.sql` do image. Služby `migrate` už
nemountují `./contract` z hostu, takže stack nepotřebuje checkout. Přidáno do
matice publikačního workflow jako `auth_core-schema`.

### Opravená chyba: race při migraci

`pg_isready` hlásí healthy okamžik předtím, než databáze přijímá spojení, takže
první `psql` občas selhal s `the database system is starting up` a `migrate`
skončil s exit 2. `migrate` nyní zkouší znovu ve smyčce. Týká se obou compose
souborů.

### Ověření

Celý stack spuštěn z prázdného adresáře, pouze s `docker-compose.example.yml`,
bez `.env` a bez mountů:

```text
conformance OK against http://localhost:8001   (python)
conformance OK against http://localhost:8002   (dotnet)
conformance OK against http://localhost:8003   (rust)
```

Locust z téhož souboru: dataset postaven, ekvivalence ověřena, web UI na :8089.

### Nekompatibility

* `docker-compose.yml` používá schema image místo `postgres:17-alpine` s mountem.
  `docker compose up --build` ji postaví lokálně, `pull` stáhne publikovanou.

---
## 2026-12-13 – auth_core v10, stabilizace benchmarku

Cílem nebyla nová autorizační funkcionalita. Autorizační sémantika se nemění.
Architektura zůstala: jeden compose, jeden Locust, jeden locustfile, společná
abstraktní třída `AuthCoreUser` a tři implementační třídy.

### Deterministická data

Dataset se generuje ze seedu (`AUTH_CORE_SEED`), ne z `random` bez něj. Každá
implementace dostane strukturálně ekvivalentní svět: stejný tvar stromu, stejné
členství v kontejnerech, stejné role, stejné subjekty. Identifikátory jsou
odvozené ze seedu, takže stejný klíč znamená stejnou entitu na všech
implementacích a equivalence check může porovnávat odpovědi podle klíče.

### Role na kontejnerech

Role jsou nově i na kontejnerech, ne jen na kořeni. Bez nich by scope
`containers` byl měřen, ale nikdy by neprošel přes `Link`, takže by se defekt v
traverzaci neprojevil.

### Equivalence gate

Před měřeným během se porovná pevná sada autorizačních odpovědí mezi
implementacemi. Při neshodě se benchmark nespustí. Benchmark porovnává rychlost;
když tři služby odpovídají různě, srovnání nemá smysl, protože jedna z nich dělá
méně práce.

### Parametrizace

`AUTH_CORE_ITEMS`, `AUTH_CORE_SUBJECTS`, `AUTH_CORE_CONTAINERS`,
`AUTH_CORE_BATCH_SIZE`, `AUTH_CORE_PAIR_COUNT`, `AUTH_CORE_TIMEOUT`,
`AUTH_CORE_SEED`, `AUTH_CORE_STAGES`, `AUTH_CORE_MODE`.

### Názvy požadavků

Každý měřený požadavek nese implementaci, operaci, scope a velikost dávky:

```text
Python authorize LoadTest.Read ancestors [1 item]
CSharp authorize LoadTest.Update containers [50 items]
Rust lookup_items LoadTest.Approve direct
```

### LoadTestShape

Počet uživatelů ve schodišti je **na jednu implementaci**. Shape ho násobí
počtem běžících implementací, takže stejné schodiště znamená stejnou zátěž na
službu v `parallel` (tři implementace, trojnásobek uživatelů) i v `sequential`
(jedna implementace, jednoduchý počet). Bez toho by paralelní běh dal každé
službě třetinu zamýšlené zátěže a oba režimy by nebyly srovnatelné.

Spawn rate dosáhne cíle v první třetině stupně, takže zbývající dvě třetiny měří
zamýšlenou zátěž, ne rampu.

### Warm-up

Dataset se staví na `init`, ne na `test_start`. `test_start` se spouští až po
startu shape, takže patnáctisekundová stavba dat by spotřebovala celý warm-up
stupeň a žádný uživatel by nezačal. Prvních 30 s se navíc vylučuje ze souhrnu:
`summarize.py` čte per-sekundovou historii, ne agregát.

### Dva režimy

`parallel` – všechny tři najednou, jeden běh, jedna tabulka.
`sequential` – jedna po druhé se stejnými parametry, jeden běh a jedno CSV na
implementaci. Oba režimy používají stejný kontejner a stejný compose.

### CSV

`loadtest/results/<timestamp>/`:

```text
parallel_stats.csv              jeden řádek na název požadavku
parallel_stats_history.csv      per-sekundové vzorky
sequential_<impl>_stats.csv     jeden soubor na implementaci
summary.txt                     srovnávací tabulka
```

### Idempotence

`purge()` maže před každým během vše, co benchmark vytvořil, podle markeru v
názvech typů. Pořadí je pevné: role a linky, pak itemy (potomci před rodiči),
pak typy, pak typy rolí. Opakovaný běh tedy nehromadí data.

### Timeout

`AUTH_CORE_TIMEOUT` (výchozí 10 s) je timeout jednoho měřeného HTTP požadavku.

### Opravené chyby

* **`DeleteSafely` neumazal typ.** `item_types` je joined-table podtřída s cizím
  klíčem do `items`, takže smazání itemu selhalo na `ForeignKeyViolationError`.
  Typ nešel smazat vůbec a opakovaný benchmark hromadil typy. Opraveno ve všech
  třech implementacích: `DeleteSafely` maže nejdřív řádek v `item_types`, pak v
  `items`.
* **`build()` nevyčistil stav.** Druhý build bral rodiče z předchozího běhu,
  jehož řádek purge právě smazal, a skončil na `reference_not_found`.
* **Purge byl O(n²).** Rekurzivní průchod vydal jeden request na item a jeden na
  potomka; na pár stech itemů to vypadalo jako zamrznutí. Nyní ploché průchody.
* **`test_start` spotřeboval warm-up.** Stavba dat běžela po startu shape.
* **CSV se připojovalo.** Locust připisuje do existujícího CSV, takže se dva
  běhy slily do jedné tabulky. Soubory se nyní mažou před během.
* **`-e NAME=` s prázdnou hodnotou** přepsal hodnotu z compose souboru a běh
  tiše použil výchozí dataset. Předávají se jen nastavené proměnné.

### Ověření

```text
parallel:   13 751 requestů, 0 chyb, ekvivalence ověřena
sequential: python 1 985 / dotnet 7 237 / rust 7 464 requestů, 0 chyb
```

Naměřeno na jednom hostiteli, 200 itemů, 20 subjektů, 5 kontejnerů, schodiště
10/25/50 uživatelů po 30 s:

| implementace | requestů | chyb | avg ms | p95 ms |
| --- | --- | --- | --- | --- |
| python | 1985 | 0 | 1013 | 3000 |
| dotnet | 7237 | 0 | 56 | 160 |
| rust | 7464 | 0 | 46 | 190 |

### Nekompatibility

* `./stack.sh loadtest` už nepřijímá počet uživatelů a dobu; řídí to schodiště.
* `./stack.sh benchmark [parallel|sequential]` je nový vstupní bod.
* Názvy požadavků v Locust tabulce mají nový formát.

---
## 2026-12-13 – auth_core v09, publikované image a jeden stack

Cílem nebyla nová autorizační funkcionalita. Autorizační sémantika se nemění.

### Jeden compose projekt

Root `docker-compose.yml` je nyní jeden projekt se všemi třemi implementacemi
místo tří samostatných projektů skládaných skriptem:

```text
db-python     migrate-python     auth-python    :8001
db-dotnet     migrate-dotnet     auth-dotnet    :8002
db-rust       migrate-rust       auth-rust      :8003
                                 locust         :8089
```

Izolace databází zůstala: každá implementace má vlastní databázovou službu a
vlastní síť (`python`, `dotnet`, `rust`). `auth-python` na síti `python`
nedosáhne na `db-dotnet`. Locust je jediná služba, která je na všech třech sítích.

Jeden projekt znamená jedno `up`, jedno `down`, jedno `ps` a zátěžový test, který
zasáhne všechny tři najednou bez změny souboru.

### Publikované image

Služby běží z GitHub Container Registry:

```text
ghcr.io/hrbolek/auth_core-python
ghcr.io/hrbolek/auth_core-dotnet
ghcr.io/hrbolek/auth_core-rust
ghcr.io/hrbolek/auth_core-locust
```

`AUTH_CORE_TAG` vybírá verzi (výchozí `latest`). Každá služba má i `build:`
sekci, takže lokální změnu lze otestovat bez editace compose souboru
(`docker compose up -d --build auth-python`). `./stack.sh pull` používá
`--no-build`, aby se místo publikovaného image nikdy tiše nepoužil starý
lokální build.

### GitHub workflow

`.github/workflows/publish-images.yml`:

1. **verify** – každá implementace se nejdřív ověří (pytest u Pythonu, `dotnet
   build`, `cargo build`). Image se publikuje jen když kontrakt stále platí.
2. **publish** – maticový job, jeden image na jazyk, paralelně. Tagy: `latest`
   na výchozí větvi, krátký SHA na každém buildu, sémantická verze na `v*` tagu.
   Autentizace přes `GITHUB_TOKEN`, žádný secret k nastavení. Pull request image
   postaví, ale nepushuje.
3. **conformance** – spustí publikované image a ověří na nich kontrakt. Zelený
   build sám dokazuje jen to, že se každá implementace zkompiluje; tenhle krok
   dokazuje, že se stále shodují.

### Locust

`loadtest/locustfile.py` má tři uživatelské třídy místo přepínání cíle přes
proměnnou:

```python
class PythonUser(AuthCoreUser):  host = "http://auth-python:8000"
class DotnetUser(AuthCoreUser):  host = "http://auth-dotnet:8000"
class RustUser(AuthCoreUser):    host = "http://auth-rust:8000"
```

Jeden běh tak zasáhne všechny tři implementace a Locust tabulka je srovnává
vedle sebe. Názvy požadavků nesou implementaci (`Python /authorize [1 item]`,
`CSharp /authorize [1 item]`, `Rust /authorize [1 item]`), což je to, co drží tři
řádky oddělené v jedné tabulce.

Svět se staví jednou v `on_start` pro každou implementaci, takže měřené požadavky
jsou čtení a náklady na stavbu světa nezkreslují první sekundy běhu.

### LoadTestShape

Běh řídí `AuthCoreShape`, potomek `LoadTestShape`, nikoli přepínače
`-u`/`-r`/`-t`. Tvar je to, co dělá tři implementace srovnatelné: každá vidí
přesně stejný počet uživatelů v přesně stejné sekundě, takže rozdíl v tabulce je
rozdíl mezi službami, ne mezi dvěma plány nabíhání.

Výchozí schodiště:

```text
 10 uživatelů  30 s   zahřátí: JIT, connection pool, první plány dotazů
 25 uživatelů  30 s
 50 uživatelů  30 s
 50 uživatelů  30 s   podržení, aby konec předchozího stupně nebyl celý vzorek
  0 uživatelů   5 s   sestup, aby běh skončil čistě
```

Schodiště ukáže, kde se implementace začne lámat, což jeden plochý běh neumí.
Přepsat ho lze bez editace souboru:

```bash
AUTH_CORE_STAGES=10:30,25:30,50:60,0:5 ./stack.sh loadtest
```

`AUTH_CORE_SHAPE=off` tvar odstraní a vrátí řízení přepínačům Locustu, což je
to, co chcete při ovládání z webového UI.

```bash
./stack.sh loadtest             # schodiště, headless, všechny tři
./stack.sh loadtest-ui          # web UI na :8089
```

### Ověření

```text
conformance OK against http://localhost:8001   (python)
conformance OK against http://localhost:8002   (dotnet)
conformance OK against http://localhost:8003   (rust)
```

Locust, 9 uživatelů, 40 s, všechny tři implementace v jednom běhu: 398
požadavků, 0 chyb, agregovaná medián 11 ms.

### Nekompatibility

* Root `docker-compose.yml` už není dokumentační soubor skládaný `stack.sh`;
  je to spustitelný projekt.
* `./stack.sh compare` nahrazeno `./stack.sh loadtest` (jeden běh, všechny tři).
* `loadtest/compare.sh` odstraněn; srovnání je nyní v jedné Locust tabulce.
* Služby se jmenují `auth-python`, `auth-dotnet`, `auth-rust` (dřív `auth_core`
  v každém projektu).
* Běh zátěže řídí `AuthCoreShape` (`LoadTestShape`), ne `-u`/`-r`/`-t`.
  `AUTH_CORE_SHAPE=off` vrátí původní chování.

---
## 2026-12-13 – auth_core v08, tři implementace nad jedním kontraktem

Cílem nebyla nová autorizační funkcionalita. Autorizační sémantika se nemění.
Cílem bylo umožnit, aby stejnou službu implementovalo více jazyků, a prokázat, že
se nerozejdou.

### Kontrakt

Nový adresář `contract/` je jediný zdroj pravdy pro všechny implementace:

* `schema.sql` – schéma databáze. Aplikuje ho služba `migrate` každého stacku,
  takže sloupec, omezení ani index se nemohou rozejít.
* `openapi.json` – HTTP API, 39 cest a 40 schémat. Vygenerováno z Python
  implementace; C# a Rust obsluhují přesně tuto podobu.
* `conformance.json` – 1146 očekávaných odpovědí v 16 scénářích. Generuje je
  `tests/generate_conformance.py` spuštěním nezávislého referenčního algoritmu
  (`tests/reference/authz_reference.py`), který nesdílí kód s žádnou
  implementací.
* `CONFORMANCE.md` – jak soubor čte testovací runner.

### Reorganizace

```text
implementations/python/   FastAPI + SQLAlchemy   port 8001
implementations/dotnet/   ASP.NET Core + Npgsql  port 8002
implementations/rust/     Axum + sqlx            port 8003
loadtest/                 Locust, jeden image pro všechny
contract/                 schéma, OpenAPI, conformance
stack.sh                  správa všech tří stacků
```

Každá implementace je samostatný compose projekt s vlastní databází a vlastní
sítí. `docker compose down -v` nad jednou implementací se nemůže dotknout druhé.

### C# implementace

Vrstvy odpovídají Pythonu, aby se daly číst vedle sebe:

```text
Domain/Model.cs              typy, scopes, chyby          (bez I/O)
Data/Database.cs             pool spojení                 (bez pravidel)
Services/ItemService.cs      strom, cesty, topologie      (bez HTTP)
Services/ItemTypeService.cs  typy a linky
Services/RbacService.cs      oprávnění
Controllers/                 transport                    (bez pravidel)
Filters/AdminKeyFilter.cs    ochrana /admin
```

Endpointy jsou třídy, ne anonymní lambdy: pravidlo se nemůže schovat ve funkci
bez jména a service vrstva zůstává jediné místo, které zná doménu.

Tři chyby, které se projevily až při conformance:

* **Názvy polí.** Kontrakt je snake_case a tři názvy jsou nepravidelné
  (`roletype_id`, `startdate`, `lastchange`). Odvozený převod z `RoleTypeId`
  posílá `role_type_id`, takže se `roletype_id` tiše ztratil a role vznikla
  s nulovým typem. Řešeno explicitním `[JsonPropertyName]`.
* **`operation` jako query parametr.** ASP.NET ho odmítal jako rezervovanou
  hodnotu trasy; přejmenováno na `operationName` s `[FromQuery(Name = "operation")]`.
* **`ServiceFilter` s endpoint filtrem.** `AdminKeyFilter` musel být
  `IAuthorizationFilter`, ne `IEndpointFilter`.

### Rust implementace

Stejné vrstvy: `domain.rs`, `data.rs`, `services/{item,item_type,rbac}.rs`,
`api/`. Handlery jsou pojmenované funkce, ne closures.

Dvě chyby, které se projevily až při conformance:

* **`ANY($1)` bez typu.** sqlx posílá pole jako text, PostgreSQL pak odmítne
  `uuid = text`. Řešeno explicitními casty (`$1::uuid[]`, `$1::text[]`).
* **Mezera v číslování parametrů.** Když filtr subjektu chyběl a filtr operací
  byl přítomen, SQL odkazovalo `$4`, ale `$3` nebylo nikdy navázáno. PostgreSQL
  to odmítne jako bind mismatch. Pozice se nyní přidělují průběžně.

### Locust

Jeden image, jeden locustfile, tři cíle. `AUTH_CORE_TARGET` vybírá implementaci,
takže stejné požadavky a stejný think time platí pro všechny tři a čísla jsou
srovnatelná.

Měřené tvary: jednoduché `authorize`, dávka 50 itemů, 5 dvojic subject+operation,
`lookup_items`, `lookup_subjects`, `explain`, `items_of_subject`. Svět se staví
jednou v `on_start`, takže měřené požadavky jsou čtení.

```bash
./stack.sh loadtest rust 20 60s
./stack.sh compare 20 60s
```

Naměřeno na jednom hostiteli, 20 uživatelů, 60 s, 200 itemů a 20 subjektů:

| implementace | requestů | chyb | avg ms | p95 ms |
| --- | --- | --- | --- | --- |
| python | 2062 | 0 | 377 | 600 |
| dotnet | 8469 | 0 | 69 | 140 |
| rust | 11924 | 0 | 44 | 99 |

Čísla jsou srovnání implementací na jednom stroji, ne kapacitní tvrzení.
Reprodukovatelné přes `./stack.sh compare`; surová CSV jsou v
`loadtest/results/`.

### Ověření

```text
conformance OK against http://localhost:8001   (python)
conformance OK against http://localhost:8002   (dotnet)
conformance OK against http://localhost:8003   (rust)
```

Každá implementace prošla všech 1146 očekávání. Python sada: 281 passed,
45 skipped (skipped jsou testy vyžadující `AUTH_CORE_TEST_POSTGRES` a
conformance vyžadující běžící stack).

### Nekompatibility

* Zdrojový kód se přesunul z `src/` a `tests/` do `implementations/python/`.
* `RoleTypeCreate` přijímá volitelné `id`, aby testovací runner mohl stavět svět
  s identifikátory, které zná předem.
* `RBACService.CreateRoleType` generuje `id`, když ho volající nedodá.

---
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
