# C05-B · Backend Cloud sin Kodi

## Alcance implementado

El [avance C05-C y C07-A](GAMING_STORAGE_LAB.md) amplía este mapa con
un adaptador sintético de recuperación y un tercer slot opcional. En
dispositivos, los dueños descritos aquí todavía no se han transferido.

El módulo `lib.cloud_daemon` mantiene un proceso headless con parada por
SIGTERM/SIGINT. Reutiliza `Schedule` y `scheduler-v1/state.json`. En modo
daemon, el frontend conserva sus tareas Kodi y se adjunta al mismo
planificador sin reclamar su propietario. El bloqueo de despacho y los
vencimientos persisten entre reinicios. La observación del backend usa la
tabla de montajes del kernel y la ruta local. La comprobación de ruta no
envía un datagrama. Presencia de FUSE y salud efectiva siguen siendo
independientes. El daemon hace reintentos de **precondiciones de
recuperación** con backoff persistente. Las escrituras de rclone/OAuth,
el arranque de montajes y las transferencias continúan en Kodi con sus
fences actuales. Si falta el daemon, el intento de almacenamiento
pendiente espera una observación válida y se conserva.

| Trabajador | Modo addon | Modo daemon | Estado C05-B |
|---|---|---|---|
| Propietario del planificador, observación de ruta y montajes, registro de retorno gaming | Kodi | Daemon | Migrado |
| Reintento de precondiciones de recuperación | Integrado en el ciclo de almacenamiento Kodi | Daemon, consulta de solo lectura y backoff | Migrado en modo daemon |
| Preparación/remediación de storage, cutover, normalización, OAuth y operaciones rclone | Kodi y unidades existentes | Kodi y unidades existentes | Propiedad sin transferir |
| Ajustes, UI, notificaciones, JSON-RPC, biblioteca, catálogo, PVR, informes y firmware | Kodi | Kodi | Continúan en Kodi |
| Admisión, sesiones, confirmación y reconciliación gaming | Controlador v1 | Controlador v1 | Sin cambio de contrato |

El frontend obtiene las observaciones del daemon por un socket Unix 0600
en el directorio privado de ejecución. Servidor y cliente comprueban
el UID del par con `SO_PEERCRED`. Solo admite `capabilities` y `status`.
Las peticiones están acotadas por tamaño y tiempo. Esta interfaz sirve
al addon de Cloud. EmuELEC mantiene el transporte v1 ya publicado.

## Selección, exclusión y recuperación

El selector persistente versionado vive junto al planificador. La ausencia
del selector elige modo addon. La ausencia del socket o la caída del daemon
con selector `daemon` conserva la propiedad del backend. El frontend
continúa ejecutando solo su parte y no inicia un observador duplicado.
El lock `backend` identifica al propietario headless. El lock de servicio
v1 sigue acreditando al addon Kodi; el daemon solo no puede conceder READY.

El comando local `--select addon|daemon` requiere los dos propietarios
detenidos, admisión disponible, leases drenados y ausencia de trabajos Kodi
y sesiones gaming activas. La selección se publica por reemplazo atómico.
Ante caída se conserva el último selector confirmado. SIGKILL libera el
lock del backend; el nuevo propietario vuelve a cargar la planificación y
retira el socket residual solo dentro del directorio privado. Activar el
backend requiere la pareja candidata addon/daemon. Un addon anterior a C05-B
desconoce el selector y debe recuperarse con el backend detenido.

En NORMAL el daemon evalúa los pendientes de precondiciones. En
DRAINING/GAMING conserva solo observación ligera y estado. El indicador
OFFLINE opera aparte. La ruta ausente acredita falta de conectividad
local. Una ruta disponible sin confirmación remota deja el estado de
Internet indeterminado. Las tareas reales de Kodi siguen pasando por
leases v1, incluso si el host desconoce temporalmente el estado de red.
No se cambia el tratamiento de un hijo FUSE no cancelable, del PVR ni
de la recuperación de firmware.

## Unidad candidata y futura prueba NG

Unidad `lab/masqelec-cloud-backend.service`, revisada con systemd-analyze
en Ubuntu. Se limita la escritura al estado privado y al directorio
compartido de coordinación. RuntimeDirectoryPreserve mantiene los
registros v1 cuando el daemon se detiene dentro del mismo arranque.
La unidad usa la ruta de perfil habitual, que deberá coincidir con
`xbmcvfs.translatePath` en la prueba autorizada. El selector crea el
directorio privado antes de iniciar la unidad. Las recetas NG/NE de
KodiELEC fijan Python 3.11.9 y systemd 255.4. Se comprobaron sintaxis
Python 3.11, importación sin Kodi en Python 3.10 LAB y la unidad
en systemd 259 LAB. El candidato no depende de filtros seccomp de
systemd. La compatibilidad física y las protecciones efectivas de la
unidad en cada firmware quedan pendientes.

Después de acreditar el consumidor v1 y cerrar el piloto inicial con
C03-R, preparar una sola ventana autorizada con código C05-B emparejado,
backup del código instalado y supervisor recuperable. Verificar inicio en
modo addon, cambiar el selector con ambos propietarios detenidos, probar
el ciclo offline/reconexión, reiniciar Kodi manteniendo el PID del daemon,
reiniciar el daemon conservando los pendientes y probar LOCAL/USB con
retorno a Kodi. Verificar montajes externos, grabaciones y tiempo de
drenaje en la misma ventana.

Para revertir, completar o recuperar primero la sesión v1. Detener ambos
participantes, seleccionar modo addon con el CLI C05-B y confirmar el
drenaje antes de volver a iniciar Kodi. Retirar o desactivar la unidad
candidata para evitar su arranque. Si se restaura C03-R, restaurar solo el
código desde su ZIP verificado. Conservar configuración, OAuth, journals y
estado v1. El directorio del planificador puede archivarse para análisis.

## Evidencias LAB

12 pruebas nuevas y 34 regresiones directamente afectadas. Se reutiliza
la evidencia de las pruebas C04/C05-A cuyas rutas y dependencias permanecen
equivalentes. Siguen registrados el conteo de logs 801/800, la selección
de política en las pruebas antiguas de firmware y los fixtures PVR sin
`refetch`. La instrumentación y la medición del proceso aislado se
conservan en `/home/ubuntu/GitHub/cloud-lab/C05-B/evidence`. Cada muestra
mide un daemon sin Kodi, sin FUSE y sin juego real, con perfiles NORMAL y
GAMING simulados mediante el controlador v1. El contador de ciclos da la
cadencia de sondeo. Los cambios de contexto voluntarios son una observación
del kernel y no un contador directo de interrupciones. La medición de I/O
se refiere a bytes físicos contabilizados por `/proc/PID/io` en estado
estable. Los resultados no se extrapolan a NG o NE.
