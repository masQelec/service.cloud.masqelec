# Estado de coordinación Cloud / EmuELEC

## R32-FIX3/FIX4 — catálogo persistente y rendimiento

Cloud acepta la arquitectura persistente incremental. La optimización reutiliza
la vista autenticada en pin y catálogo nativo, conserva la verificación de
identidad editorial y añade status, view condicional y changes de una transición
local sobre gaming-navigation/1. Sin cambios incompatibles ni timeouts.
La publicación de deltas remotos y la adopción del consumidor requieren
coordinación. MASTER NG físico pendiente; producción HOLD.
Ver [R32_CLOUD_PERFORMANCE](../../R32_CLOUD_PERFORMANCE.md).

## R26-N23-G11-C-FIX1 — readiness FUSE real

MASTER NG con EmuELEC 1.0.46 llegó a handoff, pero INIT abortó por
max_read 0 vs 131072. Cloud deja negociar el runtime, exige metadata
POSIX antes de READY/PREPARED y revalida worker/mount antes del handoff.
OFFERED sin attach se puede cancelar con prueba de salida y retiro seguro;
si cleanup falla se conserva el journal. Base 21 GM-R01-C1-FIX2.
Sin nuevo contrato, runtime, catálogo ni cambios EmuELEC. No se reclama
ejecución física Galaxy; repetir piloto MASTER NG, NE y clientes HOLD.
Ver [R26-N23-G11-C-FIX1](../../R26_N23_G11_C_FIX1.md).


## R26-N23-G9D/G10 — candidato MASTER NG, sin distribución

Runtimes NG/NE G9B6 reutilizados por SHA256; NG FUSE sintético físico G9B7
acreditado antes de esta integración. Proveedor E2/G8C conectado al dispatcher
y worker existentes, sin capacidad por defecto. Marker volátil requiere
MASTER NG y catálogo autenticado; no habilitar hasta ventana conjunta.
224 pruebas dirigidas: 222 PASS, 2 FUSE omitidas. Regresión completa Ubuntu
pendiente; fallo de sockets reproducido en base del entorno restringido.
Metadata launch/download=false; descarga nativa y NE físico HOLD.
Pendientes homologación de namespace, caché/DVR, watchdog, pérdida de conexión
y recuperación con el consumidor real. Ver [G9D/G10](../../R26_N23_G9D_G10.md).


## R26-N23-G8B · candidato asíncrono (2026-12-30)

G8A integrado: preparación/cancelación en trabajador compartido, vista
nativa interna autenticada, prueba candidata PID/namespace y watchdog de
lecturas, reserva de espacio existente. 183 pruebas distintas superadas,
2 FUSE omitidas. Sin grant público. Pendientes contrato explícito de vista,
IPC conjunto, namespace/FUSE físico, recuperación por bloqueo de kernel
y aislamiento de caché frente a DVR. No instalar ni publicar.
Ver [G8B, evidencia y límites](../../R26_N23_G8B_RUNTIME.md).

## R26-N23-G8A · candidato interno owner nativo (2026-12-30)

G7 activación firmada real Ubuntu PASS, revisión 17 (3490/3489 ROM).
G8A añade ciclo de reserva en el diario mixed, worker FUSE existente,
lease y retiro con prueba de ausencia, guardas frente al IPC antiguo.
Sin grant público ni homologación física. Pendientes preparación asíncrona,
negociación de vista, prueba de attach por namespace, watchdog, aislamiento
de caché respecto a DVR y pruebas conjuntas.
Ver [G8A, evidencia y límites](../../R26_N23_G8A_OWNER.md).

## R26-N23-G7 · candidato de integración nativa (2026-12-30)

EmuELEC E2: `84f808d9e50a3f06239ffcc77dca3d7f9c8b4a3b`, master, 1.0.44.
G6: candidato firmado local, revisión 17, `2ffc6bdac44635ff136fa0f0cb7115329371d84c`;
última revisión publicada observada: 16, `c26a08fcf1329f52375310d9553d97ad077ce2af`.

G7: activación atómica autenticada en laboratorio y validación de peticiones E2.
Quedan pendientes la prueba del candidato real en Ubuntu, las reservas FUSE,
attach, release y recuperación histórica. Capacidad nativa desactivada.
No se autoriza instalación física, publicación, descarga nativa, homologación NE
ni ejecución Cloud de SMG.

Ver [ACK y condiciones pendientes](../../R26_N23_G7_ACK_EMUELEC.md).

## R30 · cierre funcional MASTER NG 2026-12-29 (vigente)

Cloud 2.3.43 RC19 FIX1, commit funcional
`60506b5a65f77398626e064c70a1f155e97d8b9e`, ZIP SHA256
`0a264549cefbc78dd93badf5a53333e5a74ec16f611eb26f4d3d2b41e4b5d6ee`;
342/342 ficheros instalados iguales al ZIP. EmuELEC 1.0.40,
`10375ba63f2568031e561dc758c8403e74aa1122`. R30-D8-FIX2: rol MASTER,
`gaming-download/1` y `navigation-admission/1` negociados en vivo,
`production=false`; backend persistente activo y ocho montajes RO
observados. El operador confirma descarga, cancelación, pausa/reanudación
manual, ejecución USB, pausa automática durante otro juego y reanudación
al volver a EmulationStation. Aceptación funcional MASTER NG; piloto
privado activo en observación. No equivale a homologación NE ni de
recuperación por corte, integridad final independiente, offline o estrés
multimedia concurrente. Sin autorización de producción o CLIENTES.

La selección de USB, instalación, escritura, cola, deduplicación local
sobre Cloud, ejecución, últimos juegos y partidas son de EmuELEC.
Cloud conserva catálogo, manifiestos, transporte, integridad, admisión
y disponibilidad. No modificar EmuELEC desde Cloud.

R26-N14-A2: regresión dirigida del importador y nueva herramienta
de laboratorio PASS (20 superadas, 2 omitidas C13/1); los ocho lotes
reales privados todavía requieren ejecución en Ubuntu. No publicar
sin verificar datos, generación viva y autorización editorial específica.

Ver [cierre, evidencias, límites y procedimiento de continuidad](../../R30_MASTER_NG_CLOSE_2026-12-29.md). El nuevo HEAD documental
no sustituye la referencia funcional ni el ZIP acreditado.

## R20 · arcade-cache/1 RC18 / EmuELEC 1.0.16

Contrato R20-E/F aceptado bilateralmente el 25/12/2026:
[arcade-cache/1](gaming-mixed/ARCADE_CACHE_V1.md). R19 cerrado en MASTER
NG con RC17 + EmuELEC 1.0.15. El cuello de botella físico arcade es la
lectura aleatoria de ZIP vía FUSE (3countb.zip: 32 lecturas remotas
26,186 s; repetición 23,763 s; lectura local 0,005 s; copia secuencial
7,550 s). No equivalen al tiempo de primer fotograma.

RC18 implementa preparación asíncrona bajo demanda, archivos arcade
ZIP y dependencias ZIP autorizadas, cache_digest independiente de
content_digest, pins de reserva y compatibilidad histórica. Se conserva
la seguridad de los montajes existentes, sin nuevo servicio, FUSE,
caché de EmuELEC ni cambios de catálogo. Los plazos IPC permanecen
20 s por operación; el límite total de preparación es 900 s y el
umbral de inactividad FETCHING 120 s. Validación sintética local y
regresión Ubuntu obligatoria antes de empaquetar. Homologación física
conjunta pendiente; CLIENT_ROLLOUT=NOT_AUTHORIZED.


## R19 · recuperación histórica RC17 / EmuELEC 1.0.15

Contrato bilateral aceptado: [historical-recovery/1](gaming-mixed/HISTORICAL_RECOVERY_V1.md)
sobre gaming-mixed/1. Incidencia física en MASTER NG RC16 + EmuELEC 1.0.14:
journal de reserva USB de un boot previo; Cloud NORMAL sin sesión principal,
reconcile ordinario no acredita ausencia. RC17 añade verificación de
ausencia no destructiva, explícitamente negociada, solo en Direct, sin
sesión GAMING nueva. Se conserva el journal ante toda incertidumbre.
RC17 preparado sobre RC16 71e803226f64b998de9d161d9b25a60d2ace7236;
instalación y homologación física conjunta todavía pendientes.
CLIENT_ROLLOUT=NOT_AUTHORIZED.


## Decisión vigente 2026-12-20 · scraping y USB

Esta sección prevalece sobre decisiones históricas incompatibles de este documento.
Cloud 2.3.39 / EmuELEC 1.0.13; coordinación issue #8.

- USB y GamingCloud son los únicos orígenes visibles. LOCAL es almacenamiento técnico y mecanismo interno.
- ScreenScraper predeterminado; exclusivamente EmuELEC MASTER realiza scraping integrado, tanto USB como GamingCloud. CLIENTES no realizan scraping integrado ni reciben credenciales. Cloud no gestiona proveedores.
- USB independiente y offline: gamelist.xml nativo, rutas relativas, imágenes locales, raíz configurable, identidad persistente, ROMs compatibles, partidas y save states en USB. Se admiten bibliotecas preparadas externamente sin firma ni formato propietario. No cambiar IPC de admisión USB por esta decisión.
- GamingCloud: Ubuntu RW, MASTER/CLIENTES RO. Cloud MASTER inventaría; EmuELEC MASTER enriquece y exporta C13; Cloud integra, autentica, firma y publica; CLIENTES sincronizan incrementalmente y consumen caché local persistente de imágenes. REMOTE_READ y partidas locales. Sin vídeos.
- Redistribuir únicamente metadatos e imágenes cuya licencia y condiciones del proveedor lo permitan; pendiente acreditar permiso antes de publicar contenido de ScreenScraper.
- Ocho campos editoriales opcionales acordados; C13 incremental acordado bilateralmente; lector Cloud implementado en desarrollo, integración conjunta pendiente. Sin nuevos motores/ports, sin Codex, sin instalación MASTER NG hasta candidatos coordinados. Regresiones y validación física pendientes.


### C13 incremental — acuerdo bilateral

EmuELEC 1.0.13 (`7eda7df8`) propone un delta editorial por gc-id y revisión de recurso. Cloud confirma el diseño y fija los detalles pendientes en [C13 incremental](gaming-mixed/C13_INCREMENTAL.md). [ACK EmuELEC](https://github.com/masQelec/service.cloud.masqelec/issues/8#issuecomment-7895363329): acepta revisión opaca, marcador v2 separado, medios SHA, ACK terminal, merge parcial y consulta de rol. Una entrega pendiente global en el inbox; no sustituir marcadores ni ACK ajenos. Lector Cloud de C13 v2 implementado, 20/20 pruebas dirigidas PASS en snapshot de código GitHub: navegación (6 nuevas + 6 previas), contrato editorial (2), rol autónomo (6). Pendiente control del consumidor efectivo, validación conjunta y publicación real autorizada; no habilitar distribución de contenido del proveedor sin acreditar derechos. La capability del candidato no está instalada. Sin instalación física.

### Regresiones dirigidas Cloud 2.3.39

- `4c61cf9`: 54 pruebas PVR/arranque/R46 PASS en Ubuntu (30+7+17), según salida aportada por Carlos.
- Firmware: 895 pruebas en modo laboratorio solo dentro del proceso Python, 843 PASS y 52 errores `INVALID_BOOTSTRAP_RESOURCE`. El PEM y los cuatro manifest.json/manifest.sig NG/NE del checkout tenían modo 0664. Tras corregir esos cinco archivos a 0644, los cuatro módulos afectados pasaron 57/57 (incluidos los 52 previos). Cobertura acumulada de las 895 pruebas: PASS; no se repitió la batería completa. `RUNTIME_ENABLED=True` restaurado al salir de la prueba; sin cambios de firmware, bytes de claves ni controles de confianza. Preparar futuros checkouts/ZIP con permisos no escribibles por grupo/otros; Git no conserva este bit de permisos.
- Las pruebas físicas y la consolidación final siguen pendientes.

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

## Continuidad de C02–C03

C03-P publicó el contrato en la rama de desarrollo.
EmuELEC debe adaptar la puerta de dos FUSE al tipo de fuente,
usar READY de sesión/boot propios y conservar recuperador y gates PVR.
Después se propone un piloto coordinado único, sin atribuir de antemano
a FUSE el DRAINING histórico. CLOUD queda bloqueado hasta verificar
recursos remotos concretos y las pruebas NG/NE no se han realizado.

[Contrato](gaming-v1/README.md) · [Traspaso](gaming-v1/EMUELEC_HANDOFF.md).

## R18 · Compatibilidad de Cloud con NG

La inspección de solo lectura cotejó los 189 archivos versionados del
addon efectivo 2.3.36.1 con `6ebd7e3fdabd1286ffcd853ccd9a4fcf18aba226`
y su respaldo histórico. Los archivos adicionales eran bytecode
generado. Kodi veía dos raíces rclone de solo lectura y cuatro binds,
con marcador y journal `active`. Los binds compartían dispositivo y
fuente con su raíz y tenían `fsroot` en `/tvshows` o `/movies`.
La captura mantuvo boot ID, Kodi, Tvheadend, BlueZ, SSH, HDMI y montajes.

El arranque con ese estado usa la supervisión v2 y conserva las raíces
y binds sanos. El primer cutover vuelve a comprobar la topología legacy
antes de instalar la unidad y el drop-in de recuperación. El motor
revalida bajo el lock de transacción antes de cambiar montajes. La
supervisión de ACTIVE y la recuperación de una transacción interrumpida
conservan sus propias guardas.

El candidato de coordinación R18 usa versión 2.3.36.3 para distinguirlo
del overlay NG 2.3.36.1, del paquete C03-R 2.3.36.2 y de producción.
Gaming v1 conserva el contrato y el bloque LOCAL/USB. La inspección y
los resultados LAB preparan el piloto, cuya instalación y ciclo físico
requieren una ventana autorizada. El rollback conserva la topología y
restaura solo el addon 2.3.36.1 cotejado con NG por hash después de
reconciliar la sesión y cualquier transacción.

El catálogo firmado sigue disponible localmente en LAB. El piloto de
catálogo requiere jsonschema en el destino y el invocador del hook
CLIENT. El lanzamiento remoto conserva `CLOUD_RESOURCE_UNVERIFIED`.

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
siguen abiertos. C03-P confirmó el push de la rama de desarrollo en
`c249255ff46fb528651d63a1f5c0b75ae2bf1840`.

[Traspaso](gaming-v1/EMUELEC_HANDOFF.md) ·
[Prompt del consumidor](gaming-v1/PROMPT_CODEX_EMUELEC.md) ·
[Preparación NG y rollback](gaming-v1/NG_PILOT_R03.md).

## C04–C05-A · planificador local y preparación del daemon

**PASS de laboratorio para el alcance implementado.** Rama
`feature/cloud-persistent-daemon`, base C03-P
`c249255ff46fb528651d63a1f5c0b75ae2bf1840`, implementación local
`9d5b9f01370b128e706a037ef83035f4b231e77c`. Contrato publicado
`2ebff0c03f72b4db86480283e52c54ee202aa9da` e implementación v1
`d8f9273039597c76dc73160ca0a3f8724056dd71` preservados.

Estado versionado y atómico para la planificación, vencimientos, intentos
interrumpidos, aplazamientos, observaciones y tiempos de recuperación de
storage. Los reinicios de Kodi conservan los vencimientos y la autoridad
de sesiones sigue en v1. C05-A preparó las interfaces y el mapa de
propietarios sin transferir trabajadores. 14 casos nuevos y 121
regresiones dirigidas PASS. Consulta la [planificación, mapa de
extracción y rollback](PERSISTENT_SCHEDULER.md).

Los fallos adicionales de la ejecución ampliada también aparecen en su
base. La validación entre Kodi/daemon en NG, la prueba EmuELEC conjunta,
`CLOUD_RESOURCE_UNVERIFIED` y la causa del DRAINING histórico siguen
pendientes. El candidato C03-R permanece intacto. Siguiente paso:
revisar la rama local y acordar una única ventana para validar reinicio
de Kodi, gaming LOCAL/USB y retorno manteniendo el dueño actual.

## C05-B · Backend Cloud independiente

**PASS LAB** para el backend headless, su selector y la separación de
propiedad. Implementación `926863a6fd00bb80a29a273692a484b540c1d087`
en `feature/cloud-persistent-daemon`. Se mantienen la referencia C03-P
`c249255ff46fb528651d63a1f5c0b75ae2bf1840`, el contrato v1 publicado y
el ZIP C03-R del piloto.

El daemon asume planificación headless, conectividad, observación de
montajes y reintentos de precondiciones. Kodi conserva su frontend,
sus mutaciones y la propiedad OAuth. El backend usa IPC Unix de lectura
y el controlador v1 mantiene la autoridad de sesiones y recuperación.
Modo addon sigue siendo el predeterminado. El backend seleccionado no
se sustituye automáticamente en caso de caída.

46 pruebas dirigidas PASS. Ver [propietarios, unidad candidata, medición
LAB y rollback](CLOUD_DAEMON_LAB.md). Activación real y validación física
NG/NE pendientes. `CLOUD_RESOURCE_UNVERIFIED` y el bloqueo por una
sonda FUSE no cancelable permanecen vigentes. Antes de probar este
backend en NG sigue pendiente acreditar el consumidor v1 y cerrar el
piloto conjunto con C03-R.

## C05-C / C07-A · Cuenta Gaming opcional

**PASS LAB** para el layout de dos/tres cuentas, el adaptador aislado
de recuperación y la prueba criptográfica local con contenido sintético.
**PARTIAL** para la integración MASTER real. Implementación
`685c658e32d3657fcf1803dfcdb075afbdaa44b0` en
`feature/cloud-gaming-storage`, desde C05-B
`c16d5767b613dba5d86b67ace17692c9e7d9b47f`.

Cuenta Gaming verificada por lectura, 5 GiB y 0 B usados. Candidato
privado Ubuntu preparado con wrapper crypt y claves independientes. El
perfil autenticado anterior, MQC2, los cuatro binds y las dos cuentas
multimedia se conservaron. 17 pruebas nuevas y 127 regresiones PASS.
Se conserva el contrato v1 y los candidatos C03-R/C05-B.

Quedan pendientes el cotejo directo de los archivos multimedia reales,
el arranque supervisado en MASTER, la transferencia real de propietarios,
la entrega CLIENT y la prueba física NG/NE. LOCAL y USB conservan su
funcionamiento sin montajes. `CLOUD_RESOURCE_UNVERIFIED` sigue vigente.
Consultar [diseño, propietarios, pruebas y rollback](GAMING_STORAGE_LAB.md).

## C07-A2 / C07-B1 · Preflight y borrador de catálogos

Importación dirigida de la [arquitectura C07](CLOUD_GAMING_ARCHITECTURE.md)
en `83533ccb861b05871a07d3063df98e9afc0ca5e1`. Del
[estado documental remoto](https://github.com/masQelec/service.cloud.masqelec/blob/c4acf9ce58e1524db84abd57166177704009d54b/service.cloud.masqelec/docs/STATUS_EMUELEC.md)
se incorporan el diseño editorial, el traspaso de responsabilidades
Cloud/EmuELEC y las condiciones del piloto. Se conservan las evidencias
locales C04–C07-A y la referencia C03-R publicada.

**C07-A2 PASS de preflight de almacenamiento, PARTIAL de runtime.**
El MASTER autorizado confirmó tres identidades distintas, parámetros
crypt compatibles, dos FUSE y cuatro binds conservados y slot 3 libre.
rclone 1.52.2 anuncia Type=notify. Kodi reconoce y mantiene habilitado
Cloud 2.3.36.1. El trabajador en ejecución no se acreditó. Tvheadend estaba en reposo durante el sondeo.
La [activación y el rollback exclusivos del slot 3](GAMING_MASTER_PREFLIGHT.md)
quedan preparados. No se repitió OAuth ni se transfirieron los archivos.

**C07-B1 PASS LAB del borrador**. [Esquemas y fixtures](catalog-v1-draft/README.md)
cubren manifiesto, firma, ZIP por plataforma, cambios editoriales,
recursos y media. Pendiente acordar el intercambio con EmuELEC antes de
publicarlo o implementarlo. Sin cambios en gaming-v1. Se reutilizan las
144 pruebas C05-C/C07-A y se ejecutaron 11 pruebas dirigidas nuevas.

## C07-A3 / C07-B2 · Validación MASTER y entrega del borrador

**C07-A3 PARTIAL físico.** En el MASTER autorizado se acreditaron Cloud en
ejecución y custodia cifrada con restauración exacta. La instancia de
prueba del slot 3 alcanzó readiness Type=notify, FUSE read-only de
`gaming_crypt:` y lock nativo del escritor. La cuota respondió. La
escritura sintética falló con `unauthenticated`; la lectura de contenido
y SHA-256 siguen BLOCKED y la renovación OAuth natural está pendiente.
Reversión exclusiva del slot 3 PASS, con multimedia, Kodi, Cloud y
Tvheadend activos al finalizar. No se habilitó el inicio permanente.
Ver [activación, resultados y rollback](GAMING_MASTER_ACTIVATION.md).

**C07-B2 PASS de preparación del traspaso.** El
[handoff para Codex EmuELEC](catalog-v1-draft/EMUELEC_HANDOFF.md) fija
esquemas y fixtures en `5320f1909903e0f7583dabe3250d2a130ec60e26`.
Se reutilizan sus 11 pruebas por equivalencia y se ejecutaron 4 pruebas
dirigidas nuevas del supervisor del slot. El formato sigue sujeto a
revisión conjunta. Contrato gaming-v1 intacto.

## C07-A4 / C07-B · Permisos definitivos y catálogos GitHub

Importación dirigida de la [arquitectura canónica](CLOUD_GAMING_ARCHITECTURE.md)
en `ff9c26500acd324f3b265dc701eed990a262a7e7` y de las decisiones del
[estado documental](https://github.com/masQelec/service.cloud.masqelec/blob/a51bb1b5425fa9def23de1cc3639afbadfbbb486/service.cloud.masqelec/docs/STATUS_EMUELEC.md)
en `a51bb1b5425fa9def23de1cc3639afbadfbbb486`. MASTER es el
publicador GitHub. Ubuntu administra contenido OneDrive. Los vídeos
de presentación salen del alcance.

**C07-A4 PASS Ubuntu.** Escritura cifrada, lectura, SHA-256 idéntico,
eliminación de la única muestra y renovación OAuth natural observada.
El rechazo anterior de escritura desde MASTER es histórico y no
acredita su alcance. No se utilizó esa ruta de nuevo y se retiró su CLI.
No se creó ni instaló una credencial lectora. La
[preparación de la ventana lectora](GAMING_READER_PREFLIGHT.md) deja
pendientes concesión acreditada, prueba física, refresh lector,
recuperación y arranque permanente. El operador dispensó la copia
externa del respaldo para esta cuenta de laboratorio vacía.

**C07-B PASS LAB con GitHub simulado.** El
[borrador 2 y su prompt de traspaso](catalog-v2-draft/README.md)
separan catálogos y media estática en `gaming/`. Se acreditaron
generación de ZIP modificados, firma, publicación con manifiesto
al final, sincronización incremental, rollback y vista local sin
transporte simulado a OneDrive. Once pruebas nuevas PASS. No se
activó transporte real, daemon ni consumidor EmuELEC. El esquema
queda pendiente de revisión conjunta. Se conservan gaming-v1, C03-R,
C05-B y el comportamiento multimedia. No hubo prueba física ni push.

## C07-A5 / C07-B3 / C07-C1 · Montaje Ubuntu y continuidad

- **C07-A5 PASS Ubuntu.** `gaming-cloud.service` activo y habilitado en
  `/home/ubuntu/GamingCloud`, en lectura/escritura con `gaming_crypt:`.
  Perfil administrativo y claves existentes, propietario único,
  VFS writes con cola consultable y marcador GTK. Cinco carpetas
  preparadas, incluido `ports_scripts/`. Una muestra sintética confirmó
  subida FUSE, tamaño y SHA-256 de lectura. Se eliminó solo esa muestra.
  El desmontaje seguro se probó en LAB y el montaje permanece disponible.
  [Operación Ubuntu](GAMING_UBUNTU_MOUNT.md).
- **C07-A5 lector pendiente.** Se documentaron la identidad lectora
  independiente y el servicio de entrega de solo lectura como alternativa.
  Sin OAuth lector provisionado ni prueba MASTER/CLIENT.
  [Preflight lector](GAMING_READER_PREFLIGHT.md).
- **C07-B3 PASS LAB.** Adaptador GitHub Contents con HTTP simulado,
  namespace Gaming, lectura y publicación incremental verificada,
  firma Ed25519 y activación transaccional del prototipo conservadas.
  V2 incorpora `ports_scripts/` y conserva los fixtures firmados previos.
  [Borrador v2 y traspaso](catalog-v2-draft/README.md). Pendientes el
  transporte real, canal protegido y acuerdo con EmuELEC.
- **C07-C1 PASS LAB.** Diario local con prueba de destino y carrera de
  cambios, caché atómica de recursos conocidos, reserva, LRU con pins,
  recuperación de descargas incompletas y saves sintéticos fuera de
  caché. Sin integración de navegador ni evaluación real de acceso a
  OneDrive desde EmulationStation. [Inventario y caché](GAMING_CACHE_AND_INVENTORY.md).

24 pruebas selectivas PASS, 13 nuevas y 11 regresiones del borrador v2.
Se reutiliza evidencia previa de 159 pruebas para los componentes sin
cambios. Se preservan C03-R, C05-B y gaming-v1. LOCAL/USB conservan su
funcionamiento offline y `CLOUD_RESOURCE_UNVERIFIED` sigue vigente.
No se ejecutaron pruebas en decodificadores ni se publicó contenido GitHub.

## C07-A6 / C07-B4 / C07-C2 / C07-D

- **Ubuntu en recuperación tras el cuelgue.** Antes del incidente se
  observaron subidas activas, progreso confirmado por rclone y cero
  errores en la muestra. Posteriormente systemd entró en reintentos
  por timeout de arranque y RC dejó de responder. Se conserva intacta
  la caché VFS. [Operación Ubuntu](GAMING_UBUNTU_MOUNT.md).
- **C07-A6 pendiente de consentimiento y prueba.** Plan lector directo
  independiente con Graph y carpeta privada. Se descarta ampliar scope
  para resolver enlaces compartidos y se conserva la vía de entrega
  autenticada como alternativa. [Preflight lector](GAMING_READER_PREFLIGHT.md).
- **C07-D PASS LAB.** Captura Linux, estados RC, diario persistente,
  confirmación fuerte por ruta, detección de carreras y reconciliación
  acotada. Instalación del observador y prueba real pendientes del
  lector autorizado y de la recuperación del montaje.
  [Inventario y caché](GAMING_CACHE_AND_INVENTORY.md).
- **C07-B4 PASS LAB.** Transporte Contents acotado y con roles
  separados, presupuesto de imágenes y política de retención. Canal
  propuesto `lab/gaming-catalog-v2`. Se preparó un traspaso documental
  local por separado, sin publicar la rama de trabajo.
  [Borrador v2](catalog-v2-draft/README.md).
- **C07-C2 PASS LAB de selección y caché.** Firma y plataforma locales,
  dependencias exactas y pins por sesión. La integración con el
  controlador y la ejecución física siguen pendientes. Se mantiene
  `CLOUD_RESOURCE_UNVERIFIED`, gaming-v1 y la ruta LOCAL/USB.
  [Conexión propuesta](GAMING_CACHE_AND_INVENTORY.md#c07-c2--conexión-propuesta-con-gaming-v1).

Base funcional `c01b404968aa6f149de28119a8608b31e33e9637`.
Traspaso local `docs/gaming-catalog-v2-handoff` en
`d232b156eea0ef55a7002db19ae60a812dbf3c94`, sobre
`c249255ff46fb528651d63a1f5c0b75ae2bf1840`. El commit de traspaso
contiene únicamente documentación, esquemas y datos de prueba sintéticos.
28 comprobaciones selectivas PASS, con 11 nuevas y 17 regresiones.
Se reutilizan 159 comprobaciones históricas y 7 del corte anterior
que no se volvieron a ejecutar. No se repitieron desktop OAuth,
cifrado, compilaciones ni pruebas de decodificador.

## C07-A7 · Recuperación Ubuntu y contrato de lanzamiento

- **GamingCloud.** Confirmado el timeout de 90 s antes de la notificación de
  FUSE durante la recuperación VFS. Se amplió el plazo a 3 h mediante un
  ajuste reversible del servicio de usuario. La recarga se hizo durante
  una espera automática sin PID y el intento siguiente superó los 90 s
  manteniendo el PID y recuperó FUSE sin reinicio manual. El proceso
  completó 1.258 transferencias y terminó con cola, errores y Dirty a cero.
  Se verificaron tres muestras directamente en OneDrive por SHA-256. El
  supervisor permanente se instaló tras el drenaje y el montaje volvió
  activo con cola vacía, cero errores y cuota de 5 GiB, 2,5 GiB libres.
  El supervisor distingue recuperación, arranque, FUSE y fallo. Dos
  escenarios aislados acreditaron la extensión de plazo y el replay de
  una escritura después de interrumpir el hijo rclone.
  [Operación y criterio de cierre](GAMING_UBUNTU_MOUNT.md#c07-a7--recuperación-tras-un-cuelgue).
- **Contrato v2 LAB.** Selección asociada a la generación firmada y cupos
  configurables de archivos, bytes y trabajos, con reserva de disco. La
  vista multidisco ordenada por M3U se activa junto a los recursos y
  conserva sus pins hasta la salida. El controlador v1 y el estado
  `CLOUD_RESOURCE_UNVERIFIED` siguen vigentes. [Acuerdo canónico](GAMING_CACHE_AND_INVENTORY.md#c07-a7--acuerdo-de-laboratorio-para-el-lanzamiento-v2).
- **Acceso lector.** Preparadas las puertas de laboratorio, MASTER y
  CLIENTES. Faltan identidad, invitación y consentimiento lectores. La
  publicación documental está preparada localmente. [Preflight](GAMING_READER_PREFLIGHT.md#c07-a7--puertas-separadas-para-master-y-clientes).
- **Verificación.** Base `d8be19b` y 28 resultados previos acreditados.
  Pasaron 20 comprobaciones dirigidas, nueve nuevas y once de la
  superficie modificada, más dos ensayos aislados de systemd. Los 38
  artefactos R02 y 13 evidencias R12 se reutilizaron sin compilación.

## C07-A8 / C07-B5 / C07-C3

- **GamingCloud cerrado.** Se conserva el supervisor permanente y el
  procedimiento reversible de C07-A7. Se incorpora como referencia para
  la futura unidad lectora del tercer montaje. Se verificaron tres
  recibos de recuperación en un diario local privado con pruebas remotas
  exactas y reintento idempotente. [Operación](GAMING_UBUNTU_MOUNT.md).
- **Lector LAB parcial.** PASS para transporte GET con concesiones
  simuladas, separación de bearer/CDN, renovación, reconexión y revocación
  simuladas, y rclone crypt local con SHA-256 sintético. Sigue pendiente
  el consentimiento de las dos identidades y la prueba real de Microsoft
  Personal. MASTER y CLIENTES no se tocaron. [Guía del operador](GAMING_READER_PREFLIGHT.md#c07-a8--consentimiento-del-operador-en-un-piloto-sintético).
- **Catálogo y consumidor LAB.** CUE/GDI, sidecars firmados, vista
  local, LRU y M3U validados. El adaptador EmuELEC seleccionó desde
  gamelist local. RetroArch 1.22.2 x86_64 con núcleo fixture cambió
  0→1→0 y recuperó SRAM sin red. Proveedor simulado con HTTP real:
  navegación 0, primer lanzamiento 7, segundo lanzamiento 0. Quedan
  el enganche del EmulationStation objetivo y los núcleos físicos.
  `gaming-v1`, LOCAL/USB y `CLOUD_RESOURCE_UNVERIFIED` siguen vigentes.
  [Contrato v2](catalog-v2-draft/README.md).
- **Ports.** Propuesta documental sobre el manifiesto productor
  `schema_version=1`, con revisión del productor pendiente. [Contrato](GAMING_PORTS_HANDOFF.md).
- **Evidencias.** Pasaron 11 comprobaciones nuevas (seis Cloud, tres
  EmuELEC, una crypt local y una de inventario recuperado) y 11
  regresiones dirigidas. Se aceptaron las 79 evidencias anteriores sin
  repetir la recuperación VFS, compilar firmware o tocar producción.
  El contrato v2 queda en una rama documental local independiente.

## C07-A9 / C07-B6 / C07-C4

- **GamingCloud estable.** El supervisor conserva el PID y FUSE activo
  con cola vacía. Se aceptó el cierre anterior y no se repitió VFS.
- **Piloto lector preparado y BLOCKED por consentimiento.** El fixture
  cifrado, su SHA-256 y sus claves de laboratorio están en Ubuntu. El
  comprobador nativo fija unidad y carpeta por rol. La renovación y la
  denegación de una lectura nueva siguen pendientes de medir en OneDrive.
  [Pasos exactos](GAMING_READER_PREFLIGHT.md#c07-a9--piloto-nativo-de-rclone-desde-ubuntu).
- **Inventario inicial PASS.** Se guardaron 1.888 rutas válidas y se
  contabilizaron dos exclusiones. Hubo cuatro solicitudes RC de listado,
  una consulta exacta de metadatos y una lectura pequeña para un SHA-256
  cotejado localmente. El inventario efectivo tiene un recurso verificado,
  tres huellas históricas y 1.887 pendientes. La normalización de prefijos
  se corrigió sobre el registro privado, sin volver a listar. A partir de
  esta generación se aplica solo el diario y la reconciliación acotada.
- **NG/NE PASS de ABI y QEMU.** El consumidor validó el catálogo firmado,
  la selección local y el lanzamiento CUE/M3U con RetroArch y PCSX reales
  en ambos usuarios ARM emulados. Se midió 0/2/0 por destino en HTTP de
  laboratorio y se recuperó SRAM al relanzar. Display, audio, mandos,
  frontend EmulationStation integrado y Flycast GDI quedan pendientes.
  `CLOUD_RESOURCE_UNVERIFIED`, `gaming-v1`, LOCAL y USB se preservan.
- **Documentación.** Publicación independiente preparada sobre `1cd1c56`.
  El contrato de ports referencia el manifiesto productor y conserva su
  autoridad sobre variantes, runtimes, hashes y licencias. La aceptación
  de los campos aditivos queda pendiente en el productor. Sin push.
- **Verificación.** Seis unitarias nuevas, cuatro escenarios NG/NE y dos
  operaciones de Ubuntu, más tres regresiones dirigidas. Se aceptaron 79
  evidencias anteriores sin recompilar firmware ni ejecutar en equipos.

## C08-A / C08-B / C08-C

- Candidato Cloud para lectura parcial con prueba por bloque en
  Ubuntu sobre crypt, FUSE de solo lectura y HTTP sintético. Se
  conservaron el protocolo v1, la descarga completa de C07 y los
  dos rclone multimedia. Los candidatos ARMv7 y AArch64 se verificaron
  en QEMU user. El consumidor EmuELEC de laboratorio tiene interfaz
  de rangos y mantiene el bloqueo de lanzamiento objetivo.
- La generación de inventario se mantiene. MASTER y CLIENTE requieren
  invitación y consentimiento separados para el piloto OneDrive.
  Lectura real, proyección verificable para núcleos nativos y ensayo
  físico NG/NE son puertas pendientes.
- El productor avanzó a `8e2aba2dc8d3083e80d9ec13be1eda3350df8526`.
  [Arquitectura](CLOUD_GAMING_ARCHITECTURE.md#10-c08--lectura-parcial-verificada) ·
  [2048](GAMING_PORTS_HANDOFF.md#c08--entrega-r00-g1-y-piloto-2048).

## C08-D / C08-E / C08-F

Laboratorio de lectura efectiva con RetroArch y PCSX NG/NE de C07,
vista POSIX verificada, inyección de fallo durante el cambio de disco,
save protegido y relanzamiento. 2048 usa el manifiesto productor y su
núcleo local, sin reinstalación. Quedan pendientes el piloto lector
OneDrive, el enlace al ciclo real del daemon y la ventana compartida
MASTER NG. Se conserva `CLOUD_RESOURCE_UNVERIFIED` en la rama objetivo.
[Arquitectura](CLOUD_GAMING_ARCHITECTURE.md#11-c08-def--bytes-consumidos-por-el-núcleo) ·
[Preflight físico](GAMING_MASTER_PREFLIGHT.md#c08-f--ventana-reversible-ng).

## C08-G / C08-H / C08-I

Chocolate Doom 3.1.1 con Freedoom Phase 2 0.13.0 completó el timedemo
real en NG y NE bajo QEMU, partiendo de una generación Cloud firmada
y el manifiesto productor por ABI. Un WAD remoto compartido, código
local y vista POSIX verificada. Se preparó el candidato VFS C con D
como comparador a alta latencia. Quedan acceso OneDrive real,
presupuesto conjunto y arranque efectivo en MASTER, sin cambiar
el bloqueo de recursos de Gaming v1.
[Contrato EmuELEC y Ports](GAMING_PORTS_HANDOFF.md#c08-g--aceptación-de-r00-g2-y-chocolate-doom) ·
[Preflight compartido](GAMING_MASTER_PREFLIGHT.md#c08-i--secuencia-compartida-ng-y-ne).

## C09 · Optimización dirigida

C09-512 redujo tráfico y tiempo de Doom en HTTP local con
crypt. La proyección relee y verifica cada bloque completo
y puede reutilizar pruebas mediante igualdad de bytes.
El ensayo de recuperación relanzó con el mismo PID del
rclone experimental tras desactivar la retención del
descriptor. Pendientes consentimiento OneDrive, benchmark
real y ventana física autorizada. Véase [arquitectura C09](CLOUD_GAMING_ARCHITECTURE.md#13-c09--tráfico-verificación-y-recuperación).

## C11 · Rama única de integración

La rama local `feature/gamingcloud-integration` reúne el trabajo
funcional vigente hasta C10-B
(`b2d01f49fc363ba60d6ef7f23bf9f6546803c47f`). Su historial
incluye `21` local (`fc27165`), la punta comprobada de
`origin/21` (`42f2004`), C03-P (`c249255`), C05-A
(`f9f02a5`) y C05-B (`c16d576`). Se usaron merges para
incorporar `docs/gaming-catalog-v2-handoff` (`7a132b7`) y la
rama publicada `docs/cloud-gaming-architecture` (`a51bb1b`).
La primera ya tenía su contenido vigente incorporado. La segunda
produjo conflictos en `CLOUD_GAMING_ARCHITECTURE.md` y este
estado. Se resolvieron conservando las revisiones vigentes con
las decisiones históricas de C07 incorporadas. En ambas
integraciones el árbol funcional se mantuvo idéntico a C10-B.

La rama experimental `lab/r12-cloud-quiesce` (`6ebd7e3`) se
conserva como referencia y queda sustituida por el linaje C03-R
(`d8f9273`) y C05. Las guardas de escritura y el despacho de
avisos ya coinciden con el prototipo. Su combinación directa
introducía conflictos en quiescencia, servicio y pruebas y
arrastraba el cambio histórico de versión del addon. Se
conservó la implementación actual, con lease de operaciones,
espera real de hijos, comprobaciones de reinicio de Kodi y
selección de dueño.

| Área | Desarrollo vigente consolidado |
| --- | --- |
| A · EmuELEC | Gaming v1 intacto. Admisión, prepare, confirm, cancel, release y reconcile por sesión y boot, con retorno de Kodi en el contrato y sus pruebas. [Contrato](gaming-v1/README.md) |
| B · Cloud independiente de Kodi | Planificador C05-A, estado persistente, daemon y unidad candidata C05-B, dueño exclusivo, reintentos y trabajos aplazables. [Planificador](PERSISTENT_SCHEDULER.md) · [Daemon](CLOUD_DAEMON_LAB.md) |
| C · Almacenamiento | Arranque offline, supervisión y recuperación FUSE, slot 3 aislado, candidato rclone Gaming, VFS C09-512, recuperación EIO y protección de archivos abiertos. El script y drop-in del supervisor Ubuntu activo coinciden byte a byte con los versionados. [Ubuntu](GAMING_UBUNTU_MOUNT.md) · [Arquitectura y VFS](CLOUD_GAMING_ARCHITECTURE.md) |
| D · Catálogo | Inventarios inicial e incremental, generaciones, ZIP por plataforma, Ed25519, publicador y consumidor, activación atómica y rollback. Manifiestos, gamelists e imágenes estáticas y sincronización incremental. [Inventario](GAMING_CACHE_AND_INVENTORY.md) · [Catálogo v2](catalog-v2-draft/README.md) |
| E · Lectura remota | Proyección POSIX, bloques autenticados, protección TOCTOU, reservas, sesiones y versiones inmutables. M3U, CUE/BIN y CHD conservan evidencia de laboratorio. GDI conserva contrato y validación de descriptores. Flycast objetivo sigue pendiente. [Lectura remota](CLOUD_GAMING_ARCHITECTURE.md#11-c08-def--bytes-consumidos-por-el-núcleo) |
| F · Ports | Manifiestos `schema_version=1` NG/NE vinculados al catálogo firmado, 2048 y Chocolate Doom con WAD Freedoom compartido, caché técnica y persistencia local. Los artefactos acreditados se reutilizan desde el laboratorio productor. [Traspaso Ports](GAMING_PORTS_HANDOFF.md) |

La verificación dirigida de C11 ejecutó 132 pruebas de la rama
consolidada. Se reutilizan las evidencias del inventario
`0b16f1f28827` y del readback real de C10. Se mantiene la
entrega del slot 3 como candidato y
`CLOUD_RESOURCE_UNVERIFIED` como guarda del objetivo. Quedan
aplazados OAuth real, benchmark OneDrive y ventanas físicas.
El repositorio de distribución permanece separado. Su stash
de playlist y el WIP PVR de `21` se conservan. Se mantienen
las ramas de origen y los worktrees existentes.

## C12 · Catálogo operativo

Cloud integra comprobación, publicación y consumo en el daemon C05-B con
activación explícita. EmuELEC debe implementar el cierre editorial de MASTER
y la recarga local entre sesiones según el
[traspaso del catálogo v2](catalog-v2-draft/README.md#c12--ciclo-operativo-y-traspaso-a-emuelec).
Referencia del addon EmuELEC `71826a133ee7435014d4d3818498a771724a8fc6`.
Las pruebas operativas fueron locales y el IPC Gaming v1 se conserva.

## C13 · Cierre editorial MASTER y recarga

[Entrega C13 para EmuELEC](catalog-v2-draft/README.md#c13--entrega-a-emuelec-y-apertura-del-canal).
El ejecutable de traspaso cierra el gamelist y los objetos de una entrega
C12 en el inbox de Cloud y publica `ready.json` al final. El enlace
desde el fin del scrape y la recarga nativa por ID estable siguen
pendientes en el fork EmulationStation
`57e183b3f0585384261bb2b4eba37d3254d1d702`.

## R18 · Optimización de recursos en Gaming exclusivo (2026-12-15)

Revisión estática del candidato congelado 2.3.36.3, `8573d6ec654a8dafccc42694d0841948e010c6b3`.
[Auditoría por modo, propuesta y plan de medición](GAMING_EXCLUSIVE_RESOURCE_AUDIT.md).
El modo addon ya suspende los trabajos por admisión y los libera de RAM
al detener Kodi; no activar el daemon para A. Medir residuales nativos,
hijos, y sondeo headless si procede, preservando los montajes y grabaciones.
Cifras de NG/NE NOT TESTED. Pendiente ACK EmuELEC y nueva ventana autorizada
tras cierre R18; sin implementación ni cambio de contrato, artefactos o
rollback. B/C independientes; `CLOUD_RESOURCE_UNVERIFIED` vigente.

## Raíz común emulators · coordinación USB/GamingCloud (2026-12-16)

Decisión del operador: `/storage/emulators` es la vista RO del slot 3;
cada USB usa `<montaje>/emulators` con las mismas subcarpetas roms/bios/
ports/ports_scripts. Metadatos y datos personales separados en userdata
EmuELEC. Una única entrada a EmulationStation y catálogo USB/CLOUD
combinado, LOCAL solo compatibilidad interna.
[Candidato Cloud, criterios y traspaso](CLOUD_GAMING_ARCHITECTURE.md#14-raíz-común-emulators-y-coordinación-del-catálogo-2026-12-16).

Cloud: 12 pruebas nuevas + 9 regresiones dirigidas PASS LAB. Bind
explícito, reversible e identificado; observación interna independiente
de multimedia; no autostart ni activación física. Sin cambios del
contrato Gaming v1; `CLOUD_RESOURCE_UNVERIFIED` vigente. Candidato
congelado R18 8573d6e y su rollback sin cambios. Pendientes: ACK EmuELEC,
activación lector y ciclo nativo/acceso efectivos, acuerdo de admisión
combinada y preflight físico NG/NE. No se declara READY remoto ni se
interviene en hardware.

## R19 NG · cierre físico recibido y coordinación #8 (2026-12-16)

Fuente: [STATUS EmuELEC 0c7bdcc](https://github.com/masQelec/EmuELEC-Addon/blob/0c7bdcc711baf161a179ea9df20d4bd159864dcc/docs/STATUS.md).
PASS FÍSICO reportado por EmuELEC: Kodi Juegos/Ajustes con mando,
LOCAL con Kingston retirado, USB por UUID/expulsión segura, partida local,
vuelta automática a Kodi/HDMI, RELEASED/NORMAL y R09 8/8. NG conserva
instalación de desarrollo y respaldos: EmuELEC efectivo
`cb5fb7380025cf1cf8e5078f299ae05c72575218`, ES
`3097bf6bcc08e25a24cc1f9067d9e04df801d96f`, Cloud instalado
`8573d6ec654a8dafccc42694d0841948e010c6b3` (2.3.36.3).
Exclusividad devuelta a Cloud según cierre; no implica autorización de
una nueva ventana. NE físico sigue pendiente. La muestra de FIX5 publicada
por EmuELEC informa MemAvailable en Kodi 2902068 KiB y mediana en ES
3253168 KiB; PSS frontend 47653 KiB ES, 46756 KiB FCEUmm, 62740 KiB PCSX.
No equivale a medición aislada de procesos Cloud, ni acredita ahorro en NE.

El candidato de vista `1b678ea5b98a781663baa3558da58f7821c1fad3` sigue
PASS LAB, no instalado. No se repiten regresiones ni se modifica el
contrato. Abierta [coordinación #8](https://github.com/masQelec/service.cloud.masqelec/issues/8)
para ACK EmuELEC sobre estructura, entrada única, userdata y admisión
por selección. USB-only conserva Gaming v1; catálogo remoto local puede
mostrarse sin conceder lectura. `CLOUD_RESOURCE_UNVERIFIED` se conserva
hasta autorización del recurso. ACK y acuerdo de interacción pendientes,
no declarar integración combinada completa.

## R20 · Primer juego remoto en MASTER NG (2026-12-16)

[ACK bilateral #8](https://github.com/masQelec/service.cloud.masqelec/issues/8#issuecomment-7782924394).
EmuELEC `e460e02a8caf73618cb96a7d69c4479fd9f73428` PASS LAB
(5 nuevas + 6 regresiones, según su ACK). ID definitivo y entrada única,
USB por UUID; R19 permanece como respaldo. El operador confirma ROMs ya
preparadas en OneDrive y autoriza preparar el piloto MASTER NG. No ampliar
lotes ni repetir pruebas acreditadas. Desarrollo en integración; sin
publicación a CLIENTES ni actualización de ramas estables.

### Propuesta R20 de sesión / recurso (borrador para ACK; no contrato publicado)

- Gaming v1 y sus diez fixtures se mantienen sin cambios. USB-only conserva
  sus resultados y no depende de OAuth, slot 3 ni catálogo privado.
- Extensión versionada independiente, negociada explícitamente por ambos
  extremos: una sesión exclusiva del frontend, una autorización de recurso
  por juego remoto. Sin extensión compatible, solo USB ejecutable.
- Cloud conserva el propietario existente, el catálogo firmado y la
  decisión de disponibilidad/autorización. La extensión debe comprobar
  sesión vigente, boot, generación y dependencias del título antes de
  acceder a bytes remotos. EmuELEC conserva ejecución, caché técnica,
  persistencia, comprobaciones USB y supervisor. No crear un segundo
  daemon ni duplicar VFS. No adoptar la sesión USB como permiso remoto.
- La selección dentro de GAMING requiere nueva validación de C05-B;
  actualmente su preparación exige NORMAL. No reabrir el mantenimiento
  NORMAL durante una sesión ni relajar el drenaje, los gates PVR o la
  recuperación. El uso de recursos termina con el juego; la salida del
  frontend conserva el ciclo RELEASED/NORMAL y recuperación Kodi.
- La indisponibilidad remota impide lanzar ese juego, no impide USB ni
  navegación offline cuando el estado es seguro. Estado incierto queda
  sujeto a la reconciliación existente.
- Fixtures adicionales propuestos: USB offline sin slot 3; menú combinado
  con CLOUD indisponible; selección sucesiva USB/CLOUD/USB con autorización
  válida; recurso y generación no verificados; sesión/boot incompatible;
  revocación/caída remota y retirada USB; cierre y recuperación. Validar
  primero con un único título ya preparado, sin ports nuevos. Ninguna
  implementación definitiva antes de acordar formato y semántica.

### Secuencia mínima de piloto y límites actuales

1. Sincronizar Ubuntu con `feature/gamingcloud-integration` por fast-forward,
   preservar WIP, fijar ambos HEAD y los hashes del artefacto y respaldo
   efectivo. Confirmar exclusividad en #8 antes de modificar MASTER NG.
2. Reutilizar [lector C07/C10](GAMING_READER_PREFLIGHT.md) y el candidato de
   vista [ya acreditado en LAB](CLOUD_GAMING_ARCHITECTURE.md#14-raíz-común-emulators-y-coordinación-del-catálogo-2026-12-16).
   Acreditar identidad, concesión lectora y lectura de objeto existente;
   no copiar credenciales administrativas de Ubuntu ni publicar secretos.
   Si el perfil lector ya existe, reutilizar su evidencia vigente; si no,
   obtener la concesión del proveedor antes de activar slot 3.
3. En NORMAL y sin consumidores, verificar la topología multimedia real,
   grabaciones, journals y servicios; comprobar destino seguro y vacío.
   Activar solamente el slot Gaming y su vista RO mediante el candidato
   existente. Confirmar acceso efectivo del consumidor y preservación de
   multimedia. VIEW_PRESENT_RO_UNVERIFIED no es READY.
4. [C12/C13](catalog-v2-draft/README.md#c13--entrega-a-emuelec-y-apertura-del-canal):
   comprobar consumidor oficial, generación firmada y dependencias reales;
   EmuELEC fija la generación durante la sesión. Catálogo local y mera
   presencia de un FUSE no acreditan el recurso.
5. Tras ACK/validación de la extensión, realizar prueba de un juego remoto,
   salida, USB y recuperación. Ante fallo, recuperar Kodi y reconciliar;
   retirar solo la vista propia y slot Gaming si es seguro, restaurar solo
   código efectivo por hash, sin sobrescribir datos personales u OAuth.

Estado: vista PASS LAB; lector/activación y acceso efectivo MASTER NG
NOT TESTED en este candidato; admisión combinada BLOCKED hasta acuerdo e
implementación acreditada. No se modifican binarios, Gaming v1, candidato
R18 ni montajes físicos en este hito documental. Se conserva
`CLOUD_RESOURCE_UNVERIFIED`.

## R46-J/K/L · Cloud 2.3.37

- Runtime compartido NG rclone 1.76.1 y fusermount3 3.16.2. Manifiesto
  idéntico en `21@2c88d2f2` y `lab/gaming-catalog-v2@9cea3663`, SHA256
  `6f1ebec87aa00d4cbb91459f36a724be5f78f49690c0cd0b4792be382c616c3a`.
  La descarga NG y la reutilización acreditan ambos hashes. Se reutiliza
  R46-D/E/F para FUSE, ROM y comparación de las dos cuentas. NE sigue
  pendiente de homologación física.
- Mantenimiento con planificador persistente, quiesce, writer fence y
  exclusión biblioteca/PVR. El cambio usa la ruta común de rclone.
  El rollback conserva los tokens actuales y las rutas multimedia.
- Slot 3 independiente con `gaming_1` y `users_gaming_1` en un único
  `account3.conf`, y bind RO en `/storage/emulators`. Alta inicial y
  recuperación CLIENT integradas en el mantenimiento. El descriptor de
  la rama de coordinación fija TLS en la red ZeroTier privada existente.
  MASTER conserva la renovación del perfil lector y sirve la credencial
  autenticada. Los mecanismos OAuth multimedia y de recuperación de
  instalaciones antiguas siguen disponibles.
- Preflight de solo lectura de MASTER NG realizado. El traspaso del slot
  de laboratorio, la publicación real del lector y la validación física
  extremo a extremo del addon 2.3.37 quedan pendientes de la ventana #8.
  [Instalación, rollback y alta CLIENT](R46_NG_INSTALL.md)
- La vista mantiene el layout acordado. La presencia del bind no concede
  admisión de partida ni cambia `CLOUD_RESOURCE_UNVERIFIED`.
  [Coordinación #8](https://github.com/masQelec/service.cloud.masqelec/issues/8)
- Validación local en Ubuntu 26.04.1 x86_64. Dirigidas 100/100 PASS con
  Python 3.10.21 y OpenSSL 3.5.5, incluidos alta sin configuración previa,
  pin TLS y rollback tras interrupción. Regresión amplia con Python
  3.14.4, 3190 casos, con las mismas identidades de 50 fallos y 550
  errores que la base acreditada de 3179 casos.

## R46-M · preflight físico MASTER NG (2026-12-17)

- Candidato `0a6051a67cd1550916906df3f5b165201889d0ec` preparado en la
  caché privada de MASTER NG. SHA256 del ZIP
  `322a3b63fe94c66f65685cac82587efa66c00990b33e7c23131b0d01b75e389e`
  e integridad comprobados en origen y destino. Kodi y Tvheadend dieron
  actividad IDLE, la sesión estaba NORMAL y el registro de tareas Kodi
  estaba vacío.
- **Bloqueado en la verificación previa del candidato.** En el ZIP
  extraído, `service.py:816` invoca `quiesce.has_kodi_jobs()`.
  En el propio MASTER, Python 3.11.9 reprodujo
  `TypeError: has_kodi_jobs() missing 1 required positional argument: 'root'`.
  El error impide que la rutina supere la puerta de actividad cuando
  intenta activar el runtime o empezar el slot 3.
- Se detuvo el procedimiento antes del traspaso. Cloud 2.3.36.3 sigue
  efectivo y Kodi, ambos servicios multimedia y Tvheadend siguen activos.
  Los marcadores NG siguen ausentes. El corte, la comprobación de montajes,
  las lecturas, el SHA256 de Advance Wars 2 y la persistencia tras reinicio
  requieren un candidato corregido. La publicación lectora sigue bloqueada
  hasta acreditar el permiso efectivo.

### R46-M-FIX1 · candidato de laboratorio Cloud 2.3.37

- La comprobación de trabajos Kodi recibe `quiesce.ROOT`. El worker
  revalida reproducción, escaneos, modo de sesión y quiesce después de
  consultar la actividad de Tvheadend. La falta de un planificador
  persistente bloquea la operación.
- Auditoría de las llamadas introducidas en R46 contra las firmas del
  addon y revisión de las interfaces Kodi, systemd y del sistema.
  116 pruebas dirigidas PASS en Ubuntu x86_64 con Python 3.10.21,
  incluidas 16 que ejecutan el worker real con planificador, writer fence,
  quiesce y validación de actividad. Cubren reposo, reproducción, escaneo,
  grabación actual y prevista, partida activa, contención, recuperación
  previa e incertidumbre en las comprobaciones.
- Preflight en MASTER NG con Python 3.11.9, Kodi y Tvheadend activos.
  El candidato 2.3.37 alcanzó el límite protegido justo antes de detener
  unidades systemd. La prueba usó un directorio aislado para journal y
  locks y reutilizó la acreditación previa de los binarios. El addon
  efectivo 2.3.36.3 y su runtime siguen operativos. La instalación física
  de FIX1 queda pendiente de autorización expresa de su hash.

### R46-M · piloto físico de FIX1 en MASTER NG (2026-12-17)

- Instalación física de Cloud 2.3.37 FIX1 desde
  `2aa9d338843648143429cf62af39554ab3666501`, ZIP SHA256
  `eefc847a6b8aab91a2d05647fa00e95928bc979e6e3d33c631c80130accfa216`.
  Integridad verificada en MASTER y los 285 archivos instalados cotejados
  con el ZIP. Cloud Mantenimiento instaló rclone 1.76.1 y fusermount3
  3.16.2. Ambos SHA256 coincidieron con el manifiesto NG.
- PASS multimedia en el runtime nuevo. Dos FUSE y cuatro bind RO, dos
  procesos de montaje sin duplicados y lectura directa de 65 536 bytes
  por cuenta. Se observó renovación de OAuth de las tres cuentas mediante
  el uso local. La autorización lectora efectiva de GamingCloud sigue
  pendiente y su publicación continúa bloqueada.
- **FAIL GamingCloud.** Mantenimiento registró `BLOCKED_GAMING_TARGET`.
  En esta imagen NG, el ancestro `/` pertenece a root:root, tiene modo
  0775 y está montado RO. La validación `empty_target` rechaza el bit de
  escritura de grupo en ese ancestro. Los dos destinos estaban vacíos
  con permisos 0755. Quedan pendientes el tercer FUSE y el quinto bind,
  la lectura y comparación de Advance Wars 2 desde MASTER y la
  persistencia de 2.3.37 tras reinicio.
- **Rollback PASS.** Se solicitó por marcador NG. Tras terminar el escaneo
  Kodi en curso, la transacción existente completó el rollback con Kodi
  detenido, writer fence y consulta real de Tvheadend en IDLE. Se verificó
  el estado `restored`, el SHA256 del ejecutable recuperado contra su
  respaldo y el arranque de Cloud 2.3.36.3 con rclone 1.52.2, Kodi y
  Tvheadend activos, dos FUSE y cuatro bind. Los tres archivos OAuth
  conservan la generación renovada. El boot y el build de firmware
  permanecen iguales. El candidato queda reservado al laboratorio NG.

### R46-M-FIX2 · compatibilidad de destinos CoreELEC

- Candidato Cloud 2.3.37 sobre `51db1dc`. `empty_target` admite el
  ancestro `/` root:root y 0775 solo cuando su montaje y filesystem
  figuran RO en `mountinfo` y `statvfs` confirma solo lectura.
  Propietario, enlaces, permisos de los demás componentes, montajes
  ajenos y directorios no vacíos conservan sus comprobaciones.
- El slot exige coincidencia de los registros privados con el arranque,
  namespace, ID y dispositivo antes de reconocer los montajes como
  gestionados. La limpieza rechaza inventarios ambiguos y sincroniza
  el borrado del registro después del desmontaje.
- 121 pruebas dirigidas PASS en Ubuntu x86_64 con Python 3.10.21.
  Preflight en MASTER NG con su Python 3.11.9. Ambos destinos vacíos
  pasan con el `/` real, los perfiles locales pasan la validación y
  `systemd-analyze verify` acepta ambas unidades en staging. La
  persistencia de registros se ensayó con una entrada simulada sobre
  almacenamiento privado real.
- Se reutilizan los PASS físicos R46-M de runtime, multimedia, OAuth y
  rollback. Cloud 2.3.36.3 sigue operativo en MASTER. Los arranques
  reales FUSE y bind, lectura de GamingCloud y persistencia tras reinicio
  quedan para el traspaso físico autorizado de FIX2. La distribución OAuth
  sigue bloqueada hasta acreditar el permiso lector efectivo.

### R46-M-FIX2 · piloto físico MASTER NG

- Cloud 2.3.37 instalado desde `cdbe0be3513776d2d147009970542c999f647b08`.
  SHA256 del ZIP `f3e7c5d11047d4865c62aa625bd54215020e6bf4590084c20e99009c0161db1d`.
  Los 285 archivos instalados coinciden con el artefacto autorizado.
  El mantenimiento activó rclone 1.76.1 y fusermount3 3.16.2. Se reutilizó
  la generación NG ya descargada de FIX1, con hashes del manifiesto
  verificados. El rollback previo se archivó y se conservó el addon 2.3.36.3.
- Antes del reinicio se verificaron tres FUSE y cinco bind RO, con tres
  procesos de montaje distintos. Slot 3 en `/storage/.mnt/cloud/3` y bind
  GamingCloud en `/storage/emulators`. Pasaron las lecturas en `roms`,
  `bios`, `ports`, `ports_scripts` y en ambas cuentas multimedia.
  Advance Wars 2 [E].gba, 8 388 608 bytes, coincidió con el SHA256 acreditado
  en Ubuntu `47f63f36e4a4d33fc19c3b534984f0975736591d99c05904c8d4b1aa8993ecd3`.
- **PASS tras reinicio controlado.** En el nuevo boot, la misma generación
  de ejecutables se mantuvo activa y Cloud Mantenimiento recreó slot 3 y
  el bind automáticamente. Se verificaron los tres FUSE, cinco bind RO,
  tres procesos sin duplicados, registros del nuevo boot y lecturas de
  GamingCloud y ambas cuentas multimedia. Kodi y Tvheadend respondieron
  a las comprobaciones. El build de firmware se mantuvo.
- La renovación OAuth de las tres cuentas se observó antes del reinicio
  y sus generaciones se conservaron al volver. El alcance lector efectivo
  sigue pendiente y la distribución a CLIENTES permanece desactivada.
  MASTER NG queda en 2.3.37 FIX2 como laboratorio permanente. No hubo
  cambios de contrato, de EmuELEC ni de activación en NE.

### Cierre físico y traspaso a EmuELEC

**PASS FÍSICO** de FIX2 en MASTER NG para runtime, FUSE y bind RO, lectura
de GamingCloud y multimedia, OAuth local y persistencia tras reinicio.
Se conserva 2.3.37 FIX2 en MASTER. Se reutilizó el SHA256 acreditado de
Advance Wars 2 [E].gba y se confirmó que ambos registros de montaje
pertenecen al arranque vigente y que el objeto sigue visible con
8 388 608 bytes en `/storage/emulators/roms/gba/`.

**Ejecución en MASTER pendiente de admisión.** El controlador instalado
respondió `LOCAL, USB` a `capabilities` en NORMAL. Una petición
diagnóstica `prepare_gaming` con fuente `CLOUD` devolvió
`BLOCKED/CLOUD_RESOURCE_UNVERIFIED` y dejó la sesión intacta. MASTER no
tiene una generación Gaming de confianza activa y el inventario del
manifiesto de laboratorio `lab/gaming-catalog-v2@9cea3663` contiene
solo `ports`, con `key_id=synthetic-publisher`. Falta el descriptor
GBA autenticado con identidad, ruta, tamaño, SHA256 y dependencias, y
vincular la selección verificada al gate actual. El PASS de lectura
física permite fijar esos datos para el piloto, pero la admisión
criptográfica y de sesión sigue pendiente.

**Traspaso en #8.** Validar con EmuELEC un único título y el cierre
`RELEASED/NORMAL` mediante el controlador Gaming v1 vigente, tras
acordar una ruta de admisión CLOUD compatible y verificar el descriptor
con la clave de confianza correspondiente. EmuELEC debe confirmar el
lanzador y las dependencias del título antes de coordinar una sola
ventana física. Los permisos de ejecución se limitan a ese recurso y
esa sesión de MASTER. La distribución OAuth a CLIENTES es independiente
y permanece desactivada hasta acreditar el permiso lector efectivo.

**Reintento heredado de FIX1.** En el primer ciclo de FIX2,
`rclone_runtime` registró `DEFERRED_WRITER_BUSY` con 900 segundos de
espera heredada. Bajo los locks del planificador, el operador rearmó
solo esa tarea, poniendo `failures=0`, `delay=0` y `next` en el
instante actual. El ciclo siguiente siguió sujeto a los gates y llegó a
aplazarse por mantenimiento. Tras reiniciar, slot y bind se recrearon
sin intervención. La clave actual del trabajo usa la versión del addon
y `runtime.REF`. FIX1 y FIX2 compartían ambos valores. Para futuras
actualizaciones conviene añadir la identidad del candidato a la clave
de ese trabajo, conservando el backoff para reintentos del mismo
candidato. La corrección es de planificación y no requiere tocar el
contrato ni intervenir en MASTER en este cierre.

## R47 · Advance Wars 2 firmado y preparado para admisión en MASTER NG

- **Catálogo de laboratorio publicado.** `lab/gaming-catalog-v2` en
  `596b80907f9c631326346d37ad1219e88357a21c`, revisión 2, generación
  `560a01053c0b9680e1cbce897d5ff547b934c90f1c032373135a0233fa23fc4d`.
  Se conservó el paquete Ports autenticado de C12. La entrada GBA
  `advance-wars-2-e` selecciona exactamente `advance-wars-2-e-gba`.
  El descriptor es `REMOTE_READ`, 8 388 608 bytes, 32 bloques de 256 KiB,
  ruta `roms/gba/Advance Wars 2 [E].gba`, SHA256
  `47f63f36e4a4d33fc19c3b534984f0975736591d99c05904c8d4b1aa8993ecd3`.
  Se acreditaron los bloques nuevos sobre la vista RO con ambos registros
  vigentes en MASTER, usando como referencia el PASS R46. El ZIP de
  catálogo contiene metadatos de un título y no incluye la ROM.
- **Confianza C12/C13.** La clave C12 anterior era sintética y temporal.
  La nueva firma Ed25519 usa `r47-master-ng-lab`, exclusiva del piloto.
  SHA256 del PEM público
  `4c1566b8a16ffe5c29ae258b90fd45da579ef313340b726194529d8546f7d504`.
  La clave privada permanece fuera del daemon y de GitHub. Pasaron la
  relectura C12 del commit publicado y la activación del catálogo en un
  perfil aislado de MASTER con Cloud 2.3.37 FIX2, Python 3.11.9 ARM de
  32 bits y jsonschema 4.19.2 bajo el directorio de prueba. La nueva
  clave aún no está fijada en el consumidor efectivo.
- **Preparación C15-B1 física aislada PASS.** Se ejecutó
  `DaemonRangeAdapter.prepare_v1` con el catálogo autenticado, recurso
  exacto, boot, sesión y generación. Se verificó el bloque inicial,
  se rechazó un ID distinto y se liberó la preparación. El controlador
  v1 efectivo devuelve `CLOUD_RESOURCE_UNVERIFIED` con el ID real.
  `reserve_v1` sigue restringido a topología aislada y excluye
  `/storage`. La proyección de rangos y el ciclo de ejecución real
  quedan pendientes del acuerdo bilateral. El perfil efectivo, el
  controlador y la sesión real se conservan.
- **Autorización que se prepara para el piloto.** MASTER NG únicamente,
  generación y clave fijadas arriba, título y recurso únicos. EmuELEC
  debe confirmar RetroArch y mGBA, sus hashes y el cierre de dependencias
  del perfil. Ambos binarios pasan la comprobación ELF NG local. El
  descriptor actual no declara BIOS externa. Antes de autorizar hay que
  confirmar el perfil elegido y la ruta de apertura verificada para el
  núcleo, con vínculo a boot, sesión y generación, protección de
  reproducción y grabaciones, cancelación segura y salida
  `RELEASED/NORMAL`. La proyección candidata actual requiere
  `pyfuse3` y `trio`, ausentes en el Python efectivo de MASTER.
  El ACK y la autorización de una única ventana física se coordinan en #8.
- El montaje RO permanece operativo con 2.3.37 FIX2. La distribución
  OAuth a CLIENTES sigue desactivada e independiente de la autorización
  de ejecución en MASTER. Se conserva pendiente identificar el
  candidato en la clave de `rclone_runtime`, para reiniciar el backoff
  solo al cambiar de candidato.

## R48 · catálogo C13 y preparación local de ROMs

- [ACK y propuesta R22 de EmuELEC](https://github.com/masQelec/service.cloud.masqelec/issues/8#issuecomment-7844059504).
  Para el piloto se acuerda evaluar la preparación puntual en disco
  con mGBA y el lanzador vigente. El descriptor firmado debe declarar
  `LOCAL_PREPARATION` de forma expresa. R47 conserva `REMOTE_READ`
  y el montaje RO de 2.3.37 FIX2 sigue activo. El permiso de ejecución
  MASTER y la distribución OAuth a CLIENTES siguen separados.
- **C13 aislado PASS en MASTER NG.** Se comprobó el PEM de
  `r47-master-ng-lab` contra SHA256
  `4c1566b8a16ffe5c29ae258b90fd45da579ef313340b726194529d8546f7d504`.
  El adaptador EmuELEC `stage_available` de `e460e02` abrió
  `CloudFrontend` sobre el catálogo autenticado de R47 y activó el alias
  aislado para la generación
  `560a01053c0b9680e1cbce897d5ff547b934c90f1c032373135a0233fa23fc4d`.
  Se comprobó el marcador de Advance Wars 2 con los motores desactivados.
  Se reutilizaron el catálogo y las dependencias de la prueba R47
  (Python 3.11.9 ARM, jsonschema 4.19.2). El supervisor efectivo carece
  de esa conexión y la fijación de la clave quedó circunscrita al perfil
  aislado.
- **Preparación Cloud candidata.** Reutiliza `prepare_catalog_launch`
  y `GamingCache`. La vista preparada de v2 liga recursos, boot,
  sesión y generación en el registro persistente. El modo de preparación
  local exige la clausura exacta de hasta 16 IDs de v1, estrategias
  firmadas compatibles, límite de bytes y de concurrencia. Admite ROMs,
  discos, sus archivos laterales y BIOS técnicas verificadas. Rechaza
  Ports, `REMOTE_READ` y `FULL_LOCAL_FALLBACK` en ese modo. Conserva
  el presupuesto de disco, deduplicación y pins existentes. 11 pruebas
  dirigidas PASS en Ubuntu con Python 3.14.4, incluidos discos múltiples,
  rechazo de recursos no autorizados y colisión de generación.
- **Coste y alternativas.** La preparación local permite verificar por
  streaming y reutilizar objetos por hash. Demanda disco por los
  objetos que falten y una lectura íntegra antes de admitirlos. Superar
  el límite bloquea ese lanzamiento. Un `memfd` sellado desplaza el
  tamaño del recurso a RAM y todavía exige una entrega de descriptores
  compatible con el núcleo. `fs-verity` protege archivos locales
  mediante un árbol de verificación, pero requiere habilitación en el
  filesystem y una vinculación autenticada del digest. No se acreditó
  ese soporte en el NG efectivo.
  [memfd en Linux](https://man7.org/linux/man-pages/man2/memfd_create.2.html)
  [fs-verity del kernel](https://docs.kernel.org/filesystems/fsverity.html)
- Para ROMs cuya preparación completa exceda el presupuesto, se
  conserva la opción de una proyección por rangos. Integrar un
  transporte de bloques autenticados exige acreditar cómo el motor
  consume cada lectura. Una proyección POSIX con libfuse en C elimina
  las dependencias Python, pero añade un componente nativo y debe
  conservar los límites, errores y recuperación del proyector actual.
  El bind rclone sigue siendo el origen y por sí mismo no autentica
  cada bloque consumido por el motor.
  [Modelo FUSE del kernel](https://docs.kernel.org/filesystems/fuse/fuse.html)
- **Condiciones de la ventana conjunta.** Fijar primero la clave en el
  consumidor efectivo y una generación con autorización explícita de
  preparación local para el título piloto. Preparar la clausura en NORMAL
  antes de drenar, vincularla a la reserva del mismo boot, sesión y
  generación y revalidarla antes de READY y CONFIRMED. Demostrar con el
  `DynamicUser` real que el lanzador accede solo a la entrada verificada
  y puede mantener SRAM y savestates en su workspace existente. Verificar
  salida del motor y cierre de su cgroup antes de soltar los pins, luego
  recuperar Kodi y comprobar `RELEASED/NORMAL` con multimedia preservados.
  Faltan el enlace efectivo del consumidor y el supervisor, el acuerdo
  del traspaso de la vista privada y la autorización conjunta. El
  controlador efectivo mantiene `CLOUD_RESOURCE_UNVERIFIED`.

## R48 / R22 · candidato conjunto para el primer piloto GBA

- **Catálogo PASS.** La revisión 4 de `lab/gaming-catalog-v2`
  (`622f59141d519f850b69750dc85ec700c6542d68`) publica GBA r002.
  La relectura C12 de la publicación y la activación aislada en MASTER
  verificaron que la generación
  `d65160bcefd8f4d0c5c45ffc8181ed5734c2b8608548146f1d64209e790f3c64`
  autoriza `LOCAL_PREPARATION` para `advance-wars-2-e-gba`.
  La revisión 3 conservó GBA r001 por una mutación compartida del
  publicador y quedó sustituida por la revisión 4. Las estrategias
  `REMOTE_READ` de otros recursos conservan su significado.
- **Admisión Cloud candidata.** El perfil privado
  `/storage/.config/masqelec/gaming-r48` exige una autorización 0600
  para el boot vigente, NG acreditado, la generación 4 y el PEM de
  `r47-master-ng-lab` con SHA256
  `4c1566b8a16ffe5c29ae258b90fd45da579ef313340b726194529d8546f7d504`.
  Antes de drenar, el supervisor prepara la ROM de 8 MiB en la caché
  verificada existente desde el slot 3 y su vista RO. Después de
  CONFIRMED, `bind-source UUID` entrega la ruta privada al supervisor
  para el bind de un archivo en `/run/masqelec-r22/advance-wars-2.gba`.
  El pin se vincula al recurso, sesión, boot, generación e inode. La
  retirada exige pruebas de cgroups gaming vacíos y Kodi recuperado.
  En una retirada interrumpida el controlador bloquea nuevas entregas
  y permite reintentar el cierre. Gaming v1 conserva sus mensajes.
- **Canario físico PASS, aislado.** Python 3.11.9 ARM, jsonschema
  4.19.2 y systemd 255.4 en MASTER NG con Cloud 2.3.37 FIX2.
  La preparación leyó el descriptor firmado y reutilizó la referencia
  R47 para el SHA256 íntegro. Una unidad transitoria DynamicUser
  con `BindReadOnlyPaths=origen:destino:norbind` leyó el mismo hash
  desde un único archivo. Se denegaron la escritura, el reemplazo y
  el acceso directo a la caché y los montajes GamingCloud. Kodi y
  Tvheadend siguieron activos. La sonda terminó, su unidad quedó
  inactiva y se retiró el archivo vacío que systemd creó en el host.
  29 pruebas dirigidas PASS en Ubuntu, Python 3.14.4.
- **Ventana conjunta pendiente.** Verificar los dos candidatos por
  hash y conservar el addon FIX2. Activar la revisión 4 en el perfil
  efectivo con el verificador C12 y los módulos Python aislados ya
  acreditados. Escribir `enable.json` al final, tras comprobar el PEM,
  NG y el boot autorizados. Usar la misma sesión para preparar, drenar,
  confirmar y entregar la ROM. Validar acceso RO desde el lanzador
  real, mando, guardado y relectura desde el workspace personal, salida
  y Kodi recuperado. El recuperador externo documentará los cgroups
  vacíos y `RELEASED/NORMAL`. Ante fallo, recuperar Kodi y reconciliar
  con la prueba de cierre antes de retirar el permiso y restaurar el
  addon FIX2. Los montajes, el runtime rclone y las credenciales se
  preservan durante ambos cambios de addon. OAuth CLIENTES permanece
  fuera del piloto.
  [Coordinación y entrega a EmuELEC en #8](https://github.com/masQelec/service.cloud.masqelec/issues/8#issuecomment-7844330113).

### Activación efectiva y entrega de la ventana

El 18 de diciembre, Cloud 2.3.37 R48 quedó instalado en MASTER NG desde
el ZIP autorizado de `024578c2ae33383a4105b01e2a3ed001e197f5c1`,
SHA256 `b999dad2ccf7533af0b09b1278e14b4417a8f9bfabd939601e465dec8d2bf4d4`.
C12 autenticó la revisión 4 en el perfil efectivo. El permiso 0600
se armó para el boot `85f0c933-6a61-47f0-80ea-43f7b5687723`.
Se cotejaron los archivos del ZIP y se instalaron las dependencias Python
ya acreditadas junto al addon para que el supervisor las encuentre con
su entorno limpio. FIX2 se conserva en
`/storage/.kodi/cloud-FIX2-backup.GIqdbj/service.cloud.masqelec`.

El controlador efectivo anunció `LOCAL`, `USB` y `CLOUD` en `NORMAL`.
Una reserva de prueba sin preparación devolvió
`CLOUD_RESOURCE_UNVERIFIED` y conservó `NORMAL`. Kodi quedó en reposo,
Tvheadend mantuvo su instancia y los tres FUSE y cinco bind RO
conservaron sus registros. OAuth CLIENTES sigue desactivado.
EmuELEC recibió la exclusividad para iniciar el candidato `388fa58`.
El `READY` de la sesión y el resultado del juego quedan a cargo del
piloto R22.
[ACK de entrega en #8](https://github.com/masQelec/service.cloud.masqelec/issues/8#issuecomment-7844913849).

## R24 · cierre 0.0.7 y catálogo mixto

- **Cloud PASS de laboratorio.** La extensión optativa
  `gaming-mixed/1` reutiliza C12/C13 y la caché existente.
  Entrega una vista verificada por biblioteca, plataforma e ID estable,
  fijada por sesión y boot, con imágenes estáticas verificadas bajo
  demanda. La revisión firmada r4
  (`622f59141d519f850b69750dc85ec700c6542d68`) abrió la vista GBA sin
  transporte en Ubuntu con Python 3.14.4. Las imágenes se verificaron
  con el catálogo sintético.
- El supervisor mantiene una sola sesión de interfaz Gaming v1.
  Cloud separa la reserva individual, valida la estrategia firmada y
  protege la caché hasta acreditar el cierre del juego. En laboratorio
  se ejercitaron dos reservas en una interfaz, cancelación durante
  lectura, expiración, cambio de generación, caché offline, denegación
  con la ROM alterada y reconciliación final. La sincronización C12
  de solo lectura reutiliza el planificador del mantenimiento NG y
  se aplaza durante Gaming u offline. 59 pruebas dirigidas PASS.
  El contrato v1 permanece compatible. La integración física de la
  extensión requiere el consumidor EmuELEC, la unidad de juego
  separada y su recuperador. `REMOTE_READ` se anuncia sin autorización
  de ejecución hasta integrar la proyección autenticada.
  [Protocolo candidato y fixtures](gaming-mixed/README.md).
- **Ventana física del contrato vigente entregada a EmuELEC.** MASTER
  NG `192.168.1.113`, boot `280ef871-33f8-4b29-aa11-92ed408fb7ee`.
  Cloud 2.3.37 R48 `024578c` cotejado con todos los archivos del ZIP
  autorizado. C12 revalidó r4 y Advance Wars 2, y los registros de
  montaje acreditaron el slot 3 y su vista RO. Tras concluir un escaneo
  de Kodi, se renovó el permiso para este boot. En el traspaso el
  controlador devolvió `NORMAL` con `CLOUD` y sin reservas. EmuELEC
  recibió la ventana para `6d40bca7` y el bloque R22 `388fa58`.
  El resultado físico y la recuperación final quedan pendientes de la
  devolución de exclusividad. La extensión mixta permaneció en
  laboratorio.
  [ACK de la ventana R24](https://github.com/masQelec/service.cloud.masqelec/issues/8#issuecomment-7867307493).

## EmuELEC 1.0.0 · catálogo de navegación independiente

- **Inventario real desde Ubuntu.** Se enumeraron por separado las
  cuatro raíces de OneDrive que expone GamingCloud. Las cuatro existen.
  `roms` contiene 1.890 archivos. `bios`, `ports` y `ports_scripts`
  estaban vacíos. Los listados se limitaron a metadatos y se hicieron
  desde Ubuntu. El estado físico del montaje de MASTER queda pendiente
  de Carlos.

  | Plataforma | Archivos | Entradas de navegación |
  |---|---:|---:|
  | GBA | 193 | 192 |
  | NES | 634 | 630 |
  | SNES | 1.063 | 657 |
  | **Total** | **1.890** | **1.479** |

- **Distribución lab.** La generación de navegación
  `eba5cafb75b22af21791a34660d10f3791c25744af0bc46e439a17a2124d4324`
  contiene los juegos detectados. Las 411 diferencias incluyen datos
  auxiliares, partidas y archivos sin formato de juego reconocible.
  C12 r4 contiene un GBA y dos fichas Ports de laboratorio. El
  Cloud R48 efectivo carece de la vista mixta completa y el lanzador
  de referencia solo marca GBA preparado como jugable. La navegación
  nueva usa el inventario real y la admisión conserva C12.
- **Cloud 2.3.38.** MASTER y CLIENT usan el mantenimiento existente
  para actualizar la vista, preservar la última generación válida e
  incorporar metadatos C13 de presentación. La nueva CLI permite al
  supervisor resolver un ID visible contra la generación C12 de su
  sesión. Gaming v1 conserva sus mensajes y su cierre. Se conserva
  el trabajo previo de proyección y entrega multifichero como WIP
  fuera de este candidato. El consumidor EmuELEC 1.0.0 debe integrar
  la vista antes de poder mostrar estas entradas junto a USB.
  [Contrato de navegación, admisión y rollback](gaming-mixed/NAVIGATION.md).
- **Bloqueos.** El alta de todos los juegos para ejecución requiere
  ampliar el inventario de admisión con pruebas de contenido bajo la
  autoridad existente. La publicación periódica de MASTER requiere
  una credencial GitHub de la rama lab, sin acceso productivo.
  REMOTE_READ, BIOS, multifichero, Ports y homologación NG/NE del
  candidato quedan pendientes. No se accedió a MASTER.

### 2.3.41 — mantenimiento por dependencia
- 2.3.40 recuperó automáticamente slot 3 en MASTER NG; persistencia posterior al reinicio pendiente.
- La supervisión slot 3 mantiene el fence del ejecutable compartido y Gaming v1, sin bloqueos de biblioteca/PVR ni salud de slots 1/2.
- El CLIENT verifica y sincroniza STRM locales sin montar OneDrive; limpieza y escaneo limitados a sus raíces gestionadas.
- La actualización de binarios conserva los gates completos; catálogo GamingCloud y PVR no dependen de la salud multimedia.
- Contrato Gaming v1 sin cambios. Homologación física pendiente.

### 2.3.42 — presentación y mantenimiento multimedia
- 2.3.41: 81 pruebas dirigidas; arranque físico MASTER NG en 3,5 s y GamingCloud RO activo. Se observaron dos binds multimedia de cuenta 1 con fsroot //deleted, mismo FUSE y sin reinicios.
- Se comprueban las carpetas originales mediante la sonda FUSE existente antes de reparar únicamente enlaces invalidados, bajo los mismos bloqueos y sin desmontaje forzado.
- Estados internos, contratos y schemas sin cambios; presentación de registros en español. Homologación de 2.3.42 pendiente en hardware.

### R30-B — proveedor de descargas (candidato sobre RC18)
- Especificación [gaming-download/1](gaming-mixed/DOWNLOAD_V1.md), productor
  explícito de manifiestos firmados sobre navegación y direct-content/1,
  hashes completos/por bloque, ledger persistente e IPC opcional.
- 22 pruebas específicas con datos sintéticos, incluyendo firma, dependencia,
  lectura y entrega, pausa, cancelación, idempotencia y recuperación. El
  contrato distingue bytes verificados en origen de progreso durable USB.
- No está anunciado ni activado en el backend de producción. Pendiente
  acreditar un transporte con pausa real, admisión y rendimiento NG/NE,
  distribución autenticada de manifiestos y prueba conjunta con EmuELEC.
- Ports nativos y multidisco sin política completa: no admitidos.
  Sin cambios de catálogo, montajes, firmware, servicios ni clientes.

### R26-N23-G8C — native view and common unsigned producer (HOLD)
- G8B parent; E3-A1 ACK supplied by operator accepted with live ES delta,
  external save admission and ARM64 launcher build still pending.
- Candidate framed IPC fixture negotiates E2 native capability separately
  and an explicit native view tied to the existing extended session pin.
  No public grant, no second worker or new journal.
- Common unsigned draft and tree verifier tested against a second synthetic
  port; signed v1 manifest/catalogue remain SMG-only, pending joint
  multi-port schema. No catalogue or device changes.
- Contract, run instructions and remaining gates: R26_N23_G8C_IPC.md.

### PACK-R01-F2 (experimental Cloud transport)
Same native-tree/1 wire contract and signed file verification. PACK is an
explicit root/boot/selection-bound laboratory transport beneath the existing
projection. Native download, CLIENT rollout, NE physical qualification and
production remain HOLD. No EmuELEC modification required for this comparison.
See PACK_R01_F2.md in the source repository.

### SquashFS R01-G/H/I foundation — HOLD
EmuELEC 1.0.52 R32-FIX5 ACK accepted. Experimental signed image descriptor,
full-image cache adapter and loop-mount evidence added, without IPC or
runtime activation. PRELOAD_PROGRESSIVE remains blocked until block
verification and lifecycle integration. See SQUASHFS_R01_GHI.md.

### SquashFS R01-J4–J7 — experimental verity/preload lab
Ubuntu operator J2/J3-A established local and isolated remote dm-verity
operation. Signed descriptor /2, explicit verity geometry, isolated lab
mapping and verified range scheduling implemented; 31 targeted tests PASS.
No new IPC capability or production activation. Durable session integration,
adaptive runtime scheduling, recovery and physical NG/NE remain HOLD.
See SQUASHFS_R01_J4_J7.md.

### SquashFS R01-J8-B — adaptive laboratory
Ubuntu J8-A: verified 512 MiB cold preload 48.45 s, warm 1.72 s;
540.5 MiB VFS range metadata persisted. J8-B implements durable per-cache
reservation, fail-closed residual reconciliation, adaptive single-reader
background scheduling and testable media/foreground gates. 42 targeted
tests PASS. Real Ubuntu adaptive test, backend lifecycle integration,
live multimedia protection, IPC and NG/NE physical qualification remain
pending. No production activation. See SQUASHFS_R01_J8_B.md.

### SquashFS R01-K1 — reusable verified volume foundation
J8-B Ubuntu PASS: 42 tests; verified warm 512 MiB in 1.83 s; adaptive
window 576 MiB; persistent prefix 631230464 bytes; reservations and mount
released; permanent service active. K1 extracts authenticated admission
and verified volume lifecycle for later reuse by the existing native owner.
49 targeted tests PASS (7 new); Ubuntu kernel test of extraction pending.
No new IPC, daemon activation or production deployment. K2–K6 HOLD.
See SQUASHFS_R01_K1.md.

### SquashFS R01-K2-A — internal session binding / verified mount proof
K1 Ubuntu PASS (49 tests, warm 512 MiB 1.52 s, cleanup/release PASS).
K2-A binds a signed descriptor to the existing native selection, trusted
generation/digest pin and exact session identity, reuses durable reservation
and shared verified preload, and implements a separate SquashFS mount/bind
proof. 77 targeted tests PASS in development environment. Existing
native-tree/1 wire unchanged; backend dispatch and advertised SquashFS
capability remain HOLD. See SQUASHFS_R01_K2.md.

### SquashFS R01-K2-B–K6 — backend / IPC source integration
Ubuntu operator validation PASS: verified warm 512 MiB in 1.47 s,
cleanup/release PASS, persistent cache 604 MiB, GamingCloud active.
Experimental native-squashfs/1 extension of gaming-mixed/1; see
SQUASHFS_R01_K6.md for effective contract. Physical qualification HOLD.

### SquashFS R01-L/M — cache admission and runtime simplification
Native rclone cache cleaner, bounded admission wait, terminal USB_REQUIRED
when the authenticated image exceeds capacity or free-space protection
cannot be satisfied. MQPACK no longer selected by the native runtime;
historical lab artifacts preserved. No IPC schema changes. UI should
offer USB installation for USB_REQUIRED without silently retrying Cloud.
Development 174 tests, 19 skipped, zero failures. See SQUASHFS_R01_L_M.md.
Ubuntu source regression, NG/NE physical, production HOLD.

### SquashFS R01-N — consolidated MASTER NG candidate
R01-L/M Ubuntu PASS (174 tests, 19 skipped). Existing slot3 start consumes
the signed, boot/generation-bound pilot profile; ordinary mounts unchanged
when no valid pilot. Operator-only authenticated staged marker/descriptor/
verity tree, read-only preflight and safe disarm; no automatic restart.
No IPC wire changes; see SQUASHFS_R01_K6.md and SQUASHFS_R01_N.md.
Development consolidation full 3970 tests/39 skipped/same six prior
failures; final new focused 76 PASS. Exact final Ubuntu full regression,
tool qualification and NG/NE physical remain HOLD. No production release.

### SquashFS R01-O4 — direct dmsetup consumer
R01-N exact Ubuntu full PASS (3975 tests, 39 skipped). MASTER NG O2/O3
physical PASS: direct read-only dm-verity geometry works on kernel 4.9.269,
corrupt block refused (EIO/status C), protected services preserved.
Consumer now uses dmsetup and explicit owned read-only LOOP devices,
with recovery receipts and no veritysetup requirement. Producer unchanged.
Managed slot3 persistent VFS, temporary per-session verified volume, no
manual local port mount. No IPC changes. Integrated MASTER NG and NE
qualification pending; production HOLD. See SQUASHFS_R01_O4.md.

### SquashFS R01-O8 — reboot and runtime performance candidate
MASTER NG O6/O7: full dm-verity cache and warm replay physically fluid;
cold progressive replay had stutters. Reboot retained cache but lost volatile
pilot authorization. O8 persists explicit operator authorization and restores
a newly authenticated boot marker on slot3 start. Existing pilot requires
one explicit migration stage. Targeted regression 192 tests/24 skipped PASS.
Positive running proof no longer scans all tasks; negative exit proof retained.
Earlier adaptive pause/throttle; internal native IPC timings; unsigned trace
candidate tool. No wire changes and no EmuELEC consumer changes required.
Final per-game priority tuning, full Ubuntu, physical NG/NE and production HOLD.
See SQUASHFS_R01_O8.md.

### SquashFS R01-O10-C — warm path and running status
O9 MASTER NG persistent pilot reboot and warm replay PASS; 512 MiB warm
preparation 27 s, controller setup ~2 s, both cinematics fluid, R33-FIX1
voluntary exit success. O10-C groups adjacent warm verified reads up to
8 MiB, avoids speculative warm cache reads on a clean exact full-range
VFS hint (PAUSED, never falsely COMPLETE), removes redundant positive
systemd probe, preserves negative exit proof and checks exact dm-verity
status. Background pacing retains live identity checks and full fences
before/after reads. Conservative storage floor unchanged. No wire change.
199 directed tests / 24 skipped PASS. Warm/cold performance and exact
Ubuntu full regression pending. Cold priority profile requires signed
producer data; NE/client/production HOLD. See SQUASHFS_R01_O10.md.

### SquashFS R01-O12-D — evidence interoperability / E protocol
Cloud–Manager source interoperability: real recorder/collector, durable
authenticated local export, Manager import/replay/unsigned optimization
and signed synthetic Git baseline verified. Normal unverified trace tails
are distinct from actual trace loss; additive v1 candidate,
old reports unchanged. 45 directed tests PASS, no physical claims.
See repository R01_O12_D_E.md for reproducible Galaxy MASTER NG lab protocol.
No IPC/EmuELEC change. Physical NG/NE, cold progressive validation,
production signing/publication, rev18 and client deployment HOLD.

### SquashFS R01-O13 — GM-R08 source integration
Shared detached signed pointer/binding verification candidate avoids circular
catalog hashes; existing V2 profile and domains unchanged. Authenticated,
durable MASTER-to-Manager P5 ledger delivery via restricted SSH and private
receipt, lab timer templates not installed. Rev17 Git identity and historic
Galaxy artifact paths recorded; live independent descriptor pin and local
image/tree verification remain HOLD_INPUTS. R01-O12-E protocol READY, no
physical test. See R01_O13.md. No IPC/frontend/multimedia change; rev18,
production signing/publication, physical NG/NE and client deployment HOLD.
