# Convención de logging de Cloud

El registro local usa `[AAAA-MM-DD HH:MM:SS] [NIVEL] [MÓDULO] Mensaje`.
Kodi ya proporciona hora y severidad. Allí el mensaje queda como
`[Cloud masQelec] [MÓDULO] Mensaje`.

Usa `log_utils.write_log(mensaje, nivel, module="PVR")` o
`log_utils.logger("PVR")` para callbacks de dos argumentos. El módulo
predeterminado de llamadas heredadas es CLOUD. Los módulos disponibles
son CLOUD, SYSTEM, NETWORK, FIRMWARE, ADDONS, PVR, RCLONE, CATALOG,
LIBRARY, BACKUP, RECOVERY, REPORT y TELEGRAM.

| Nivel | Registro |
| --- | --- |
| DEBUG | Detalle técnico, métricas, comprobaciones sin cambio y pilas de excepción acotadas. Permanece en Kodi. |
| INFO | Arranque, cambios efectivos, aplazamientos normales y resultado comprobado de una operación. |
| WARNING | Incidencia recuperable, reintento pendiente, observación degradada o función opcional no disponible. |
| ERROR | Fallo definitivo de la operación, reintentos agotados o recuperación que requiere intervención. |

Para comprobaciones periódicas usa `log_utils.state(clave, mensaje,
module="LIBRARY")`. Conserva la primera observación y los cambios, y
mueve las repeticiones a DEBUG. Limpia esa clave al comenzar una
operación efectiva si el mismo aplazamiento puede aparecer de nuevo.
En un bloque `except`, `log_utils.exception` registra un resultado breve
y emite las funciones y líneas relevantes en DEBUG. Escribe el error
en la capa que toma la decisión definitiva. En las capas inferiores
deja el detalle técnico o un aviso si aún hay un intento disponible.

Evita pasar secretos, cuerpos de respuestas y comandos completos al
logger. El filtro oculta URLs, rutas privadas comunes, identificadores
de red, credenciales con claves reconocidas y formatos conocidos de
token. Concatena los mensajes multilínea en un registro, después de
sanitizarlos. Los mensajes habituales se limitan a 280 caracteres y
DEBUG a 1.600. Los snapshots también vuelven a sanitizar las líneas
compatibles de formatos anteriores. La vista del registro muestra una
vista previa filtrada.

`activar_log` sigue controlando el archivo `service.log`. Se retiene
una rotación `service.log.1` al iniciar y cuando el siguiente registro
superaría 512 KiB. La rotación inicial preserva el archivo histórico
de la versión anterior hasta el siguiente ciclo de rotación. Las
alertas usan eventos de sesión y no consultan esa copia histórica.
Con el archivo desactivado se adjunta una ventana acotada de registros
sanitizados de la memoria, incluido el ERROR. Los snapshots se crean
en un fichero temporal privado y se eliminan al terminar.

Telegram agrupa hasta ocho errores recogidos en una ventana de dos
segundos. La cola admite 32 eventos pendientes, incluido el lote que
se está enviando. Los duplicados se agrupan mientras la causa está
pendiente. Solo una entrega confirmada del resumen y del documento
activa la deduplicación de 60 minutos, con un máximo de 128 causas.
Un resultado de recuperación que llama a
`log_utils.resolved(módulo, incidencia)` rearma las causas de esa
incidencia. Los módulos y mensajes distintos conservan sus alertas.

Un hilo independiente realiza hasta tres intentos por lote, con
esperas de 5 y 20 segundos tras los fallos. La respuesta debe incluir
una confirmación válida de la API. Tras aceptar el resumen, los
reintentos envían solo el documento. Si se agotan los intentos, se
registra un WARNING de TELEGRAM y se libera la causa. Si la cola se
llena, los errores siguen escritos según `activar_log` y Telegram
contabiliza los que no pudo encolar.

El perfil conserva un estado privado de hasta 96 KiB con errores
sanitizados pendientes durante un máximo de 15 minutos, la etapa del
envío y las causas confirmadas. Cloud lo actualiza fuera de los hilos
de trabajo. También se usa con `activar_log` deshabilitado. Guarda
solo los registros necesarios para preparar el adjunto, junto con
las huellas de las causas. Cloud restaura este estado sin leer errores
históricos de `service.log` para reenviarlos. Si no puede guardar el
estado, la entrega sigue en memoria. Una pérdida abrupta antes de
persistir el estado puede perder una alerta recién encolada. Si
Telegram acepta un envío y la conexión se pierde antes de que Cloud
reciba su respuesta, su API no permite saber si ese envío llegó.

El arranque temprano conserva los marcadores de máquina que leen
systemd y los diagnósticos existentes. Emite además el formato Cloud
en el journal y usa un fichero privado acotado de /run para que el
servicio consuma esos resultados y pueda alertar de los errores.
Esto conserva el flujo de recuperación y sus códigos de retorno.


Desde Cloud 2.3.33, el nombre de red ZeroTier observado se conserva en los datos privados
del addon junto al identificador de nodo, de red y la MAC Ethernet. La misma identidad
genera el nombre del archivo OneDrive, el adjunto y la cabecera de Telegram. Al desconectar
o desautorizar la red se conserva el último nombre verificado y se registra el estado real
de ZeroTier. Un equipo que todavía carece de nombre usa `KodiELEC`. Si cambia la MAC
Ethernet o se observa otro nodo, el registro anterior deja de identificar ese dispositivo.
