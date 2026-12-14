# Estado de coordinación Cloud / EmuELEC

2026-12-14 · **C02–C03 PARTIAL · laboratorio**.
Base 21 Cloud 2.3.36, 42f20048dd7731e04d3fc3ff14c8851e098616e9.
Overlay de referencia 2.3.36.1, 6ebd7e3fdabd1286ffcd853ccd9a4fcf18aba226.
La causa específica del incidente físico R12 sigue sin demostrarse.

| Referencia | SHA |
|---|---|
| Contrato v0 histórico | 36610e17f014cb4854295989c1cde38d0e35aaab |
| Contrato v1 inicial | 673587c973b9b811b36fdaf11b756d6b760cdb31 |
| Contrato v1 y fixtures consolidados | e9b1a1c7e90c56c1dfdd2dcf87c9eb96ec62664e |
| Implementación C02/C03 | 2f1878af323565b6576bf98af3c3f1993fe39ddf |

## C02 · Offline y recuperación

PASS local del worker único, pendiente conservado tras fallo, enlace ausente
sin transferencia, reaceleración al regresar una ruta, jitter y backoff, y
Retry-After de 429/503 que prevalece sobre una reconexión. La preparación
HTTP corre con plazo de proceso fuera del fence escritor. Se revalidan
guards legacy/v2 y escritores antes de aplicar. Los montajes vivos
completos se preservan; si son parciales, se mantiene pendiente sin
reescribir configuración compartida ni reiniciar FUSE. El controlador
distingue enlace, ruta, Internet al origen auditado, DNS, HTTPS, OneDrive,
OAuth y topología/salud. Desconocido o caducado nunca acredita acceso.
El estado de salud es una observación reciente de lectura, no una
garantía futura ni un reemplazo de las protecciones de limpieza.

El worker de reconexión se ejecuta en segundo plano después de las
guardas de arranque existentes. La recuperación de DNS/HTTPS sin cambio
de ruta se intenta en el próximo plazo de backoff; no se añadió un
monitor de todos los destinos remotos. La reconciliación automática
de montajes parciales con consumidores, y su comportamiento físico,
requieren pruebas posteriores. C02 no reescribe los mantenimientos sin
relación con este flujo.

## C03 · Drenaje y sesiones

PASS local de admisión por flock, sesión/boot en /run, autenticación UID 0,
supervivencia de la exclusión a la salida de Kodi, cancel/confirm/release
idempotentes y recuperación condicionada a Kodi presente y cgroups gaming
vacíos. El controlador v1 no inicia ni detiene servicios. Una sonda
FUSE usa un proceso lector aislado y un turno único heredado. Si el caller
agota su plazo, solicita cancelar solo ese proceso, conserva el lease
hasta su salida y no puede crear una segunda sonda. Los registros privados
muestran trabajador/hilo/fase, lease, edad, cancelación y PIDs registrados
sin argv. Se registran los procesos de sondas y descargas auditadas; el
inventario no afirma cobertura universal de hijos o entradas ajenas.

Los trabajos Cloud aplazables se difieren. Fases críticas activas y
trabajos asíncronos Kodi cuya finalización no puede probarse bloquean la
preparación. Los 15 segundos son un objetivo: superar el plazo devuelve
BLOCKED cuando existe actividad. La terminación incierta puede requerir
recuperación del proceso Kodi antes de volver a probar; no se retira la
protección por vencer el tiempo. Tvheadend, SSH, BlueZ, grabaciones y las
unidades FUSE quedan bajo las guardas ya existentes. No certificar aún
interoperabilidad con el supervisor real ni flujos privilegiados ajenos
a los participantes cubiertos.

## Validación y rollback

- 183 pruebas dirigidas, 182 PASS y 1 FAIL también reproducido en
  42f20048 sin cambios (conteo de líneas de log 801/800). Incluyen las
  53 pruebas históricas de quiesce/fences/normalización/alertas, todas
  ejecutadas nuevamente por impacto de las dependencias.
- 111 pruebas de firmware PASS con el modo de laboratorio seleccionado
  solo dentro del proceso de pruebas, sin cambiar el flag del checkout.
  Con la política predeterminada de desarrollo, las mismas 20 aserciones
  y 68 errores de setup ocurren también en la base. No se cuenta ese
  preflight de configuración como una batería de aceptación.
- 8 fixtures validados con JSON Schema 2020-12. Contrato v0 histórico
  sigue siendo propuesta. v0 del overlay es una CLI diferente y no toma
  control de sesiones v1.
- ZIP local reproducible 2.3.36.2-lab; XML de laboratorio difiere solo
  en la versión respecto de la fuente. No se instaló. Preservar el
  paquete realmente instalado y su configuración/journal; recuperar
  la sesión y comprobar Kodi, Tvheadend y los montajes antes de revertir.
  Backups históricos 2.3.36 de firmware, 2.3.35 de perfil y 2.3.36.1
  de laboratorio verificados por hash; no intercambiarlos ni usar una
  restauración completa como sustituto de un rollback de código.

## Siguiente paso

Revisión de Cloud y autorización separada para publicar el contrato.
EmuELEC debe adaptar la puerta de dos FUSE al tipo de fuente,
usar READY de sesión/boot propios y conservar recuperador y gates PVR.
Después se propone un piloto coordinado único, sin atribuir de antemano
a FUSE el DRAINING histórico. CLOUD queda bloqueado hasta verificar
recursos remotos concretos y las pruebas NG/NE no se han realizado.
No se iniciaron C04 ni C05.

[Contrato](gaming-v1/README.md) · [Traspaso](gaming-v1/EMUELEC_HANDOFF.md).

## C03-R · consolidación incremental

**PARTIAL**, listo para revisión de contrato y piloto futuro condicionado.
Contrato v1 definitivo LAB `2ebff0c03f72b4db86480283e52c54ee202aa9da`.
Implementación `d8f9273039597c76dc73160ca0a3f8724056dd71`.
Se mantienen el wire format y las operaciones v1. El estado GAMING se
reconcilia solo con una nueva InvocationID de Kodi y cgroups gaming
vacíos. Se cubrió la caída del controlador, la retirada interrumpida,
y la identidad de sesión/boot con mocks. Las sondas FUSE nuevas se
omiten sin ruta; una sonda no cancelable ya admitida puede bloquear
indefinidamente con FUSE_CHILD_STILL_ACTIVE. Cancelar permite desistir
sin cerrar Kodi y el lease solo se libera con la salida real. El
staging de firmware y las transferencias rclone de Cloud ampliaron la
traza y herencia del lease. Los fences existentes de OAuth permanecen.

Se ejecutaron 6 pruebas nuevas y 61 regresiones afectadas, todas PASS.
Se reutiliza la evidencia no afectada de C02/C03. El fallo 801/800 de
logs reproducido en la base permanece registrado, sin cambiar la
expectativa. Sin pruebas físicas. Se preparó el candidato reproducible
2.3.36.2-lab C03-R. CLOUD_RESOURCE_UNVERIFIED y la causa concreta de R12
siguen abiertos. La rama puede revisarse localmente; su push requiere
autorización explícita de Carlos.

[Traspaso](gaming-v1/EMUELEC_HANDOFF.md) ·
[Prompt del consumidor](gaming-v1/PROMPT_CODEX_EMUELEC.md) ·
[Preparación NG y rollback](gaming-v1/NG_PILOT_R03.md).


## C03-P, C04/C05 y C07 · actualización documental

2026-12-14. C03-P PASS remoto verificado: feature/emuelec-coordination
publicada en c249255ff46fb528651d63a1f5c0b75ae2bf1840. Las referencias
anteriores a push pendiente son históricas. Contrato v1
2ebff0c03f72b4db86480283e52c54ee202aa9da e implementación
d8f9273039597c76dc73160ca0a3f8724056dd71 permanecen fijados para el piloto.
No modificar su candidato ni iniciar una ventana sin coordinación.

C04-C05A y C05-B PASS LAB según informes del operador, no verificación
independiente de commits locales. Rama feature/cloud-persistent-daemon,
HEAD C05-B c16d5767b613dba5d86b67ace17692c9e7d9b47f. Daemon mínimo:
planificación, conectividad, observación y reintentos de precondiciones.
Recuperación efectiva de montajes, OAuth y transferencias aún pendientes
de migración. C05-B comunicó 12 pruebas nuevas y 34 regresiones PASS;
persisten fallos heredados registrados. Unidad candidata sin validación
física NG/NE. No se repiten pruebas para esta entrega documental.

C07 diseño acordado: [Cloud Gaming — almacenamiento y catálogos](CLOUD_GAMING_ARCHITECTURE.md),
commit documental 83533ccb861b05871a07d3063df98e9afc0ca5e1.
Cuenta de laboratorio OneDrive Personal 5 GiB autenticada y vacía según
informe del operador; cuenta definitiva 5 TB futura. Tercer montaje
opcional, privacidad del contenido con nombres visibles y claves
independientes; MASTER autoridad de gestión, acceso de CLIENTES pendiente
de diseño seguro. Scraping centralizado MASTER, ZIP por plataforma,
manifiesto, recursos gráficos incrementales, caché local y cero escaneos
remotos durante navegación. Formato de intercambio aún no acordado.

Próximo paso: importar únicamente la documentación en la rama local
C05-C/C07-A, preservar WIP, adaptar almacenamiento y propiedad del daemon;
coordinar el formato C07-B con EmuELEC. No cambiar contrato v1 publicado.
Bloqueos: CLOUD_RESOURCE_UNVERIFIED, FUSE_CHILD_STILL_ACTIVE, causa
específica R12, verificación de identidad Gaming, acceso seguro de
clientes y piloto físico conjunto. Rollback de esta entrega: no importar
el documento o revertir únicamente sus cambios documentales; no afecta
a ningún artefacto ni configuración de dispositivo. Sin despliegue,
producción ni cambios del consumidor.


## C07-A3 / B2 y revisión de permisos — 2026-12-15

Según informe Codex, HEAD local 574362aded776712a260607c40bb440180637af0:
PASS físico de arranque Type=notify, rclone 1.52.2, FUSE lector slot 3 y
rollback; dos FUSE multimedia y cuatro binds preservados. Las identidades
de las tres cuentas y parámetros crypt fueron cotejados en C07-A2.
Respaldo local cifrado y restauración PASS; copia externa pendiente.
Subida sintética rechazada con unauthenticated, causa no acreditada.
SHA-256 de lectura física de objeto existente y renovación OAuth pendientes.
Al cierre, slot 3 retirado y arranque permanente deshabilitado. Catálogos:
borrador y fixtures fijados en 5320f19, pendientes de acuerdo con EmuELEC.

Corrección explícita del operador: Ubuntu es único escritor de OneDrive
Gaming; MASTER y CLIENTES solo leen. No exigir escritura remota en MASTER.
La generación de metadatos permanece en MASTER; entrega autenticada a
Ubuntu para validación, firma y publicación automática es la propuesta
de integración. No distribuir credenciales administrativas a lectores.
Verificar permisos reales además del flag read-only. No confundir rechazo
de escritura con prueba concluyente del alcance OAuth.

Arquitectura actualizada en 04b309dc1afc7931a70efe66d138c9818e2437b3.
Próxima prueba: objeto sintético escrito desde Ubuntu, lectura y SHA-256
desde MASTER con autorización física separada, segregación de credenciales,
renovación natural y rollback slot 3. No repetir intento de subida MASTER.
No modificar producción ni candidatos congelados.


## C07-B — corrección de distribución (2026-12-15)

Arquitectura revisada por el operador: OneDrive Gaming contiene ROMs,
BIOS y ports; Ubuntu único escritor de OneDrive. MASTER genera scraping,
gamelist, metadatos y media localmente y Cloud publica paquetes de
catálogos en masQelec/cloud.masqelec. CLIENTES sincronizan desde GitHub,
no OneDrive. La propuesta anterior de que Ubuntu recogiera y publicara
metadatos en OneDrive queda sustituida; no implementar ese transporte.

Referencia canónica: CLOUD_GAMING_ARCHITECTURE.md,
commit 216a701ae6ffaa0577e02797b4e97c814c10b5b9.
Se comprobó core_catalog.py en rama 21: catalog.zip, catalog.version,
UTC y SHA-256. Reutilización dirigida del sistema existente, conservando
aislamiento de multimedia. Rutas Gaming, adaptación de EmulationStation,
publicador autorizado, distribución de media y presupuesto pendientes.

Al abrir EmulationStation: escaneo LOCAL/USB y lectura de catálogo
CLOUD local. Nunca escanear ni comprobar cada ROM remota en CLIENTES.
MASTER reconcilia inventario de forma incremental y acotada; se propone
inventario de cambios generado en Ubuntu. OneDrive se consulta para
descarga de recursos concretos con ruta conocida y reconciliación
administrativa necesaria, no para sincronización de catálogo ni navegación.
La métrica es tráfico real; rclone puede consultar metadatos de rutas.

Actualizar borrador de C07-B con EmuELEC antes de implementar. Validación
C07-A4 no cambia: escritura Ubuntu, lectura MASTER, integridad,
credenciales lectoras, renovación natural y rollback. Sin despliegue,
pruebas físicas nuevas ni cambios de código o de cloud.masqelec.


## C07-B — exclusión de vídeos de presentación (2026-12-15)

Decisión del operador: eliminar los vídeos de presentación de
EmulationStation del alcance de Cloud Gaming. Sin scraping, paquetes,
publicación, descargas, URLs de streaming, montajes ni caché de vídeos.
Mantener gamelist, carátulas, capturas, logos y demás imágenes estáticas
autorizadas, distribuidas por GitHub y consumidas localmente.
Coordinar la desactivación de previews y temas con EmuELEC. No eliminar
archivos personales ni afectar vídeos propios de juegos o Kodi.

La decisión sustituye las propuestas de vídeos opcionales o bajo
demanda. Arquitectura actualizada en
ff9c26500acd324f3b265dc701eed990a262a7e7.
No desarrollar infraestructura de vídeo. Sin cambios funcionales,
pruebas físicas ni modificaciones en producción.
