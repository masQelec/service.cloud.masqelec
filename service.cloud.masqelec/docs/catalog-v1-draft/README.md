# C07-B1 · Borrador Cloud ↔ EmuELEC

> Borrador histórico C07-B1. La [revisión C07-B](../catalog-v2-draft/README.md)
> traslada catálogos y media a GitHub y excluye vídeos de presentación.
> Los esquemas y fixtures de esta carpeta se conservan como evidencia.

Propuesta para revisión conjunta. Su fuente de verdad es
[la arquitectura C07](../CLOUD_GAMING_ARCHITECTURE.md). Los esquemas y
fixtures validan el borrador en laboratorio. El contrato de sesiones
gaming-v1 y el resultado `CLOUD_RESOURCE_UNVERIFIED` siguen vigentes.

## Identidad, versiones e inventario

- `library_id` identifica una biblioteca lógica mediante UUID y sobrevive a
  cambios de cuenta, rutas y MASTER. El editor asigna `game_id` estable y
  único dentro de la biblioteca. Retiene el ID aunque cambien nombre,
  ruta, metadatos o modo de distribución. Un ID retirado no se recicla
  para otro juego. El consumidor usa `(fuente, library_id, game_id)`
  para favoritos y asociación con datos del usuario.
- `manifest.json` es un inventario completo. `revision` global y
  `systems[system].revision` son contadores crecientes por biblioteca y
  plataforma. `updated_at` es UTC informativo. Una plataforma intacta
  conserva su revisión y descriptor. Siempre aumenta la revisión de
  la plataforma al cambiar su paquete o retirarla.
- Una plataforma activa publica un ZIP inmutable
  `catalogs/<system>/<system>_<UTC-date>_r<revision>.zip`, con longitud y
  SHA-256 de los bytes del ZIP. La ruta debe concordar con sistema y
  revisión. La plataforma retirada queda en `systems` como
  `state=retired`, sin ZIP. El cero inicial en la revisión del nombre es
  decorativo y no cambia su valor entero.
- Cada paquete contiene un único `catalog.json` con esquema, biblioteca,
  plataforma y revisión repetidos para cotejo. Contiene snapshot completo
  de juegos y recursos. Alta y modificación se aplican por ID. Una baja
  editorial queda en `retired_games` y nunca coincide con un juego activo.
  Los tombstones se mantienen para permitir saltos de generaciones.
  Una omisión sin tombstone que afecte al inventario CLOUD ya conocido
  deja la generación pendiente de reconciliación. Una salida temporal de
  OneDrive no genera bajas.
- Un cambio de plataforma de un juego requiere reconciliar las dos
  plataformas en la misma generación global, conservando el ID y
  declarando la retirada del paquete anterior. Como regla de fusión,
  el juego activo y único del catálogo consolidado prevalece sobre su
  tombstone de otra plataforma. Dos altas activas con el mismo ID se
  rechazan. La revisión de plataforma se coteja con la última aceptada,
  incluida su huella. La misma revisión con otros bytes se rechaza.

## Recursos y presentación

Cada juego referencia IDs de recursos del mismo paquete. Las referencias
primarias, discos ordenados y BIOS son explícitas. Cloud valida clase,
existencia de la referencia y ruta relativa normalizada, sin directorios
padre, rutas absolutas, protocolos ni entradas ambiguas. El hash y la
longitud representan los bytes descifrados que obtiene el consumidor.
Los BIOS se describen solo cuando su distribución está autorizada. Los
ZIP no incluyen ROMs, BIOS ni binarios.

`media` describe carátulas, capturas, logos y vídeo opcional mediante
SHA-256, longitud y tipo. Su ruta se deriva del hash como
`media/sha256/<dos-hex>/<sha256>`. El cliente deduplica por hash y
descarga lo imprescindible antes de activar. El vídeo puede faltar
localmente y se solicita, si se habilita, por un flujo explícito separado
de navegación. Los elementos opcionales tienen presentación local por
defecto. La generación de `gamelist.xml` y la política editorial de
metadatos pertenecen a EmuELEC. El JSON del ZIP es una propuesta para
coordinar con su consumidor.

MASTER ejecuta scraping y edición mediante EmuELEC. Cloud es propietario
de publicación, transferencia, almacenamiento, planificación, integridad
y sincronización. Una consulta periódica del manifiesto puede usar ETag
como ahorro de tráfico. Una vista o navegación normal usa solo catálogo
y media locales. La meta de cero consultas durante navegación requiere
instrumentación del consumidor antes de acreditarla.

## Autenticidad propuesta y activación

El lector fija por canal autorizado la clave pública Ed25519 y su
`key_id`. `catalogs/signatures/r<revision>.json` es un objeto inmutable
que identifica la clave y lleva firma binaria codificada en Base64.
Los bytes firmados son el prefijo ASCII
`masqelec-cloud-catalog-draft1\n` seguido de los bytes UTF-8 exactos de
`manifest.json`. El analizador limita tamaño, rechaza claves JSON
duplicadas, valores numéricos no finitos, esquemas desconocidos y
codificaciones ambiguas. Un `key_id` extraído del manifiesto selecciona
solo una clave ya confiable y acotada a esa biblioteca. El documento
no puede distribuir su propia confianza. Rotación y revocación quedan
pendientes de acuerdo conjunto.

1. MASTER valida el snapshot, publica ZIP y media inmutables y verifica
   su disponibilidad. Publica el objeto de firma antes de actualizar la
   referencia central `manifest.json`. La actualización central exige el
   mecanismo transaccional o CAS del proveedor. Un rename en FUSE no
   acredita atomicidad remota.
2. CLIENT consulta `manifest.json`. Si cambia, obtiene la firma asociada
   y verifica autenticidad antes de resolver paquetes. Firma ausente o
   incoherente significa continuar con la última generación válida.
   Comparar revisión global y por plataforma, exigir monotonicidad y
   reutilizar los ZIP y objetos que ya coincidan. Cada cliente conserva
   un máximo firmado por biblioteca, separado de su puntero visible.
3. Descargar a staging local. Verificar tamaño, hash y esquema, vínculo
   a biblioteca/sistema/revisión, referencias, espacio y cuota local.
   Para ZIP se exige un único archivo normal `catalog.json`, sin
   duplicados, enlaces ni rutas especiales. Los lectores deben aplicar
   límites a la expansión antes de leer o extraer. Los límites finales
   se acuerdan con EmuELEC.
4. Mantener el nuevo inventario CLOUD aislado. Activarlo como generación
   completa mediante puntero o rename local atómico después de validar
   todo. Mantener la generación anterior con sus referencias mientras
   esté visible o fijada en sesión. El máximo firmado y huella deben
   persistirse antes de exponer la generación. Ante caída entre
   persistencia y activación, reconciliar el staging o reintentar
   exactamente el mismo par revisión/huella, sin aceptar una revisión
   menor recibida de red.
5. Rollback local explícito a una generación ya validada sin rebajar el
   máximo firmado. Para restaurar contenido desde MASTER publicar una
   nueva revisión superior que representa esa restauración. Un fallo de
   descarga, espacio o red deja disponible el catálogo local anterior.

Fuentes LOCAL/USB y su inventario son independientes. La activación o
limpieza de CLOUD opera únicamente dentro de su espacio administrado.
Partidas, configuraciones, favoritos, estadísticas, BIOS personales y
ROMs del usuario quedan fuera de ZIP, staging, rollback y recolección.
Las referencias solicitadas para una sesión CLOUD aún requieren el
verificador posterior.

## Ejemplos y revisión conjunta

- [Manifiesto](manifest.schema.json), [firma](signature.schema.json) y
  [paquete de plataforma](catalog.schema.json) usan JSON Schema 2020-12.
- [Generación 1](fixtures/generations/r001/manifest.json) y
  [generación 2](fixtures/generations/r002/manifest.json) incluyen alta,
  modificación y baja en NES. PSX sigue intacta con un ejemplo de dos
  discos y BIOS referenciada. Se incluye un pequeño objeto gráfico
  sintético para deduplicación. Los nombres de ROMs y BIOS son ficticios
  y no se proporcionan los archivos referenciados.
- Las firmas de ejemplo usan una clave de fixture. Solo se conserva la
  parte pública y no se usa como confianza de producción.
- EmuELEC debe revisar el alcance y duración de IDs, JSON → gamelist,
  multifuente y partidas, tombstones y saltos de generación, recarga
  atómica mientras se navega y límites de NG/NE. Cloud debe cerrar
  validación, confianza, reemplazo del manifiesto y capacidad offline.
  Pruebas conjuntas pendientes para publicación interrumpida, espacio
  insuficiente, rollback, durabilidad y cero accesos durante navegación.
