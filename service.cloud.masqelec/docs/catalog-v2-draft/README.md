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
