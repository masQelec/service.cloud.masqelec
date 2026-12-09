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
segundos. La cola admite 32 eventos pendientes y la deduplicación
mantiene hasta 128 causas por sesión. La misma causa, módulo y mensaje
sanitizado se omiten durante 60 minutos. Un resultado de recuperación
que llama a `log_utils.resolved(módulo, incidencia)` rearma las causas
de esa incidencia. Los módulos y mensajes distintos conservan sus
propias alertas. El envío ocurre en un hilo independiente con el
transporte y destino preexistentes. Si falla, solo se registra un
WARNING de TELEGRAM. Si se llena la cola, los errores siguen escritos
según `activar_log`; Telegram contabiliza los que no pudo encolar.
Al detenerse Kodi, una entrega en curso puede quedar interrumpida.
Un nuevo proceso no vuelve a alertar por los errores históricos.

El arranque temprano conserva los marcadores de máquina que leen
systemd y los diagnósticos existentes. Emite además el formato Cloud
en el journal y usa un fichero privado acotado de /run para que el
servicio consuma esos resultados y pueda alertar de los errores.
Esto conserva el flujo de recuperación y sus códigos de retorno.
