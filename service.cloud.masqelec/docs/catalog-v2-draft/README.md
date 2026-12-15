# C07-B · Borrador 2 de intercambio Cloud ↔ EmuELEC

La [arquitectura canónica](../CLOUD_GAMING_ARCHITECTURE.md) prevalece.
Esta revisión conserva el borrador C07-B1 y sus fixtures históricos
como evidencia fijada en `5320f1909903e0f7583dabe3250d2a130ec60e26`.
Cambia la ubicación a GitHub y excluye vídeos de presentación.
Aún requiere acuerdo de ambos proyectos. No modifica gaming-v1.

## Proveedores y responsabilidades

- **OneDrive Gaming** contiene únicamente ROMs, BIOS, ports y sus scripts autorizados.
  Ubuntu es su único escritor. MASTER y CLIENTES usarán credenciales
  lectoras acreditadas, por separado del administrador.
- **MASTER** edita en local. EmuELEC realiza scraping incremental y
  marca una generación local completa. Cloud prepara el catálogo y
  publica en el namespace `gaming/` de `masQelec/cloud.masqelec`.
  Ubuntu no reúne ni publica los metadatos de MASTER.
- **CLIENTE** consulta GitHub y activa una generación local verificada.
  EmuELEC consume esa vista local, incluidas imágenes estáticas.
  Fuentes LOCAL/USB, partidas, favoritos y configuraciones siguen fuera
  del árbol administrado. No se modifica la reproducción de Kodi ni los
  vídeos personales o las cinemáticas propias de juegos.
- **Inventario previo al scraping.** Proponer un diario local de Ubuntu
  por biblioteca con generación, IDs, plataforma, ruta relativa, tamaño,
  SHA-256 y vínculos multidisco/BIOS/ports. Se confirma al terminar una
  operación administrativa. El MASTER consume solo inventario confirmado
  y reconcilia rutas concretas en caso necesario. El transporte del
  inventario queda por acordar. No depender de inotify FUSE ni interpretar
  una desconexión como biblioteca vacía.

## Intercambio propuesto

Esquemas [manifiesto](manifest.schema.json),
[plataforma](catalog.schema.json) y [firma](signature.schema.json).
El paquete es un ZIP determinista con `catalog.json`, sin payloads de
juego. IDs de biblioteca/juego independientes de cuenta o ruta,
revisiones globales y por plataforma, bajas explícitas y recursos por
hash conservan la semántica del borrador anterior. UTC informa la
fecha de publicación. La revisión y la huella determinan cambios y
protegen frente a vueltas atrás. La representación local de la
gamelist de EmulationStation sigue pendiente de acordar con su consumidor.
El formato aditivo para ports usa `launch.port_script` bajo `ports_scripts/`,
`launch.dependencies` para datos descargables y `launch.bios` para BIOS
autorizadas. Los datos de ports residen bajo `ports/`. Cada recurso lleva
tamaño y SHA-256. El descriptor local CLOUD no es un comando procedente
del catálogo. El consumidor verifica procedencia, permisos, compatibilidad
y rutas y lanza exclusivamente desde una copia local validada.

| Objeto GitHub | Ruta |
|---|---|
| Puntero de publicación | `gaming/manifest.json` |
| Firma Ed25519 separada | `gaming/catalogs/signatures/r<revision>.json` |
| ZIP de plataforma | `gaming/catalogs/<system>/<system>_<UTC-date>_r<revision>.zip` |
| Imagen estática | `gaming/media/sha256/<dos-hex>/<sha256>` |

Se firma el prefijo ASCII `masqelec-cloud-catalog-draft2\n` seguido de
los bytes UTF-8 exactos de `manifest.json`. La confianza y el ID de
biblioteca llegan por canal autorizado, fuera del propio manifiesto.
Se valida con la primitiva Ed25519 existente. Cada firma y cada objeto
son inmutables. La clave privada permanece bajo control del publicador
autorizado. Los límites LAB son 16 KiB menos el prefijo para el manifiesto,
16 MiB para ZIP y 8 MiB por imagen. El presupuesto total por biblioteca y
la retención se determinarán según las mediciones y condiciones de GitHub.

## Implementación de laboratorio

`lib/gaming_catalog.py` ejecuta la construcción ZIP desde una generación
local completa, detecta las plataformas modificadas por contenido y
valida firma, referencias y tamaño. El publicador verifica los objetos
y cambia el manifiesto por comparación con su valor previo. El
consumidor descarga solo los ZIP y objetos que faltan, verifica el
snapshot, y activa mediante un puntero atómico. Mantiene la última
generación navegable sin transporte y permite rollback local sin bajar
el máximo firmado. Se reutilizan:

- SHA-256, UTC, ZIP y un `catalog.version` interno, con la revisión
  adicional y sin cambiar el formato STRM existente.
- `catalog_workspace.publish_file_atomic` para staging y activación local.
- El lock privado existente y `firmware_signature.verify_signature`
  con dominio de firma independiente.
- `Schedule.run` del planificador C04/C05 para registrar trabajos
  pendientes ante fallos de transporte. La fuente de una publicación
  pendiente debe seguir siendo una generación local duradera. El
  disparador real y la señal de generación completa requieren acuerdo
  con EmuELEC. El adaptador de esquema y el transporte se inyectan
  explícitamente. Las pruebas usan JSON Schema y un GitHub simulado.

`core_catalog.py`, sus validaciones STRM y el catálogo de películas y
series siguen intactos. `catalog_utils.py` publica el ZIP multimedia
antes de `catalog.version` y usa la API Contents. No sirve llamar ese
publicador directamente para Gaming: sus credenciales y rutas son
multimedia y el reintento con nuevo SHA no conserva la precondición
del manifiesto Gaming. El transporte futuro debe distinguir ausencia
de fallo de red, confirmar bytes disponibles y rechazar un cambio
concurrente del punto de commit. La inspección pública de la distribución
mostró `21`, `develop`, `master` y un canal R45. El canal Gaming no se
creó ni se eligió una rama de producción. La autorización del publicador
debe estar limitada al repositorio de distribución y a un canal protegido.
`lib/gaming_github.py` hace cumplir el namespace `gaming/` con un
transporte inyectado, GET de contenido y actualización con el SHA de
GitHub como precondición. Se valida solo frente a HTTP simulado. La
integración real requiere el transporte autenticado y canal autorizados.
[GitHub Contents API](https://docs.github.com/en/rest/repos/contents).
El namespace en el adaptador no cambia los permisos del servidor y no se presupone que
un token con escritura Contents esté limitado a ese subdirectorio.
Los CLIENTES nunca reciben credenciales de escritura.

Los ensayos acreditan cero solicitudes OneDrive para publicación,
sincronización y vista local **en el simulador**. La apertura real,
navegación, búsqueda y ejecución desde caché todavía necesitan medición
en el consumidor. Las comprobaciones de salud se contabilizarán por
separado. La selección futura de un juego CLOUD usará solo su ruta y
dependencias conocidas, caché atómica, tamaño/hash y pin de sesión.
Las peticiones internas de rclone y la LRU de recursos Gaming siguen
pendientes de medir en físico. La [caché simulada](../GAMING_CACHE_AND_INVENTORY.md)
ya comprueba LRU, reserva y sesiones activas. `CLOUD_RESOURCE_UNVERIFIED`
no se habilita como READY.

## Fixtures y traspaso para Codex EmuELEC

Los manifiestos firmados [r001](fixtures/generations/r001/manifest.json)
y [r002](fixtures/generations/r002/manifest.json), la
[clave pública sintética](fixtures/synthetic-publisher.pub.pem) y los
[objetos bajo gaming/](fixtures/gaming/) son ejemplos de laboratorio.
Incluyen una actualización NES y reutilización PSX multidisco con BIOS
referenciada. No contienen ROMs, BIOS ni credenciales.

> Revisa los tres esquemas y el contrato en
> `service.cloud.masqelec/docs/catalog-v2-draft/` de la rama Cloud
> `feature/cloud-gaming-storage`, junto con
> `tests/test_gaming_catalog_v2.py` y los fixtures firmados de este
> directorio. Propón el formato de generación local
> completa y su señal, IDs con fuentes LOCAL/USB/CLOUD, adaptación
> gamelist o descriptor local, recarga atómica y persistencia de datos
> personales. Revisa `launch.port_script` y `ports_scripts/` independientes
de los datos `ports/`. Verifica las rutas nativas de datos personales y
la persistencia local de los ports que escriban fuera de la caché.
Elimina las previews de vídeo del alcance Gaming, sin
> borrar contenido personal ni cambiar Kodi. Acredita apertura,
> navegación, búsqueda e imágenes desde local y define cómo medir
> cero accesos a OneDrive, incluida ejecución de caché ya válida.
> Mantén gaming-v1, CLOUD_RESOURCE_UNVERIFIED y el candidato C03-R.
> Devuelve discrepancias y plan de validación conjunta antes de
> congelar esquema, activar un transporte real o cambiar el consumidor.

## C07-B4 · Canal y presupuesto de laboratorio

`lib/gaming_github.py` ofrece un transporte HTTPS de Contents para
`lab/gaming-catalog-v2` en `masQelec/cloud.masqelec`. Se conecta al
publicador y consumidor incrementales existentes. Usa credenciales
inyectadas por rol, límites de respuesta y rechaza redirecciones.
El canal queda preparado como nombre de laboratorio, sin crear el
ref remoto. Para el piloto, aprovisionar una credencial propia para el
publicador y proteger el canal. La autorización del código sobre el
namespace complementa la política del repositorio. El cliente opera
solo con lectura. No se conectó el transporte al addon instalado.

Presupuesto provisional por generación activa: 128 MiB de imágenes
estáticas únicas por SHA-256, 8 MiB como límite de aceptación por
objeto y 1 MiB como objetivo de creación de imágenes. El exceso bloquea
publicación y activación hasta que la generación cumpla el presupuesto.
Retener activa y anterior, más los objetos referenciados por ambas.
Conservar 30 días los objetos sin referencia para permitir reintentos y
clientes retrasados. Antes de retirar, reconstruir referencias desde
manifiestos firmados, verificar que no hay publicación en curso y
autorizar una operación separada. No se implementó borrado remoto.
La baja de un objeto de la rama no reduce por sí misma el historial Git.
Revisar el crecimiento al llegar a 512 MiB de objetos Git Gaming y
aprobar con el operador el siguiente límite antes de ampliar el piloto.
[GitHub, límites del repositorio](https://docs.github.com/en/repositories/creating-and-managing-repositories/repository-limits).

## C07-B4/C07-C2 · Entrega a EmuELEC

Confirmar con los esquemas y fixtures firmados de este directorio
la representación local de descriptores CLOUD y gamelist, su recarga
atómica y las rutas de imágenes estáticas. Mantener el ID estable de
juego entre cambios de catálogo y cuenta. Solicitar IDs de la clausura
exacta, resolver la ruta de cada dependencia con la plataforma firmada
y preparar la caché antes del drenaje. Resolver `ports_scripts/` y
`ports/` localmente y asignar a los ports una ruta personal permanente
distinta del árbol de caché. Conservar LOCAL/USB, partidas y favoritos.
Acreditar que la navegación y los juegos en caché no consultan OneDrive
y que la sesión no libera un pin hasta la salida confirmada. Mantener
v1 congelado y `CLOUD_RESOURCE_UNVERIFIED` hasta validar el piloto conjunto.

La propuesta de publicación documental C07-A7 incluye la
[extensión de presupuesto y multidisco](../GAMING_CACHE_AND_INVENTORY.md#c07-a7--acuerdo-de-laboratorio-para-el-lanzamiento-v2)
y las [puertas lectoras](../GAMING_READER_PREFLIGHT.md#c07-a7--puertas-separadas-para-master-y-clientes).
Las pruebas de catálogo y los fixtures firmados anteriores se conservan.

## C07-B5 · Revisión documental independiente

La revisión de `f75bdfe` conserva distribución incremental, generación
firmada, descriptores de recursos, imágenes estáticas y el candidato
C03-R. La publicación documental contiene únicamente especificación,
esquemas y fixtures sintéticos. Las previews de vídeo quedan fuera del
contrato. `gaming-v1`, LOCAL y USB conservan sus protocolos.

- [Inventario incremental y recuperación](../GAMING_CACHE_AND_INVENTORY.md#c07-a8--recibos-de-recuperación)
- [Cupo configurable, reserva, CUE/GDI, M3U, caché y pins LRU](../GAMING_CACHE_AND_INVENTORY.md#c07-a7--acuerdo-de-laboratorio-para-el-lanzamiento-v2)
- [Ports, scripts, partición de responsabilidades y saves](../GAMING_PORTS_HANDOFF.md)
- [Identidades lectoras y revocación en una carpeta sintética](../GAMING_READER_PREFLIGHT.md#c07-a8--consentimiento-del-operador-en-un-piloto-sintético)

## C07-B6 · Corte documental

El punto `1cd1c5627571d1f94beefb2648ca576b30724e29` se revisó con el
contrato de inventario y los candidatos NG/NE. La rama documental lleva
las mismas páginas canónicas de Cloud. La generación de inventario
real permanece privada y solo los hashes acreditados son utilizables
en catálogos de distribución. El lector real requiere consentimiento.
El frontend EmulationStation y el hardware NG/NE requieren su propia
validación antes de levantar `CLOUD_RESOURCE_UNVERIFIED`.

- [Generación y reconciliación](../GAMING_CACHE_AND_INVENTORY.md#c07-a9--generación-inicial-y-continuidad)
- [Piloto rclone de solo lectura](../GAMING_READER_PREFLIGHT.md#c07-a9--piloto-nativo-de-rclone-desde-ubuntu)
- [Referencias exactas y contrato del productor de ports](../GAMING_PORTS_HANDOFF.md#c07-b6--referencias-y-aceptación-entre-proyectos)

## C08 · Descriptores aditivos de lectura parcial

El descriptor opcional `strategy` reutiliza los valores del productor
Ports. Para `REMOTE_READ`, `range_integrity` tiene `chunk_bytes`
(potencia de dos entre 64 KiB y 4 MiB) y `digests` (SHA-256 consecutivos
desde el offset 0). La última huella cubre los bytes restantes. El
paquete firmado fija orden, cantidad, tamaño y SHA-256 total. El
consumidor negocia `gaming-range/1` antes de seleccionar una generación
con esos campos. Los clientes anteriores conservan la última
generación que aceptan. El protocolo publicado `gaming-v1` permanece
vigente. [Arquitectura C08](../CLOUD_GAMING_ARCHITECTURE.md#10-c08--lectura-parcial-verificada).

## C08-G · Vinculación del manifiesto productor

Las entradas de ports pueden declarar `producer.version` y el mapa
`producer.manifests` por ABI. El SHA-256 del manifiesto de cada
variante queda dentro del ZIP cubierto por Ed25519. Se autentican
los bytes originales del manifiesto del productor, no otro
manifiesto ni otra firma. La generación y el identificador de
recurso siguen siendo parámetros del verificador local. El IPC
publicado gaming-v1 conserva sus mensajes.
[Decisiones R00-G2](../GAMING_PORTS_HANDOFF.md#c08-g--aceptación-de-r00-g2-y-chocolate-doom).

## C12 · Ciclo operativo y traspaso a EmuELEC

C12 continúa en `feature/gamingcloud-integration` desde
`151d30450b27e4baed1340c45f153d527f305a92`. El entrypoint existente
`python3 -m lib.cloud_daemon` acepta `--gaming-catalog-config RUTA`
cuando el backend C05-B está seleccionado. Sin esa opción mantiene su
comportamiento anterior. El proceso de Kodi conserva su catálogo multimedia.
Gaming usa dos trabajos del mismo planificador persistente,
`gaming_catalog_publish` y `gaming_catalog_sync`, con bloqueo por trabajo.
El socket del daemon sigue atendiendo consultas mientras se ejecutan.
El registro de admisión Gaming v1 impide comenzar en DRAINING o GAMING.
Una pausa detiene las siguientes peticiones y difiere el trabajo hasta que
reabra la admisión. La petición en curso tiene su propio timeout y conserva
el registro activo hasta terminar. Se mantienen los reintentos y el último
catálogo válido ante desconexiones o generaciones rechazadas.

El perfil privado del daemon necesita Python con `jsonschema`, los esquemas
de este directorio y OpenSSL Ed25519. El fichero de configuración local debe
tener modo 0600 y pertenecer al usuario del daemon. Su directorio debe tener
modo 0700. Los campos comunes son `role` (`MASTER` o `CLIENT`), `branch`,
`library_id` y `public_keys` (mapa de ID a fichero PEM público fijado).
`read_token` es opcional, privado y exclusivo del canal. MASTER añade
`inbox`, `spool`, `baseline` y uno de `journal_root` o
`confirmed_export`. Las rutas relativas se resuelven desde la configuración.
`publish_token` solo se admite para MASTER en `lab/gaming-catalog-v2`.
El token permanece en el perfil local. La configuración, el uso de
credenciales y la selección física del backend siguen pendientes.

### Cierre editorial MASTER

1. Ubuntu sigue siendo el único escritor de OneDrive. El publicador consume
   confirmaciones del journal o una exportación completa desde el cursor de
   la base, recibida por un canal administrativo de confianza. La exportación
   es un fichero privado independiente de GitHub y se reemplaza atómicamente.
   El comando no interroga a OneDrive ni vuelve a escanear la biblioteca.

   ```sh
   python3 -m lib.gaming_catalog_runtime \
     --journal-root "$GAMING_JOURNAL_ROOT" --baseline "$GAMING_BASELINE" \
     --output "$GAMING_CONFIRMED_EXPORT"
   ```

2. EmulationStation MASTER termina los scrapes de altas y modificaciones.
   Su exportador deposita en staging una instantánea editorial completa
   `editorial.json`, con `schema: 1`, `inventory_generation` (hash
   completo de la base), `inventory_revision` (cursor Ubuntu), `revision`,
   `updated_at` (UTC), `key_id`, `platforms` y `retired_systems`.
   Cada plataforma contiene `games`, `resources`, `retired_games` del
   esquema v2 existente. Las imágenes nuevas y los manifiestos del productor
   usan sus rutas GitHub relativas dentro de ese staging. El exportador
   cierra y sincroniza los ficheros, renombra el directorio a
   `generations/<SHA256 de editorial.json>/` y reemplaza atómicamente
   `ready.json` por `{"schema":1,"sha256":"<SHA256>"}`. El directorio
   queda inmutable. El marcador es la última escritura y el único disparador
   editorial. Cloud no abre un gamelist que siga escribiéndose.
3. Cloud coteja el cursor con una secuencia contigua de confirmaciones.
   Valida SHA-256 y tamaño de todos los recursos obligatorios. Solo admite
   retiradas de juegos respaldadas por la baja confirmada de su recurso
   principal, disco o script y por las reglas de tombstones del contrato.
   Un inventario inaccesible deja la tarea pendiente. La generación
   `0b16f1f28827` y las entradas pendientes conservan su estado.
   `Cloud-Gaming-C10` queda fuera de las raíces de videojuegos.
4. Cloud prepara `spool/<SHA256>.json`. El firmante autorizado deposita
   atómicamente `spool/<SHA256>.sig.json` con el sobre Ed25519 existente
   sobre el prefijo de dominio más esos bytes exactos. La clave privada
   permanece fuera del daemon y de GitHub. Cloud verifica el sobre y vuelve
   a cotejar el cierre y el inventario antes de publicar y activar. Las
   propuestas firmadas deben completarse con sus bytes originales si ya
   subieron objetos inmutables. Una sustitución editorial debe reservar otra
   revisión y evitar reutilizar rutas ZIP inmutables (por ejemplo, con
   fecha UTC nueva).
5. La publicación escribe primero los ZIP, imágenes nuevas y manifiestos
   Ports que falten, confirma los bytes y publica el sobre. Cambia
   `gaming/manifest.json` al final mediante compare-and-swap. El transporte
   admite `gaming/ports/<id>/<versión>/<ng|ne>.json`. Un manifiesto del
   productor sigue usando `schema_version=1`. El ZIP firmado fija sus bytes
   y hash. La ABI, los binarios y los recursos de ejecución pasan por el
   verificador existente al preparar el lanzamiento. Los manifiestos de
   laboratorio bloqueados para producción permanecen en el canal de laboratorio.

### Lectura y cambio de generación

MASTER y CLIENTES consultan el manifiesto por HTTPS y almacenan únicamente
ZIP, imágenes y manifiestos Ports que falten o hayan cambiado. La revisión
aceptada nunca retrocede. La activación cambia el puntero local
`gaming-catalog-v2/state.json` después de validar la generación. El
rollback explícito mediante `LocalCatalog.rollback(transport_ports=True)`
revalida el catálogo local firmado y conserva la marca monotónica.

EmuELEC debe proyectar `gamelist.xml` e imágenes desde `verified_view()`
en una generación local de solo lectura y conservar favoritos, partidas y
configuración fuera del árbol generado. Puede observar el cambio de
generación y aplicar su mecanismo soportado de recarga al terminar una
sesión. Al seleccionar, fija el hash y usa `verified_game()` o
`verified_port_manifest()` con la generación esperada. La búsqueda y las
imágenes locales siguen disponibles offline. LOCAL y USB conservan sus
propias raíces. CLIENTES no ejecutan scraping. Se mantienen Gaming v1,
`CLOUD_RESOURCE_UNVERIFIED` y la política sin previews de vídeo. El
exportador MASTER y la recarga real de EmulationStation requieren el
traspaso a EmuELEC. No se requieren llamadas privadas entre addons.

## C13 · Entrega a EmuELEC y apertura del canal

### Exportador editorial MASTER

El ejecutable de traspaso es `tools/gaming_emuelec_editorial.py`. Usa
el contrato C12 y los esquemas v2 existentes. Espera una instantánea
de recursos y lanzamientos preparada por el coordinador MASTER y
confirmada por Ubuntu. EmuELEC proporciona el gamelist completo por
plataforma, incluidas las entradas sin cambios, y guarda las carátulas
dentro de la raíz de la exportación. El coordinador invoca el ejecutable
después de que EmulationStation y el scraper hayan cerrado sus ficheros.

```sh
PYTHONPATH=service.cloud.masqelec python3 -m tools.gaming_emuelec_editorial \
  --plan "$GAMING_EDITORIAL_PLAN" --scrapes "$EMUELEC_SCRAPE_STAGING" \
  --inbox "$GAMING_INBOX" --library-id "$GAMING_LIBRARY_ID"
```

`GAMING_INBOX` es literalmente el valor `inbox` de la configuración privada
C12, con modo 0700. El exportador lee
`$EMUELEC_SCRAPE_STAGING/<sistema>/gamelist.xml`. Cada `<path>` se expresa
como `./<id-estable>.cloud`. La identidad estable es la tupla
`library_id / sistema / id` y se conserva si cambian el título, las
carátulas o la generación. El plan usa los campos de `editorial.json` C12.
El exportador traslada `name`, `desc`, `genre` e imágenes al plan y conserva
las referencias de lanzamiento e inventario. Las imágenes de entrada
son relativas al gamelist de su plataforma, sin segmentos `..` ni
enlaces. Las referencias de salida son los descriptores v2 con SHA-256,
tamaño y tipo estático. Los manifiestos Ports referenciados se leen
desde `$EMUELEC_SCRAPE_STAGING/gaming/ports/`.

El exportador verifica la cobertura completa. Escribe y sincroniza
`$GAMING_INBOX/generations/<sha256>/` antes de reemplazar
`$GAMING_INBOX/ready.json` con `{"schema":1,"sha256":"<sha256>"}`.
El hash identifica los bytes de `editorial.json`. Una segunda ejecución
con la misma entrada conserva el mismo marcador. Se rechazan cierres
parciales y revisiones anteriores. El binario y la llamada de fin de
scraping del EmulationStation objetivo quedan a cargo de EmuELEC.
En C13 se ejecutó el exportador por separado con XML sintético en el
formato que lee y escribe el frontend.

### Notificación, recarga y estado personal

Cloud notifica con el reemplazo atómico de
`<perfil Cloud>/gaming-catalog-v2/state.json`. El valor `active` es el
hash del manifiesto firmado, distinto del hash del cierre editorial.
`accepted` mantiene la marca monotónica y `previous` identifica el
catálogo anterior. EmuELEC observa el directorio padre o relee el puntero
al volver a su vista. Resuelve la generación por `verified_view()`,
materializa su proyección local y solo cambia la vista cuando la nueva
proyección esté completa. Una sesión conserva su generación y sus
recursos hasta el cierre. Los archivos de generaciones previas se
conservan. Antes de reanudar la navegación se puede reaprovechar la
proyección anterior si Cloud no tiene una nueva generación válida.

En el fork EmulationStation `57e183b3f0585384261bb2b4eba37d3254d1d702`,
el punto de recarga existente es
`ViewController::reloadAllGames` en el hilo de UI. El enlace propuesto es
al volver a la vista con Cloud en NORMAL y sin juego activo. Evita
recargar en mitad de la interacción y mantiene la selección por ID
estable. Los favoritos, historial, guardados y ajustes se aplican desde
el perfil personal, separado de `gamelist.xml` y de las imágenes
generadas. El frontend debe persistir los cambios personales por ID
estable antes de recargar. Ese enlace y la recuperación real de la
selección todavía requieren prueba con EmulationStation. No cambia
Gaming v1 ni el IPC.

### Firma y GitHub

El mantenedor de Cloud designa al operador de firma. La clave operativa
reside en un puesto de firma controlado por Ubuntu, fuera del daemon,
los repositorios, el inbox y los dispositivos. El operador recibe el
manifiesto exacto del spool MASTER, comprueba los metadatos de la
generación y firma el prefijo `masqelec-cloud-catalog-draft2\n`
seguido por los bytes originales. Devuelve únicamente
`<sha256>.sig.json` al spool. MASTER y CLIENTES reciben la clave pública
fijada fuera del catálogo. La clave de laboratorio es independiente
y se conserva solo su parte pública con la evidencia C12. El token
de Contents del publicador, cuando se autorice, permanece separado
de la clave de firma. No se presupone que una credencial de GitHub
restrinja los permisos a una sola rama.

El primer push preparado usa un único commit para crear la referencia
con sus nueve objetos completos. El commit es
`a078e4317c1fff5d72adef2ac99d5e0a6f48cba3`, sobre
`acb15c92c7d02fc41365f3a60f9f1ef9452b54c5`. El diff contiene
exclusivamente `gaming/`. La consulta real de GitHub en C13 confirmó
que `lab/gaming-catalog-v2` aún no existe y Contents devuelve 404.
Solo al recibir autorización, confirmar de nuevo la ausencia de esa rama,
la identidad del commit y la inalteración de los recursos, y ejecutar
desde el worktree de distribución:

```sh
git push origin a078e4317c1fff5d72adef2ac99d5e0a6f48cba3:refs/heads/lab/gaming-catalog-v2
```

Para las actualizaciones mediante Contents, Cloud comprueba ZIP,
imágenes, manifiestos Ports y el sobre antes de cambiar el manifiesto.
La revisión de imágenes reutilizadas en el publicador detecta objetos
borrados en el canal. El consumidor sigue descargando solo lo que le
falta y descarta cualquier generación con referencias incompletas.
El canal debe preservar objetos inmutables y tener un solo publicador
autorizado. No se programó limpieza de objetos ni se publicó contenido.
