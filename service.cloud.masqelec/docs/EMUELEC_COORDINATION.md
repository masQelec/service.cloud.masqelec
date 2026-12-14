# Cloud masQelec ↔ EmuELEC — coordinación de desarrollo

Fecha: 2026-12-14. C02/C03 implementados parcialmente en laboratorio. El contenido original describe el diseño inicial; el contrato vigente de laboratorio es [Gaming v1](gaming-v1/README.md).
Rama Cloud: `feature/emuelec-coordination`, creada desde `21` (addon.xml 2.3.36).
Responsable del contrato: proyecto Cloud masQelec. Consumidor: proyecto EmuELEC-Addon.
Continuidad EmuELEC: https://github.com/masQelec/EmuELEC-Addon/blob/docs/continuity-2026-12-14/docs/CONTINUITY_2026-12-14.md

## 1. Objetivo y evidencia

Cloud debe seguir operativo como infraestructura independiente de Kodi, conceptualmente como Tvheadend, con interfaz Kodi separada y actividad reducida durante gaming. Juegos locales y USB no dependen de Internet, OAuth, montajes remotos ni catálogo Cloud. La disponibilidad remota es una dimensión distinta de la seguridad para detener Kodi.

Informe del operador/Codex: última ventana de seis rondas Galaxy cancelada en DRAINING (0/6), Kodi activo, pausa liberada, temporizadores desarmados. No se conoce el trabajador culpable. Arranque sin Internet es hipótesis a verificar, no causa acreditada. Recuperaciones anteriores PASS, no prueban fiabilidad general. PortMaster 19 pruebas de laboratorio PASS; Galaxy NG físico PASS; NE, relevo completo y 0.0.7 pendientes.

Inspección de service.py en rama 21, blob fd02df08a5a3673d9007bf82d8536f6a633c6ff0:
- CHECK_TICK_SECS=60 (línea 72); _last_update_ts/_last_clean_ts inicializados a cero (86–87).
- _mounts_ready (346 ss.) distingue montaje presente de salud remota y protege migración.
- _retry_storage_startup (814–833) reintenta fase diferida por fence; no demuestra recuperación universal tras pérdida de Internet.
- _startup_maintenance_wrapper (1228–1276) aplaza sin red/montajes, ejecuta sincronización/limpieza/escaneo según condiciones.
- _stop_workers (1428–1440) espera compartida 3 s y registra pendientes; no garantiza drenaje.
- run_service inicia trabajadores PVR con xbmc.executeJSONRPC, bootstrap, recuperación, normalización, autostart, secuencia de inicio y periódicos (1503–1744).
No asumir que todos se ejecuten en cada retorno a Kodi: auditar guardas reales y versión local.

## 2. Propiedad y límites

Cloud es único propietario de montajes rclone, OAuth, credenciales, normalización/migración, catálogos Cloud, mantenimiento y política de admisión de sus trabajos. EmuELEC es único propietario de supervisión de juego, ciclo Kodi/ES/port, almacenamiento ROM local/USB, cachés/partidas y restauración de la sesión. Tvheadend conserva su servicio y grabaciones; Cloud no sustituye Tvheadend. Kodi conserva UI, settings y operaciones que requieren xbmc/JSON-RPC; nunca ejecutar llamadas a xbmc desde daemon sin puente explícito. No duplicar trabajadores ni escritores de tokens; respetar fences, migración y guardas actuales. EmuELEC no toca credenciales ni controla rclone directamente.

No cambios en producción, firmware, ramas 21/master, manifiestos obligatorios, timeout/KillMode globales ni publicación automática. No matar rclone indiscriminadamente, desmontar nube en uso, suspender hilos a la fuerza ni declarar READY por timeout. No divulgar secretos, IP privadas ni registros de usuarios en GitHub.

## 3. Conectividad y recuperación offline

Estados independientes: modo operativo NORMAL / DRAINING / GAMING / MAINTENANCE; conectividad OFFLINE / ONLINE / DEGRADED; salud por montaje ABSENT / MOUNTED_UNVERIFIED / READY / DEGRADED / RECOVERING (nombres propuestos).
Arranque sin red: daemon y Kodi no esperan montajes para estar operativos. Mantener tareas pendientes durables. Detectar cambios de red y comprobar conectividad real, DNS, servicio remoto y OAuth de forma diferenciada, con timeout corto. Reintento no bloqueante, progresivo (propuesta 10,20,30,60,120,300 s, jitter, tope configurable), reactivación al recuperar red, sin bucles agresivos; una sola operación por cuenta/montaje y fencing existente. Respetar 429/Retry-After y distinguir auth inválida de falta de Internet. No desmontar automáticamente un FUSE vivo por un fallo temporal. Tras recuperar red, reconciliar montajes y luego tareas dependientes, sin duplicados. Durante GAMING local, diferir reintentos costosos; mantener señal ligera de conectividad. Si hay lectura o grabación remota real, preservar operación necesaria. No limpieza destructiva ni borrados por ausencia temporal de red/montajes; validar catálogos locales y condiciones seguras.

## 4. Clasificación de tareas (provisional; auditar una a una)

| Tarea | Política GAMING |
| --- | --- |
| Daemon, IPC, estado mínimo, supervisor | Mantener |
| Montajes rclone existentes y lecturas/escrituras necesarias | Mantener, no desmontar |
| Tvheadend, grabaciones, BlueZ, red | Preservar independientes |
| Conectividad ligera, comprobación local mountinfo | Mantener con bajo coste |
| OAuth necesario para operación activa | Mantener mínimo; demás renovar al salir o antes de caducidad |
| Reintentos de montaje sin consumidor, normalización, migración, cutover | Aplazar si seguros; transacción crítica no interrumpible bloquea admisión |
| Bootstrap/sync STRM, generación/descarga de catálogo, informes, logs remotos | Aplazar o cancelar cooperativamente, preservar trabajo pendiente |
| Limpieza/escaneo biblioteca, PVR dependiente de Kodi, notificaciones | Pausar y reanudar con Kodi disponible |
| Vigilancia básica Tvheadend independiente de Kodi | Mantener solo lo necesario |
| Comprobaciones y descarga de actualización firmware/addons | Aplazar |
| Aplicación de firmware/migración crítica activa | Incompatible con admisión; no empezar en GAMING |
| Cloud Gaming futuro | Priorizar lectura/descarga imprescindible para juego activo; resto aplazado |

El inventario real debe identificar función, intervalos, locks, procesos hijos, dependencia de Kodi/red, efectos persistentes, capacidad de cancelación, límites y condición para reanudar. Clasificar según fase efectiva de la operación, no solo nombre de trabajador.

## 5. Contrato compartido v0 (BORRADOR, no API existente)

Cloud publica especificación versionada, esquema y fixtures en esta rama antes de que EmuELEC integre implementación real. Transporte recomendado socket Unix con permisos restrictivos y autorización local; identidad del solicitante derivada del sistema, no confiar solo en JSON. No exponer TCP ni credenciales. Ubicación y nombres concretos por acordar tras auditar mecanismo actual. Mantener compatibilidad con adaptador de pausa existente si posible.

Operaciones semánticas propuestas:
- capabilities/status: versión de protocolo, capacidades, boot_id, estado operativo, conectividad, montaje por identidad no secreta, trabajo activo/bloqueante con motivo y tiempo, sesión activa.
- prepare_gaming: session_id único, boot_id, tipo local/USB/cloud, deadline acotado y necesidades de almacenamiento; cerrar admisión de trabajos incompatibles atómicamente. Resultado READY / DRAINING / BLOCKED / UNSUPPORTED; no depende de red si fuente local/USB y no hay fase crítica. No detener Kodi hasta READY válido de la misma sesión.
- status/session: consultar progreso y bloqueo por tarea, no esperar indefinidamente.
- confirm_gaming: activar perfil tras preparación, antes del relevo de Kodi; no ventana de carrera entre READY y cierre de Kodi.
- release/cancel: idempotente, solo sesión autorizada, liberar admisión y reprogramar trabajos al restaurar Kodi o cancelar antes de detenerlo.
- recovery/reconcile: propietario independiente del proceso Kodi, estado persistido atómicamente, boot ID y sesión, lease/heartbeat si necesario. Expiración o reinicio no autoriza reanudar operaciones incompatibles mientras juego siga activo; reconciliar estado con supervisor y recuperación. Si IPC cae, no asumir READY ni abortar una grabación; recuperar sesión de forma segura.

Objetivo inicial DRAINING <=15 s para trabajo aplazable (propuesta, medir). Si una tarea crítica no puede terminar, devolver BLOCKED con causa y no parar Kodi. Cancelación cooperativa y timeout por subprocess; evitar espera de red bajo locks. READY requiere ausencia de trabajo incompatible, incluidas operaciones hijas, no meramente hilos marcados como parados. Reanudar una sola vez, sin tormenta de trabajos atrasados. Los plazos no son autorización para matar procesos.

Estados, códigos de error, semántica, campos obligatorios, autenticación, compatibilidad y tests de contrato deben quedar definidos antes de integración. EmuELEC puede usar mocks versionados, no inventar una API ni declarar E2E PASS con mocks. Incompatibilidad/Cloud no disponible: no detener Kodi a ciegas; determinar seguridad con mecanismo acreditado. Offline no equivale a indisponibilidad del controlador local.

## 6. Migración Cloud por fases

C01: reproducir e identificar DRAINING con logs/estado sin exponer secretos; confirmar o refutar arranque offline; auditar inventario y mecanismos locales, sin sobrescribir cambios no publicados.
C02: corregir planificación y recuperación offline en versión actual; tiempos acotados, trabajos aplazables; no esperar daemon completo.
C03: contrato mínimo, pausa selectiva y recuperación, fixtures y tests de contrato. Entregar commit consumible y procedimiento de prueba física autorizado.
C04: persistir tareas, boot_id, fechas de última ejecución exitosa, pendientes, versión/configuración, motivos de aplazamiento; recuperar tras reinicio Kodi/daemon/sistema. Usar monotónico para plazos de sesión y reloj persistente para planificación con validación de cambios de reloj.
C05: extraer infraestructura a servicio systemd independiente; auditar Python e imports xbmc, configuración, permisos y rutas. Mover trabajadores por grupos con propietario único, migración y rollback. UI Kodi se reconecta por IPC; operaciones xbmc se ejecutan mediante frontend cuando disponible. Medir CPU/PSS/I/O; no inventar objetivos de rendimiento acreditados.
C06: integración E2E y validación NG/NE con EmuELEC. Tercer montaje gaming, catálogos y caché remota posteriores.

## 7. Aceptación y regresiones

Arranque offline; regreso de Internet y montaje sin reinicio; pérdida DNS/HTTPS, OAuth inválida y 429; montajes vivos durante caída; no limpieza destructiva offline; local/USB con 0 montajes; reintento aplazable durante DRAINING; operación crítica bloquea; carreras de admisión/duplicados; cancelación y expiración; recuperación de supervisor, daemon, Kodi y boot; grabación Tvheadend preservada; no interferencia rclone; no reanudación prematura; permisos IPC y sesión ajena rechazada; rollback; no duplicar mantenimiento al volver a Kodi. Medir NORMAL/GAMING y tiempos de transición. Probar NG y NE por separado. Conservar evidencia y marcar LAB vs FÍSICO vs BLOCKED.

## 8. Coordinación entre proyectos

Cada Codex trabaja exclusivamente su repositorio. Antes de iniciar: git status, rama, HEAD, cambios locales y remotos; preservar todo WIP, no reset/clean/stash automático. Cloud usa feature/emuelec-coordination y EmuELEC su rama local de desarrollo documentada; no basarla en master histórico sin importar WIP de forma segura. Usar worktrees si necesario. No ejecutar dos agentes sobre el mismo worktree ni sobre el mismo piloto físico. Leer este documento y la continuidad EmuELEC antes de cada fase.

Cloud es fuente de verdad del contrato: cambios se documentan primero, bump versión si incompatible y publicar commit de desarrollo solo con autorización correspondiente. Mantener STATUS_EMUELEC.md con estado, commit exacto del contrato/implementación, versión, capacidades, fixtures/tests, bloqueos y próximo paso. EmuELEC registra qué commit y versión consume, verifica con mocks y contrato real; no importa módulos privados Cloud. Cambios del consumidor se proponen mediante documento/issue y se acuerdan en el proyecto Cloud. No duplicar especificaciones divergentes. Entregas sincronizadas por commits y resultados, no por memoria del chat ni supuesta ejecución en segundo plano.

Para piloto, acordar una única ventana y propietario: Cloud prepara build/rollback y verifica estado; EmuELEC consume el contrato y ejecuta sesión, con recuperación independiente. Registrar ambos SHA, versiones, firmware, arquitectura, hashes de artefactos, resultados y rollback. Ningún agente instala/reinicia/actualiza el equipo durante prueba del otro. No publicar releases hasta aprobar compatibilidad mutua y autorización.

## 9. Estado inicial histórico

Solo documentación. Rama de coordinación creada; no se ha implementado daemon, API ni corrección. La causa real de DRAINING continúa pendiente. Mantener perfiles y pruebas EmuELEC anteriores; no bloquear desarrollo local/USB por la migración completa. No se han ejecutado pruebas nuevas.

## 10. C02/C03 de laboratorio

Se incorporó el gate acreditado del piloto 2.3.36.1 y se añadió
un controlador v1 local independiente de Kodi. LOCAL/USB pueden
obtener READY con cero FUSE en laboratorio. CLOUD se bloquea por
recurso solicitado mientras no haya un verificador autorizado.
El consumidor debe conservar sus comprobaciones de PVR, firmware,
supervisor y cgroups. La puerta histórica de dos FUSE se aplica
solo a fuentes que los requieran cuando se actualice EmuELEC.

El planificador legacy usa pendiente explícito, fetch con plazo fuera
del fence escritor y reintentos con backoff. Los montajes en uso no
se reinician durante esa recuperación. El estado, límites, pruebas,
rollback y traspaso están en [STATUS_EMUELEC.md](STATUS_EMUELEC.md).
C04, C05, firmware, producción e integración física quedan fuera de esta entrega.
