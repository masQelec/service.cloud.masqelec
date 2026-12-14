# C04–C05-A · Planificación persistente y preparación del daemon

## Qué queda persistido

`scheduler-v1/state.json` vive en el perfil local de Cloud. El directorio
privado usa 0700 y el estado 0600. Se escriben intentos y resultados mediante
reemplazo atómico y fsync del archivo y del directorio. Un intento interrumpido
queda como `running`; se vuelve a evaluar con las guardas del dominio al
regresar el propietario. Los fallos y aplazamientos guardan su motivo y
próximo intento. Solo el éxito explícito actualiza la última ejecución correcta.
Los ticks sin cambios y las observaciones idénticas omiten la escritura.
El estado corrupto se reconstruye de forma conservadora. Un esquema futuro
se conserva y Cloud utiliza temporalmente la planificación en memoria.
Un fallo de escritura durante la ejecución deja el trabajo pendiente de
reconciliar; no se presupone que los efectos externos se hayan revertido.

Se guarda boot ID, identidad PID + tiempo de arranque del proceso, versión,
huella de los ajustes relevantes, vencimientos y observaciones de ruta,
DNS, HTTPS, OAuth, presencia y salud de montajes. Durante el mismo boot se
usan plazos monotónicos. Entre boots el reloj civil solo permite conservar
intervalos ordinarios si transcurrió un tiempo no negativo. Ante una regresión
del reloj reevaluamos el trabajo con sus guardas. Los informes completados
son de ámbito boot. El cambio de versión o de configuración invalida los
resultados que dependan de esa versión o configuración. La devolución de
gaming se observa mediante el cierre acreditado de la sesión v1. Solo se
persiste una huella para diagnóstico, sin participar en la admisión.

Los trabajos ordinarios se serializan con un intervalo de diez segundos
entre despachos sujetos a esa pausa. Se admiten reintentos acotados por
backoff. Los journals de normalización y recuperación de storage, las
operaciones de integridad, el límite IPTV y la recuperación de una
transacción de firmware conservan sus propios controles. Las
comprobaciones sin journal pendiente de montaje siguen siendo ligeras.
La sonda real de salud FUSE continúa bajo el lease de v1; si no termina,
puede mantener BLOCKED.

La pérdida de enlace conserva el pendiente de storage. Volver a disponer
de ruta permite anticipar el reintento sin saltarse Retry-After. La
recuperación solo conserva un resultado terminal dentro del mismo boot
si la guarda de topología confirma los montajes vivos. La observación de
montajes parciales o ausentes vuelve a dejar pendiente la recuperación,
sin desmontar FUSE ni iniciar tareas fuera de los fences de C02. DNS y
HTTPS se reevalúan en el siguiente plazo si la ruta no cambia. Un montaje
presente sigue sin acreditar salud.

## Puntos de integración

- Biblioteca y STRM. El escaneo de inicio y el periódico comparten un
  único vencimiento. El éxito requiere la finalización confirmada por
  Kodi o una verificación DB/FS sin diferencias cuando corresponda.
  La sincronización distingue un catálogo verificado sin cambios de
  un sync fallido. Cuando el catálogo cambia, queda pendiente el escaneo.
  La limpieza conserva las guardas de reproducción, almacenamiento y
  catálogo. La publicación MASTER requiere éxito del publicador.
- PVR. Vencimiento compartido para el ciclo completo. El ajuste de
  arranque y el periódico conservan su independencia. Las pasadas de
  límite IPTV conservan su frecuencia de seguridad y su lock común.
- Firmware. Solo se calendariza el descubrimiento después de comprobar
  la recuperación de transacciones. El estado del dispositivo y la
  versión del addon invalidan un resultado anterior. El journal conserva
  la autoridad sobre candidatos, instalación y recuperación.
- Catálogo inicial y montajes. La demanda de bootstrap y los diarios
  existentes siguen siendo decisivos. El mantenimiento programado no
  oculta un catálogo perdido ni una recuperación de montaje pendiente.

## C05-A · Límites y propietarios de partida

La [migración C05-B en laboratorio](CLOUD_DAEMON_LAB.md) actualiza
el propietario efectivo de los trabajadores headless. Esta tabla conserva
el mapa previo a la migración.

El planificador, las observaciones existentes de conectividad/montajes,
el cálculo de reintentos y el coordinador gaming v1 cargan sin Kodi.
`Schedule` recibe relojes, identidad de arranque/proceso, un almacén
local y callbacks. `Retry` recibe una función de checkpoint. Kodi
sigue aportando sus operaciones a través del servicio actual. El daemon
futuro adoptará esas interfaces y debe adquirir el mismo lock de servicio
antes de iniciar trabajadores. El puente Kodi invocará únicamente operaciones
Kodi. El traspaso de OAuth exige entregar el fence y acreditar que los
escritores anteriores terminaron; solo entonces podrá iniciar el escritor
nuevo. La preparación actual conserva propietarios, locks y unidades.

| Trabajador (inventario C01) | Propietario actual | Propietario futuro propuesto | Dependencia Kodi | Riesgo | Fase de extracción |
|---|---|---|---|---|---|
| Orquestación y cierre O01/O34 | Servicio Cloud y controlador v1 | Daemon con el mismo lock, puente Kodi y controlador v1 | Monitor actual | Doble propietario o salida interrumpida | Interfaces C05-A; activación posterior |
| Identidad, informes y alertas O02/O06/O22/O23 | Cloud | Daemon para cola/traslado, puente para recopilar datos Kodi | Parcial | Duplicar envío o perder pendientes | Adaptador posterior |
| PVR O03–O05/O25/O29 | Cloud y prestart Tvheadend | Daemon para observación/planificación; puente para RPC; prestart TVH conserva su dueño | RPC, preferencias | Grabaciones y transacciones | Tras probar la exclusión |
| Bootstrap, STRM y catálogo O07–O09 | Cloud | Daemon para descargas; puente para ventanas Kodi y validación de DB | Parcial | Aplicar un catálogo desfasado | Separar transporte de aplicación |
| Legacy, normalización, storage, cutover y sonda O10–O13/O21/O28/O30 | Cloud y unidades externas | Daemon para planificación; las unidades y el recuperador mantienen su propiedad | Idle de Kodi en guardas de aplicación | FUSE bloqueado y transacciones activas | Observación C05-A; migración posterior |
| OAuth y transporte compartido O14/O15/O26 | Cloud con fence por cuenta | Daemon como escritor único; el transporte sigue al dueño de la operación | Adaptadores de flags y perfil | Escritores simultáneos | Traspaso exclusivo posterior |
| Ajustes y diagnóstico O16/O27/O33 | Cloud/Kodi | Puente Kodi | Directa | Repetir cambios de interfaz | Permanece en Kodi |
| Limpieza y escaneo O17–O20 | Cloud/Kodi | Puente Kodi; vencimientos a cargo del daemon | RPC y callbacks | Cancelación asíncrona | Mantener ejecución junto a Kodi |
| Firmware y acciones de reinicio O24/O31/O32 | Cloud y mecanismos de firmware existentes | Daemon para descubrimiento; puente Kodi para UI y consentimiento | Parcial | Actualización o reinicio incompatible con gaming | Después de validar recuperación |

El protocolo v1 publicado y su candidato C03-R siguen siendo la referencia
de EmuELEC. `CLOUD_RESOURCE_UNVERIFIED` continúa vigente. La activación de
un daemon, el IPC nuevo y la transferencia de OAuth/montajes requieren una
fase y una prueba conjuntas.

## Validación y reversión

Laboratorio local. Se ejecutaron 14 casos nuevos y 121 regresiones
seleccionadas, incluidas 34 de firmware con el modo de laboratorio
seleccionado solo dentro de Python. La comparación ampliada contra el SHA
base reprodujo los fallos heredados de configuración de firmware y de
fixtures PVR que no proporcionan `refetch`. Se mantiene el 801/800 de
logs ya acreditado en C03-R. La evidencia local está en
`/home/ubuntu/GitHub/cloud-lab/C04-C05A/evidence`.

Para abandonar esta rama en laboratorio, partir de C03-P
`c249255ff46fb528651d63a1f5c0b75ae2bf1840`. Ante un eventual despliegue
autorizado, terminar la sesión y confirmar el retorno de Kodi antes de
reinstalar exclusivamente el código del paquete C03-R verificado por
SHA-256 `1c8a0633d45f1b297a59c79c546b18d4a2d11012b41c817f150292afd95461fd`.
C03-R ignora el directorio nuevo del planificador, que se puede archivar
para diagnóstico. Conservar configuración, journals de montajes, OAuth y
estado de coordinación. En esta fase solo se generaron commits locales.
