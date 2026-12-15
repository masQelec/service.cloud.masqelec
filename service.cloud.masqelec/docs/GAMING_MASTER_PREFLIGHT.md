# C07-A2 · Preflight de MASTER e instalación diferida del slot 3

## Inspección autorizada

La utilidad [de solo lectura](../../tools/cloud_gaming_master_preflight.py)
requiere el destino MASTER identificado y autorizado por el operador.
Usa SSH BatchMode, clave de host conocida y Python con escritura de
bytecode deshabilitada. Ejecuta el sondeo por stdin y no instala archivos.
Antes de leer los perfiles comprueba la identidad de rol configurada
en el addon y la identidad local del equipo. No usa equipos piloto
anteriores como sustitutos de MASTER.

```bash
python3 tools/cloud_gaming_master_preflight.py --authorized-master USUARIO@MASTER
```

La comparación de las tres identidades se hace en MASTER. Se envía
únicamente una etiqueta de comparación HMAC con clave aleatoria de un
solo uso, calculada sobre el ID Gaming en Ubuntu. El sondeo devuelve
solo coincidencia o diferencia. Los IDs multimedia, los tokens, las
contraseñas y las claves nunca aparecen en stdout ni en evidencias.
Rclone se limita a `version` y ayuda de `mount`, con configuración
vacía. No consulta OneDrive ni renueva OAuth. Tvheadend se consulta
solo por GET en loopback. Actividad inaccesible, permisos inválidos o
escritor incierto conservan el estado sin verificar.

Revisar el resultado con este alcance:

- Comparar cifrado de contenido, modo de nombres y opción de directorios.
  Una opción omitida queda indeterminada, no equivale a coincidencia
  exacta. La identidad Gaming debe diferir de ambas multimedia y estas
  deben diferir entre sí.
- Confirmar propietarios y 0600 para los perfiles privados, inventario
  general sin Gaming y comprobación de dos FUSE y cuatro binds. La
  detección del slot 3 incluye ausencia de configuraciones y montaje.
- Cotejar versión rclone y ayuda de `Type=notify` con la unidad candidata.
  La ayuda es evidencia de compatibilidad estática. La notificación y
  la renovación real bajo timeout requieren la prueba de activación.
- Comparar la versión instalada de Cloud con su inicio efectivo usando
  los registros de la invocación activa. No inferir ejecución o versión
  activa solo a partir de `addon.xml`. Corroborar el escritor rclone y
  la política OAuth de la versión realmente instalada. Los locks de
  `/proc/locks` son una observación temporal. Una ausencia no demuestra
  que sea seguro cambiar estado más tarde.
- Conservar grabaciones, sesiones y montajes actuales. Una observación
  sin actividad solo vale para el instante consultado. Repetir la puerta
  de seguridad justo antes de toda activación futura.

## Resultado del sondeo autorizado

| Comprobación | Resultado |
|---|---|
| Rol y archivos privados | MASTER corroborado por identidad publicada en el addon y configuración local. Perfiles multimedia y general con propietario root y modo 0600. |
| Identidades y crypt | Tres identidades distintas. Ambas cuentas multimedia coinciden con Gaming en cifrado de contenido, nombres de archivo visibles y nombres de directorio visibles. |
| Configuración general | Dos secciones Google Drive, cero OneDrive y ausencia de Gaming. |
| Montajes y procesos | Dos FUSE y cuatro binds con topología válida. Seis unidades aisladas activas, cero legacy. Un escritor nativo por cuenta multimedia, cero Gaming. |
| Slots y exclusión | Slot 3 sin perfiles ni montaje. Sin lock nativo Gaming. Fence común sin lock en la muestra. |
| OAuth | Modo aislado disponible, sincronización MASTER habilitada, sincronización legacy deshabilitada y ruta serializada presente. |
| Actividad | Tvheadend en reposo según la comprobación de grabaciones, suscripciones y actividad interna. Kodi activo. |
| Versiones | rclone 1.52.2 anuncia Type=notify en su ayuda. Kodi confirma Cloud 2.3.36.1 instalado y habilitado por JSON-RPC local. No se acreditó su trabajador en ejecución por el marcador de la invocación o por el lease de servicio. |

La cuenta Gaming está lista para la revisión del candidato y la
preparación de su instalación aislada. El arranque supervisado real,
la renovación OAuth durante un montaje, la salud de la instancia
Gaming y la copia de custodia cifrada siguen pendientes. Los resultados
depurados se conservan en
`/home/ubuntu/GitHub/cloud-lab/C05-C-C07-A/c07-a2-b1-evidence`.

## Artefactos y pasos para una autorización posterior

La pareja privada preparada en
`~/.config/rclone/gaming-lab/c07-a-crypt-candidate/` se reutiliza tal cual.
`account3.conf` contiene OAuth y la definición de `gaming_crypt:`.
`account3.crypt.conf` contiene claves independientes. El destino fijo
es `/storage/.config/rclone/isolated-mounts/` con 0700 y archivos 0600.
Confirmar procedencia, versión y hash de la unidad candidata
`masqelec_rclone_gaming@.service` en la rama aprobada. La instancia es
`masqelec_rclone_gaming@crypt.service` y su destino
`/storage/.mnt/cloud/3`, solo lectura y sin nuevos binds.

La activación futura sigue este orden:

1. Validar preflight de MASTER e identidades. Para backup, el operador
   autoriza un destino privado cifrado. Guardar la clave y la sal por
   separado de OAuth y verificar una restauración en un espacio 0700
   con material sintético. Reutilizar las claves ya generadas. Ningún
   respaldo con claves se incluye en Git ni en el paquete CLIENT.
2. Con el slot 3 desmontado y sin escritor, reservar un directorio de
   staging 0700 en el mismo filesystem que el destino. Transferir
   exclusivamente los dos archivos del slot 3 por el canal privado
   autorizado y comprobarlos localmente en MASTER. Validar
   `prepare_account` contra las dos cuentas actuales, incluido el
   wrapper. Si ya hay archivos en el slot, archivar ambos de modo
   privado antes del cambio. Las rutas, los permisos y la ausencia
   de symlinks deben comprobarse antes de mover el candidato. El
   propietario de los archivos instalados es root y el modo es 0600.
3. Instalar la pareja de forma indivisible para los lectores bajo el
   selector y los fences correspondientes. Publicar cada archivo mediante
   rename dentro del mismo filesystem y mantener el slot deshabilitado
   hasta verificar ambos archivos. Una interrupción deja la instancia
   deshabilitada y permite restaurar el par anterior. Crear o validar
   el directorio de montaje vacío sin tocar las otras rutas. Colocar
   solo la unidad del slot 3 en `/storage/.config/system.d/`. Recargar
   systemd solo dentro de la ventana autorizada. No habilitar un
   arranque autónomo del slot fuera del daemon.
4. En MASTER, el daemon debe invocar `systemctl start
   masqelec_rclone_gaming@crypt.service` únicamente a través del
   adaptador de arranque supervisado, con lease válido hasta obtener
   readiness o confirmar la salida. Confirmar origen `gaming_crypt:`,
   FUSE de solo lectura y escritor exclusivo de OAuth. Validar
   recuperación de arranque, permisos y cuota sin competir con el
   proceso rclone del montaje. Mantener los dos FUSE y cuatro binds
   existentes y cotejar su estado antes/después. El adaptador real
   y la prueba de readiness quedan pendientes, así que este paso
   no se ha ejecutado y no está autorizado por el preflight.
5. CLIENT consume metadatos y objetos autorizados desde el diseño
   Cloud de solo lectura. Mantener fuera de su distribución
   `account3.conf`, las claves y los tokens renovables. MQC2 y los
   perfiles de las cuentas 1 y 2 no se cambian.

Rollback exclusivo del slot 3. Cerrar primero sus consumidores y
reconciliar la sesión a través de v1. Con gate y owner confirmados,
inhibir nuevas recuperaciones del slot y luego detener solo
`masqelec_rclone_gaming@crypt.service`. Verificar salida del PID,
liberación del lock nativo y ausencia del montaje 3 antes de restaurar
el par privado anterior y su unidad o dejar el slot deshabilitado.
Conservar claves y journals para recuperación. Confirmar el estado de
multimedia y Tvheadend. No usar desmontaje forzado ni tocar los
archivos 1 y 2 para recuperar Gaming.

## C08-F · Ventana reversible NG

Ventana única para Cloud, EmuELEC y Ports, pendiente de autorización
expresa. Usar únicamente catálogo y datos sintéticos, la identidad
lectora ya acreditada en Ubuntu y los artefactos fijados en los
traspasos. Registrar los commits exactos, los hashes y el punto de
retorno antes de cambiar el estado.

1. Desde MASTER, una vez autorizada la ventana, registrar modelo,
   versión, `uname -m`, ELF del userspace y ABI del frontend. En el
   árbol NG acreditado el kernel es AArch64 con compatibilidad de 32
   bits, el userspace de EmuELEC es ARM hard-float y el candidato
   Gaming es ARMv7. Verificar los tres en el equipo, la ejecución
   del candidato y la presencia de FUSE. Conservar rutas y binarios
   de ambos montajes multimedia.
2. Capturar espacio disponible, memoria disponible, RSS/PSS, procesos,
   estado de Tvheadend, grabaciones activas o próximas, montajes
   multimedia, Gaming, red y retorno autónomo de Kodi. Usar la
   reserva de almacenamiento y el límite de RAM admitidos por ese
   equipo. Cerrar la admisión si falla el preflight, hay grabación
   comprometida o falta margen en disco o memoria. Medir carga y
   latencia con una sola partida y el perfil inicial de la
   [arquitectura](CLOUD_GAMING_ARCHITECTURE.md#11-c08-def--bytes-consumidos-por-el-núcleo).
3. Activar temporalmente la ruta sintética del único dueño Gaming
   con perfil lector aislado y control de salida del cgroup. Abrir
   EmulationStation con catálogo local, verificar navegación sin
   red, comprobar Gaming montado y después el primer y segundo
   lanzamiento CUE/M3U. Observar cambio de disco, SRAM, peticiones,
   errores, espacio y estado de grabaciones. Acreditar Mali/EGL,
   audio y mandos por separado. Ejecutar 2048 en la misma ventana
   únicamente tras la comprobación técnica de su ABI y hash.
4. Si hay EIO persistente, fallo de presupuesto o degradación de
   Tvheadend, cerrar la admisión y terminar el grupo de juego.
   Confirmar la salida, conservar el save válido y desmontar
   exclusivamente la vista de sesión. Restaurar los perfiles,
   selector y montaje Gaming anteriores mediante las copias
   preparadas. Recuperar Kodi y verificar multimedia, red y
   grabaciones. Dejar las cachés VFS intactas y registrar el
   resultado de retorno. LOCAL y USB deben poder lanzarse al cerrar.

## C08-I · Secuencia compartida NG y NE

Prioridad MASTER NG, después NE. Utilizar una sola ventana por equipo.
Antes de autorizar, cerrar el piloto lector de Ubuntu y fijar los
hashes, la ACL de lectura, el catálogo firmado, el perfil reversible
y la reserva de espacio. Las capacidades objetivo permanecen
bloqueadas con `CLOUD_RESOURCE_UNVERIFIED` hasta acreditar cada una.

Aplicar el preflight C08-F. Probar montaje Gaming lector,
recuperación automática, catálogo offline y LOCAL/USB. Lanzar
2048 con caché técnica local, Chocolate Doom con WAD compartido
y, después, PCSX CUE/M3U/CHD. Mantener GDI/Flycast pendiente.
Inyectar una desconexión acotada solo en Gaming. Confirmar
finalización de procesos, persistencia, salida a Kodi, multimedia
y Tvheadend. Medir si la carga simultánea de Gaming, proyección,
frontend, motores, multimedia y grabaciones deja margen
suficiente. Registrar ABI, Mali/EGL/GLES, SDL2, audio, mandos,
CPU, PSS/RSS, temperatura, espacio y latencia. En NG, evaluar
AArch64 separado únicamente si la comparación con ARMv7 cambia
la compatibilidad o el presupuesto. Reutilizar el rollback C08-F
sin limpiar la caché. Piloto preparado y pendiente de autorización.

## C09 · Presupuesto conjunto y prueba real

Con el consentimiento y la ACL acreditados, y autorización para
la prueba real, usar una carpeta sintética o Freedoom autorizado.
Medir C, D y C09-512 únicamente, con una pasada fría y una
caliente por perfil. Registrar tiempos, bytes, 206, 429 y
`Retry-After` desde instrumentación saneada. Mantener por
separado contadores RC y peticiones HTTP del backend. No
capturar tokens, URLs de descarga ni cabeceras de autorización.
Si aparece throttling, detener la ampliación y conservar el
resultado antes de explorar otra variante.

En la ventana física NG y después NE, registrar muestras con
el mismo reloj, antes de Gaming, con el frontend, durante
Doom/PCSX y tras volver a Kodi. Usar
`/proc/<pid>/smaps_rollup` para RSS/PSS, `/proc/<pid>/stat`
para CPU acumulada y `/proc/meminfo` para MemAvailable.
Si el cgroup de sesión está disponible, registrar
`memory.current`, `memory.stat` y `memory.events` para
observar también las páginas de archivo. Medir a la vez el
rclone Gaming, auxiliares Cloud, motor, frontend, procesos de
montajes multimedia y Tvheadend. Una serie a 1 s es suficiente
para la comparación inicial. Obtener el total de la sesión
por muestra, no sumar máximos tomados en momentos distintos.
El laboratorio de Ubuntu no fija umbrales de RAM válidos
para NG/NE. El límite se decide con MemAvailable, presión de
memoria, CPU y grabaciones del dispositivo.

Registrar `statvfs` o `df` del filesystem de la caché,
bloques físicos `st_blocks × 512`, tamaño aparente,
latencia de la lectura Gaming y estado de grabaciones.
Conservar el margen de almacenamiento aun con archivos
abiertos. Validar retorno tras terminar juego y proyección,
con C03-R/C05-B, Tvheadend y montajes multimedia activos.
El perfil C09-512 permite 1 MiB de pruebas por sesión sin
materializar los recursos. Se conserva la ventana coordinada
de C08-I y el mismo rollback. La intervención sigue pendiente
de autorización.

## C10 · Secuencia Ubuntu, MASTER y CLIENTE

Tras el [readback de Ubuntu](GAMING_UBUNTU_MOUNT.md#c10--copia-del-original-y-verificación-de-onedrive),
pedir autorización para la ventana física conjunta. Capturar
estado inicial de multimedia, sus binds, Tvheadend y
grabaciones. Usar el perfil lector común y el
[canal Cloud aislado](GAMING_READER_PREFLIGHT.md#c10--un-lector-compartido-y-admisión-de-dispositivos).
Validar ambas configuraciones en staging 0700 con archivos 0600
y guardar copia del par Gaming anterior. Verificar identidad y
alcance antes de habilitar el slot 3.

1. MASTER. Con admisión de mantenimiento vigente, recibir el par
   lector y preparar exclusivamente la unidad Gaming del slot 3.
   Confirmar en `/proc/self/mountinfo` el destino
   `/storage/.mnt/cloud/3`, el origen `gaming_crypt:`
   y el montaje de solo lectura. El perfil C10 fija
   `Cloud-Gaming-C10` como raíz remota. Ejecutar `sha256sum` sobre
   `/storage/.mnt/cloud/3/C10-GamingCloud-original.bin`
   y comparar con `4657d9701b3d8c19c5549074a78b91463d2ba05ef40b06bd2364ea5feab47267`.
   Tras cerrar lectores, renovar y reconectar únicamente el
   perfil Gaming. Comprobar de nuevo la huella y la ACL efectiva.
2. CLIENTE. En un único dispositivo autorizado, comprobar que
   Cloud entrega automáticamente la revisión aprobada del perfil
   lector Gaming. Comprobar origen, destino, solo lectura, huella y
   recuperación de acceso. Repetir la verificación desde MASTER
   tras la reconexión de CLIENTE. El permiso efectivo se acredita
   con ACL y scope, además del montaje de solo lectura. El permiso
   de edición no se concede para resolver acceso compartido.
3. Medición. Antes del `sha256sum` completo, usar un arranque frío
   del perfil Gaming del piloto y leer tres ventanas dispersas
   del fixture. El fixture está fuera del catálogo. Cotejar su
   huella por ventana con el original mediante el comando de
   abajo. Repetir en caliente, medir tráfico y comprobar que
   el primer acceso no materializa todo el archivo. Inyectar
   la desconexión solo en la ruta Gaming.
   Confirmar salida y liberación de la sesión antes de cualquier
   reapertura. El benchmark posterior usa C09-512 y C con
   Freedoom autorizado, D solamente si la latencia lo justifica.
   Reutilizar los artefactos C08/C09 y la medición del presupuesto
   conjunto C09. Medir también HTTP real, latencia, PSS/RSS, CPU,
   caché física y recuperación.
4. Si falla recepción, ACL, integridad o recuperación, cerrar
   el slot 3 y aplicar su rollback. Conservar cachés y el par
   anterior. Cotejar antes y después los montajes multimedia,
   sus binds y el estado de Tvheadend. No ejecutar el rollback
   sobre una sesión Gaming activa.

Esta secuencia sustituye la exclusión histórica del perfil
Gaming **lector** en CLIENTE para el piloto C10. La etapa de
recepción automática sigue pendiente de acreditar.

Ventanas C10 de 4.096 bytes para validar las lecturas parciales
antes de calcular la huella completa:

```bash
object=/storage/.mnt/cloud/3/C10-GamingCloud-original.bin
for block in 0 2816 7680; do
    dd if="$object" bs=4096 skip="$block" count=1 2>/dev/null | sha256sum
done
```

| Bloque | SHA-256 esperado |
| --- | --- |
| 0 | `abf93d2b14db375796fa8bc51616ee676f6a6ceb2e5c6bb8c49d637890ae78b7` |
| 2816 | `043be1549b4e0b6412be51ae0240eacd45132cfa1f6fdbe6843467a974308810` |
| 7680 | `0d843e9a892901e35c29247a47187bd93a71af2780b42bfc5e634f5d29866227` |

La autorización recibida para C10 cubre MASTER una vez acreditado
el perfil lector. El paso de CLIENTE queda como referencia de
compatibilidad y se omite de la ventana física por decisión del
mantenedor.

### C10-B · Sonda de aceptación

Usar solo tras acreditar el lector, enlazar el canal autorizado
y confirmar la ventana ya concedida para MASTER. La sonda no
arranca ni detiene unidades. El perfil lector fija
`Cloud-Gaming-C10` como raíz. La ruta que lee el dispositivo es
`/storage/.mnt/cloud/3/C10-GamingCloud-original.bin`. La ruta de
Ubuntu conserva el prefijo `Cloud-Gaming-C10/`.

Desde el candidato Cloud autorizado, ejecutar la sonda de
`partial` antes de calcular la huella completa, y repetir
`partial` en caliente. `--pid` acepta solo el proceso rclone de
ese montaje y añade PSS/RSS, CPU y memoria disponible en ambos
extremos. Conservar evidencia del origen FUSE, la ACL o el
grant efectivo, el estado multimedia y Tvheadend. La sonda
rechaza una ruta sin montaje Gaming de solo lectura.

```bash
export PYTHONPATH=service.cloud.masqelec:.
python3 -B -m tools.gaming_c10_master_probe probe --phase partial --pid "$GAMING_PID"
python3 -B -m tools.gaming_c10_master_probe probe --phase partial --pid "$GAMING_PID"
python3 -B -m tools.gaming_c10_master_probe probe --phase sha256 --pid "$GAMING_PID"
```

El subcomando `command` imprime argv de C09-512 o C para el
rclone separado. El supervisor autorizado debe suministrar
las claves Gaming mediante su custodia existente y exigir
readiness. Los límites de capacidad y reserva son entradas
del preflight físico. Comparar únicamente C09-512 y C con
directorios de caché Gaming propios y estado de los dos
montajes multimedia observado antes y después. Para
renovación/reconexión, confirmar primero que no hay sesión
Gaming activa y que el hash vuelve a coincidir después del
cambio. Si hay EIO, cerrar la sesión y comprobar el rango de
nuevo con la retención de descriptores a cero. Usar el
rollback exclusivo del slot 3 si falla. CLIENTE queda fuera
de la ventana.
