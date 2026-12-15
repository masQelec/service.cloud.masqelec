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

## C07-D · Captura acotada y recuperación

`LocalEvents` observa directorios registrados explícitamente en Linux.
El cierre, movimiento o borrado produce una intención duradera, incluso
antes de tener prueba de la subida. `capture_tick` reúne intenciones y
procesa como máximo 32 rutas por lote. El cursor rota para que un fallo
en una ruta no impida procesar las demás. Directorios nuevos, eventos
perdidos o reinicios se reconcilian por páginas de rutas conocidas y
discrepancias para revisión. La interfaz previa emite cambios confirmados
con revisión, ID, plataforma, ruta, tamaño y SHA-256 cuando corresponde.
El ID provisional de captura es UUIDv5 de biblioteca y ruta conocida.
Un cambio de ruta aparece como baja y alta en este diario. La identidad
estable de juego se conserva en el catálogo, con mapeo acordado con
EmuELEC en lugar de inferir renombres solo por nombre o por hash.

Ubuntu rclone 1.60.1-DEV expone `vfs/stats`, `core/stats` y
`core/transferred`. La última RC devuelve historial reciente, no una
bitácora duradera. El endpoint `vfs/queue` devuelve 404. La cola VFS
distingue pendientes y activos; el historial puede señalar el final
de un intento o un error. Los bytes de caché incluyen objetos que ya
pueden estar subidos, y `core/stats` no abarca toda la cola VFS.
La confirmación fuerte compara la huella de un fichero local estable
con la lectura exacta desde un lector remoto autorizado ajeno a la
caché de escritura. Si falta esa prueba se conserva la intención.
Una ausencia solo confirma una baja solicitada cuando el lector
acredita ausencia de la ruta exacta. La reconciliación externa no
publica bajas. Los cambios fuera de las rutas conocidas necesitan
un aviso incremental del proveedor o un registro explícito de rutas.

El worker y las integraciones se han ejecutado contra datos sintéticos.
El observador no se instaló en el montaje real ni inició lecturas de ROMs.
Antes de activarlo falta acreditar el lector remoto y el presupuesto de
hash/transferencia con archivos reales autorizados.

## C07-C2 · Conexión propuesta con gaming-v1

`LocalCatalog.verified_selection` abre solo la plataforma necesaria de
la generación firmada y activa localmente. `prepare_cloud` exige la
clausura exacta de IDs solicitados, verifica ROM o discos, BIOS y
dependencias de un port mediante tamaño y SHA-256 e incorpora el conjunto
completo a una vista local anclada a sesión y boot ID. Usa exactamente
el mismo límite de 16 IDs de v1. El objeto devuelto describe recursos
locales. No otorga READY ni autoriza ejecución.

La preparación podrá ir antes de solicitar `prepare_gaming`, fuera del
plazo de drenaje de 15 segundos. El controlador de confianza debe
comprobar la misma identidad de sesión y boot, revocar al cancelar,
retener los pins durante el juego y liberarlos solo tras confirmar el
cierre de procesos. La devolución de una ruta local no autoriza a
ejecutar scripts recibidos por el catálogo. Se necesita aprobación del
lanzador, un runtime confiable y permisos mínimos por SoC. La caché
protegida sigue separada de saves, savestates y configuraciones.

El adaptador no está conectado al controlador v1. Se conserva
`CLOUD_RESOURCE_UNVERIFIED` y el comportamiento LOCAL/USB. Quedan
pendientes el transporte remoto autorizado, el IPC entre ambos
proyectos y el piloto coordinado.

## C07-A7 · Acuerdo de laboratorio para el lanzamiento v2

Cloud prepara los recursos de la generación firmada y EmuELEC consume
la vista local previa al drenaje. El consumidor aporta el SHA-256 de su
generación y Cloud lo coteja bajo el lock de catálogo antes de resolver
la selección. Si cambió, el consumidor recarga y vuelve a solicitarla.
Esta extensión requiere negociación de
capacidad entre ambos controladores. El prototipo no altera el payload,
el límite de IDs, los resultados ni el plazo de `gaming-v1`. Mientras no
se acredite la conexión efectiva, CLOUD sigue en `CLOUD_RESOURCE_UNVERIFIED`.

- La política del preparador v2 declara `max_files`, `max_bytes` y
  `max_concurrent` por instalación. El recuento cubre las rutas únicas de
  la clausura exacta, la suma cubre sus tamaños lógicos y la reserva se
  verifica en el volumen real antes de descargar. La deduplicación por
  hash reduce uso físico. Una instancia comparte el límite de admisión
  y la caché serializa las mutaciones. El rechazo temprano permite
  ajustar la política sin dividir juegos ni ignorar dependencias. El
  borrador v2 sin publicar retira el tope de 64 de las listas de
  lanzamiento y conserva los límites de tamaño y cardinalidad del
  paquete completo. Los fixtures anteriores siguen validados. Antes de
  publicar una lista que supere 64 entradas, comprobar que el consumidor
  anuncia el esquema actualizado y la capacidad del preparador v2.
- `launch.discs` fija el orden de los discos. El prototipo prepara CHD,
  ISO y PBP autocontenidos con sus BIOS y genera `launch.m3u` en staging,
  con rutas relativas a la vista privada, en orden firmado. Un motor con
  soporte de playlist recibe esa entrada; el cambio de disco usa su
  control nativo y el índice de la lista, sin descargar durante el juego.
  En RetroArch se expulsa el disco desde el menú rápido, se elige un
  índice existente y se inserta ese disco. El selector usa las entradas
  verificadas; no se añade una imagen desde un navegador de archivos.
  Los adaptadores sin soporte acreditado quedan bloqueados. Los índices
  guardados se prueban por motor antes de fijar su formato persistente.
  El adaptador debe usar un directorio de partidas por ID estable del
  juego, ya que el M3U generado comparte el nombre `launch.m3u` con
  otras sesiones. [Control de discos de Libretro](https://docs.libretro.com/guides/disc-swapping/).
- C07-C3 añade `disc_files` a las selecciones CUE/GDI simples y múltiples.
  Las claves son IDs de discos seleccionados y los valores son listas
  ordenadas de IDs `disc_file` del mismo catálogo firmado. El verificador
  compara las referencias internas después de comprobar hash y tamaño y
  antes de activar la vista. Solo admite rutas relativas dentro del
  directorio del descriptor, respeta nombres y orden y reconoce BIN, IMG,
  pistas de audio, CDTEXT y sidecars SBI/SUB del mismo nombre base. CHD
  sigue disponible como disco autocontenido. Las referencias comunes
  entre discos comparten ID, objeto y pin. No seguir referencias fuera
  de la vista ni M3U aportados como contenido. Cuando un motor requiera
  una variante de sintaxis o de sidecar fuera de este perfil, certificar
  primero esa variante con una extensión del perfil verificado.
- Todos los discos, BIOS y dependencias permanecen fijados por sesión y
  boot hasta confirmar la salida del motor y sus descendientes. El M3U
  se activa en la misma transacción que la vista. EmuELEC conserva por
  separado partidas, mandos, configuración y datos de escritura del port.

La prueba del consumidor abre el catálogo firmado offline, genera
gamelist y marcadores locales y resuelve la selección en Cloud antes de
entrar en el motor. Una sesión fallida conserva sus pins hasta acreditar
la salida. Los resultados del host no validan por sí mismos los núcleos
PSX/Dreamcast ni el frontend integrado en NG/NE. La publicación de
entradas `disc_files` requiere que el consumidor anuncie esta extensión
del borrador y que el adaptador del motor acepte los formatos elegidos.

## C07-A8 · Recibos de recuperación

El inventario acepta páginas acotadas de huellas locales anteriores a
la interrupción. Cada ruta exige una prueba de contenido remoto con
tamaño y SHA-256. Una observación actual o una baja posterior prevalece
sobre la huella antigua. Las ausencias y los fallos de lectura no
publican bajas a partir de esos recibos.

Se incorporaron los tres recibos conservados de C07-A7 en un diario
privado de laboratorio, con tres lecturas exactas por RC, sin solicitar
listados y sin duplicar revisiones al repetir la página. El contador de
1.258 transferencias carece del historial individual duradero necesario
para reconstruir el resto sin una fuente de rutas. El tráfico interno
de rclone hacia OneDrive queda fuera de esta medición.

## C07-A9 · Generación inicial y continuidad

Una única pasada de metadatos por los cuatro prefijos Gaming fija la
generación inicial en un archivo privado con hash. Se exige un corte
tranquilo de VFS y del diario antes y después. Los permisos del proveedor
son los del rclone Ubuntu ya autenticado; el recolector solicita solo
listado, sin descargas colectivas ni hashes remotos. rclone puede hacer
peticiones internas adicionales. No se programa un barrido recurrente.

El listado produjo 1.888 rutas utilizables y dos nombres fuera de la
gramática de distribución. Las tres huellas previas se conservan como
evidencia histórica cuando coinciden ruta y talla. No se promueven a la
versión actual sin prueba de contenido. Una reconciliación exacta posterior
comparó talla, fecha y SHA-256 con la caché local para un recurso pequeño.
La vista efectiva tiene un recurso verificado y 1.887 pendientes. Solo
los recursos con SHA-256 acreditado pueden entrar en un catálogo preparado
para descarga. El identificador de generación resulta del corte inicial,
la vista efectiva incorpora revisiones contiguas del diario.

Después del corte, aplicar exclusivamente altas, modificaciones y bajas
confirmadas. Una reconciliación acotada compara rutas conocidas, sin
convertir una ausencia o un error en baja. La ejecución posterior del
recolector devuelve el resumen persistido sin volver a llamar al remoto.
[Control de rclone](https://rclone.org/rc/#operations-list-list-the-given-remote-and-path-in-json-format).

## C08 · Publicación por correspondencia verificable

Conservar la generación `0b16f1f28827` y su diario. Tiene 1.888 rutas
válidas, dos excluidas, un recurso verificado vigente y 1.887 pendientes.
Una huella histórica permanece pendiente hasta acreditar la revisión
actual. Se priorizan incorporaciones nuevas con fuente original local y
las comprobaciones precisas solicitadas a partir del diario.

1. Registrar ruta, versión y longitud del recurso inventariado. Calcular
   el SHA-256 de los originales disponibles localmente y guardar su
   procedencia. Nombre y tamaño únicamente sirven para elegir candidatos.
2. Obtener prueba independiente del objeto remoto exacto y de la revisión
   lectora. Aceptar un recibo autenticado que vincule esa revisión con el
   SHA-256 completo, o una lectura en claro acotada que lo confirme. Si
   el recibo falta, mantener pendiente. No convertir hashes del cifrado,
   coincidencias nominales o datos de otra generación en SHA-256 remoto.
3. Distinguir `INVENTORIED`, `LOCAL_HASH`, `REMOTE_CORRESPONDENCE`,
   `VERIFIED`, `PENDING` y `EXCLUDED`. Verificar de nuevo el flujo local
   y generar la tabla de hashes por bloque solo cuando coincidan ambos
   SHA-256. Firmar el descriptor a través del paquete vinculado al
   manifiesto del catálogo. La función de laboratorio `build_integrity`
   consume una prueba ya acreditada. La obtención y custodia de recibos
   reales sigue en el flujo de publicación.
4. Si cambia un objeto publicado, preparar revisión nueva y verificar
   antes de activar. Mantener la generación vigente y su anterior
   mientras sigan referenciadas. Los bloques activos permanecen sujetos
   a verificación. Registrar bajas confirmadas mediante el diario o una
   comprobación acotada.
