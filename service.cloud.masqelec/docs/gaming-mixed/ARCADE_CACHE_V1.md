# arcade-cache/1 · R20-E/F · Cloud 2.3.43 RC18 / EmuELEC 1.0.16

Contrato bilateral sobre gaming-mixed/1 y direct-content/1. Base RC17
28ed479941effeeb774b77310e774d9cd015c32b. No cambio de transporte, firma,
catálogo, montaje rclone, VFS, servicio persistente, raíz multimedia o
ejecución LOCAL/USB. R19 permanece vigente; MASTER NG primero, CLIENT
no autorizado.

## Negociación explícita

Petición dentro del envelope existente (también OPEN/VIEW con sus campos
ordinarios):

```json
{"version":"gaming-mixed/1","operation":"capabilities","extensions":["direct-content/1","arcade-cache/1"]}
```

Respuesta del backend Direct nativo:

```json
{"version":"gaming-mixed/1","result":"OK","gaming":1,"capabilities":["gaming-mixed/1"],"preparation":["REMOTE_READ"],"extensions":["direct-content/1","arcade-cache/1"],"limits":{"resources":32,"technical_bytes":33554432,"descriptor_bytes":262144,"prepare_timeout_seconds":900,"prepare_stall_seconds":120,"status_poll_ms":1000,"prepared_seconds":120},"cache_root":"/storage/.kodi/userdata/addon_data/service.cloud.masqelec/gaming-arcade-cache-v1/objects"}
```

Solo con ambas extensiones aceptadas. OPEN/VIEW devuelven esa lista,
fijan la negociación en la vista y conservan su digest y filas. No se
combinan con historical-recovery/1. No se añaden extensions a PREPARE,
STATUS, HANDOFF, ATTACH, CANCEL, RELEASE ni RECONCILE ordinarios.
RC17 o un consumidor sin extensión conservan direct-content/1 sin
backing; la CLI no negocia el trabajador asíncrono (el backend nativo
es el único propietario). Una capacidad no disponible se negocia de
nuevo con direct-content/1 antes de OPEN, nunca como fallback de una
preparación fallida.

## Entrega

Solo los ZIP primary, parent y arcade_bios de un conjunto arcade
autorizado por la política firmada son candidatos. Todos deben estar
preparados. CHD siguen REMOTE_READ, BIOS técnicas LOCAL_TECHNICAL;
PC Engine y demás sistemas conservan su forma y comportamiento.
No se infieren dependencias.

HANDOFF conserva mode DIRECT_CONTENT, source lógico /storage/emulators
+ entrypoint, romset, files, content_set y content_digest. Cada fila
local añade backing; la estrategia editorial sigue REMOTE_READ.

```json
{
  "path":"roms/mame/3countb.zip",
  "kind":"primary",
  "bytes":7632895,
  "revision":"<revision-firmada>",
  "sha256":null,
  "strategy":"REMOTE_READ",
  "backing":{
    "type":"LOCAL_CACHE",
    "source":"/storage/.kodi/userdata/addon_data/service.cloud.masqelec/gaming-arcade-cache-v1/objects/<sha256-local>",
    "sha256":"<sha256-local>",
    "mount_id":"<mount-id>",
    "identity":{"device":"<st_dev>","inode":"<st_ino>","mtime_ns":"<st_mtime_ns>","ctime_ns":"<st_ctime_ns>"}
  }
}
```

Los identificadores numéricos de backing son cadenas decimales; los
hashes reales son 64 hex minúsculas. El SHA contenido de la política
permanece null para los ZIP arcade sin SHA firmado; el SHA local
acredita los bytes observados, no firma del productor. La revisión
firmada sigue siendo el digest de [path, bytes, mtime_ns].

cache_digest = SHA256 de JSON canónico Cloud (UTF-8, claves ordenadas,
separadores compactos, sin no-finitos, LF final) del array:

```text
[boot, session, reservation, content_digest,
 [{ "path": ruta_logica, "backing": objeto_backing }, ...]]
```

El array interior contiene solo los backing locales, en orden firmado.
cache_digest es estable desde PREPARED y se devuelve también en HANDOFF,
STATUS (PREPARED/OFFERED/RUNNING/EXPIRED) y ATTACH. No se modifica
content_digest. El lease privado incluye además tamaños firmados.
La oferta se comprueba antes de PREPARED y antes de OFFERED contra
MAX_CONTROL=65536, incluido el envelope y un ID de peor tamaño; no
fragmentar/truncar. RESPONSE_LIMIT produce fallo seguro si una
declaración excepcional no cabe. Estado mixto compacto <=8192 bytes;
el lease con las rutas completas es un documento privado separado.

EmuELEC verifica digest, política declarada, selección, exactitud de la
lista, backing root + nombre SHA, acceso sin symlink/submount extraño,
archivo regular root:0444, identidad, bytes y SHA local completo ANTES
de ejecución. Después de HANDOFF y antes de iniciar RetroArch puede
realizar el hash; ATTACH se emite después de acreditar la instancia
del juego, no se comienza su plazo de petición antes de iniciar el juego.
No se relaja ninguna validación de REMOTE_READ. Proyectar exclusivamente
los archivos individuales RO en el espacio de ejecución privado;
mantener layout y restricciones existentes. El bind tiene mount ID
propio: comparar dispositivo/inodo e identidad de su origen, no IDs
de montajes distintos. No montar bajo /storage/emulators ni exponer
todo objects. El consumidor acredita retirada de sus proyecciones
privadas antes de RELEASE; Cloud acredita su propio estado y el
cgroup/instancia de juego como RC17. No se añade FUSE ni servicio de
proyección Cloud.

## PREPARE/STATUS asíncronos

PREPARE mantiene petición e identidades RC17. Para un conjunto arcade
negociado devuelve PREPARING inmediatamente después de escribir
la reserva y asignar el único trabajador nativo. Ejemplo:

```json
{"version":"gaming-mixed/1","result":"PREPARING","boot":"<boot>","session":"<session>","library":"<library>","generation":"<generation>","system":"mame","game":"<game-id>","reservation":"<reservation>","strategy":"REMOTE_READ","progress":{"phase":"VALIDATING","files_total":null,"files_ready":0,"bytes_total":null,"bytes_ready":0,"bytes_inflight":0}}
```

STATUS y CANCEL conservan solicitud RC17. Poll recomendado 1 s. Las
fases VALIDATING, CHECKING_CACHE, FETCHING, VERIFYING, COMMITTING son
informativas. files_total y bytes_total son null hasta validar el
conjunto; cuentan solo ZIP seleccionados. files_ready/bytes_ready
cuentan objetos verificados incluidos hits; bytes_inflight cuenta la
transferencia del objeto actual y puede volver a cero. Solo PREPARED
permite HANDOFF. Repetir exacto PREPARE recupera la misma reserva,
incluidos estados activos y tombstone terminal; distinta selección no
puede apropiarse de la reserva. Si HANDOFF es incierto, no arrancar sin
oferta íntegra; seguir reconciliación RC17.

Plazos de peticiones IPC: 20 s existentes del consumidor. Preparación
total 900 s, inactividad de transferencia 120 s durante FETCHING;
VALIDATING/CHECKING_CACHE/VERIFYING/COMMITTING conservan el presupuesto
total para no generar falsos positivos durante hashes y fsync.
Actividad de lectura/hash registrada por bloques; las fases anuncian
progreso real, no un permiso de ejecución. La vigencia PREPARED de 120 s
comienza DESPUÉS de publicar el lease verificado. OFFERED/RUNNING no
pierden sus pins al expirar aquel plazo. CANCEL o timeout solicita
CANCELLING hasta que el trabajador salga: una lectura FUSE bloqueada
puede impedir la retirada inmediata. No retirar journal ni iniciar
otra reserva ante incertidumbre.

FAILED es terminal solo después de retirada de temporales y pins:
incluye boot/session/library/generation/system/game/reservation y reason.
CANCELLED y RELEASED de reserva arcade incluyen las mismas identidades.
CANCELLED, FAILED, RELEASED son consultables de forma idempotente.
Motivos adicionales CACHE_ENOSPC, CACHE_INTEGRITY_FAILED,
CACHE_PREPARATION_TIMEOUT, CACHE_IO_FAILED y RESPONSE_LIMIT. Se conservan
los bloqueos RC17. BUSY: espera 1–3 s con misma reserva; transporte
incierto: STATUS. No fallback remoto silencioso.

## Almacenamiento y recuperación

Objetos privados root:0444 por SHA local, directorios 0700, referencias
privadas por biblioteca + ruta con revisión/tamaño/hash observados.
Verificar firma, revisión e identidad remota antes y después; abrir
secuencialmente con openat, O_NOFOLLOW y comprobación de dispositivos
y mount IDs. Bloques de 1 MiB, temporales no ofrecibles, fsync y rename
atómicos. Verificar SHA de los hits íntegramente (por bloques) y volver
a comprobar el origen remoto y el conjunto firmado. Si un objeto
regular controlado y sin pin está dañado, se descarta y se vuelve a
obtener del origen autorizado; ante identidad insegura, bloquear.
No descargar por anticipado. Se protege cada objeto ya verificado durante
la preparación. No hay cuota máxima de caché. Margen de seguridad
max(128 MiB, 1% de capacidad del filesystem); comprobar espacio durante
la copia, evictar únicamente objetos propios no protegidos por acceso
menos reciente observado. Referencias a objetos evictados se consideran
miss. Ninguna limpieza de juegos, partidas, BIOS personales o multimedia.

Un trabajador hilo del backend, no adicional servicio persistente.
Posee mixed-work desde la admisión hasta PREPARED/retirada, no ocupa el
carril IPC pesado durante la descarga. STATUS/CANCEL toman admission
brevemente. Lease volatile en /run y referencias persistentes sin dueño
activo. El backend espera a que el trabajador termine antes de entregar
su propiedad y no recarga mientras esté activo. Reinicio del PROCESO
en mismo boot no autoriza limpiar una reserva activa: CANCEL/RECONCILE
prueban retirada bajo mixed-work, y RELEASE requiere la prueba RC17
de salida del juego y que el consumidor ya haya retirado sus binds.

historical-recovery/1 mantiene su forma y cinco ABSENT. La prueba
también comprueba que no hay lease arcade vivo ni staging del boot
actual. Los objetos con nombre SHA y referencias sin dueño no son
pins. Temporales privados de un boot previo válidos por nombre y
tipo, inaccesibles como archivos de oferta porque no tienen nombre
SHA ni lease, son inertes. RECOVERED sigue siendo una prueba de solo
lectura; el siguiente PREPARE arcades bajo mixed-work los retira.
Los estados ambiguos bloquean TECHNICAL_RESOURCES_UNVERIFIED.
EmuELEC conserva sus comprobaciones independientes y el journal
hasta la acreditación completa.

Pruebas sintéticas: tests/test_gaming_arcade_cache.py. No se incluyen
ROMs, BIOS reales, binarios nuevos ni modificaciones de firmware.
La instalación y las mediciones de selección a primer fotograma
requieren homologación física conjunta, aún no realizadas.
