# C14-C1 — Observación independiente de Gaming

Continuidad sobre C14-A/B, commit
11e2d6f97de271ff6d5ee4b596b75927573dcfd5 (20 pruebas PASS en Ubuntu).

## Corrección

storage_observation.presence() clasificaba cualquier FUSE bajo
/storage/.mnt/ como multimedia parcial cuando no existía el layout
completo. Un tercer montaje Gaming aislado podía por ello convertirse
en una señal de recuperación multimedia. La clasificación se limita
ahora a las dos raíces multimedia y sus cuatro destinos legacy/bind.
Los montajes ajenos no cuentan. Una ocupación inesperada de un destino
multimedia se mantiene como parcial, no como prueba de salud.

El daemon reutiliza la misma instantánea mountinfo para exponer dos
campos adicionales dentro de storage (IPC interno C05-B):

- gaming_presence: ABSENT, PRESENT_READ_ONLY, DEGRADED o UNKNOWN.
- gaming_mount_health: NOT_MOUNTED, UNVERIFIED o UNKNOWN.

Se reutiliza gaming_storage.observe_mount con el modo crypt decidido
para GamingCloud. Una topología presente no prueba acceso, autorización
OAuth, salud efectiva ni contenido verificado. No se toca el FUSE ni
se consulta OneDrive. La observación sigue disponible offline y durante
Gaming. Gaming v1 y CLOUD_RESOURCE_UNVERIFIED no cambian.

## Límites deliberados

El coordinador GamingRecovery sigue restringido al laboratorio. No se
registran nuevas rutas operativas de escritura, recuperación OAuth ni
arranque de rclone; esos pasos dependen del lector real, la unidad
supervisada y los permisos del objetivo. Multimedia sigue siendo
responsabilidad de Kodi y sus guardas. No se sustituye JSON-RPC por
respuestas de inactividad inventadas: las operaciones que pueden
afectar a Tvheadend, grabaciones o reproducción requieren conservar
las comprobaciones de actividad existentes.

## Validación

Pruebas dirigidas: test_storage_observation_gaming, test_storage_retry,
test_cloud_daemon. Comprobar la independencia de los tres slots,
offline, topologías inválidas, mounts apilados y compatibilidad
legacy. No iniciar servicios ni hacer pruebas de escritura en el host.
La observación física bajo systemd sigue pendiente.

## C14-C1 · Compatibilidad con R14 EmuELEC

Los campos gaming_presence y gaming_mount_health son exclusivos de la
observación interna C05-B. Gaming v1 status conserva exactamente los
nueve campos storage del esquema publicado; no exporta las extensiones.
La prueba dirigida test_v1_status_keeps_storage_schema_closed cubre
status sin sesión y con sesión LOCAL. CLOUD sigue bloqueado hasta la
integración operativa del verificador, sin anunciar nuevas capacidades.
