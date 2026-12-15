# C07-A5/C07-C1 · Inventario y caché de recursos

## Inventario incremental

`lib/gaming_inventory.py` conserva intenciones y revisiones confirmadas
en un diario privado y atómico. La entrada incluye ID estable, ruta
relativa, tamaño y SHA-256. Las altas y modificaciones requieren prueba
de tamaño y hash en el destino de la ruta concreta, después de que
la VFS indique que no hay escrituras pendientes. Las bajas se confirman
solo ante ausencia acreditada de una ruta conocida. Un error de red
mantiene el pendiente. Si aparece una intención nueva mientras se verifica
la anterior se descarta la prueba obsoleta. El consumidor incremental
recibe únicamente confirmaciones y bajas explícitas.

El prototipo utiliza un proveedor de pruebas inyectado. Quedan por
acordar el origen de eventos administrativos y el envío firmado al MASTER.
Una copia desde el explorador puede permanecer en caché y el evento de
la copia no confirma una subida. La reconciliación operará sobre rutas
conocidas, con verificación de contenido solo donde proceda, agrupando
cambios. Se evita recorrer todo el montaje tras cada copia y se evita
usar inotify de FUSE como prueba de cambios remotos.

## Caché local

`lib/gaming_cache.py` recibe un conjunto de rutas conocidas del catálogo
y un lector inyectado. Verifica tamaño y SHA-256, comprueba reserva
de espacio, conserva objetos por hash y hace visible el conjunto del
juego mediante activación atómica. La LRU respeta recursos reservados y
sesiones activas. Al reabrir el estado, limpia transferencias incompletas
de staging y conserva los objetos verificados. El cierre de sesión
requiere el mismo boot ID y confirmación de salida del runtime antes
de liberar un pin. Un trabajo interrumpido puede reutilizar objetos
completos.

Los scripts bajo `ports_scripts/` y los datos bajo `ports/` se
descargan y verifican localmente antes de cualquier lanzamiento. El
consumidor debe acreditar procedencia, ABI, rutas, permisos y sandbox.
Debe montar los recursos verificados como solo lectura y asignar a los
ports que escriben un espacio persistente por juego fuera de la caché.
Los enlaces de la vista de laboratorio organizan archivos y no son una
barrera de seguridad.

Saves, savestates, configuración, favoritos y estadísticas son locales
y persistentes. EmuELEC aportará sus rutas verificadas y la identificación
estable por juego. Las pruebas sintéticas conservan escrituras de un port
al liberar y limpiar la caché. Los datos personales se mantienen también
fuera de cualquier actualización de catálogo y cambio de cuenta.

C07-C1 usa almacenamiento simulado. Falta integrar transporte real,
medir peticiones y latencia, y acreditar en EmulationStation navegación
desde catálogo local y lanzamiento desde caché válida. gaming-v1 conserva
`CLOUD_RESOURCE_UNVERIFIED`. LOCAL y USB siguen bajo su flujo vigente.
