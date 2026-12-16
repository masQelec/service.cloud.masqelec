# Cloud Gaming — arquitectura de almacenamiento y catálogos

## Decisiones vigentes al cierre de C11

- Ubuntu es el único escritor de OneDrive Gaming. OneDrive contiene
  los recursos cifrados de videojuegos. MASTER y CLIENTES comparten
  una autorización lectora Gaming. Acreditar el permiso efectivo
  antes de distribuir el perfil.
- El catálogo firmado, los paquetes por plataforma y las imágenes
  estáticas se distribuyen mediante GitHub. El gamelist se genera
  desde el catálogo local en el consumidor EmuELEC. Los vídeos
  de presentación quedan fuera de Cloud Gaming.
- El trabajo futuro de Cloud Gaming continúa en
  `feature/gamingcloud-integration`. El daemon C05-B es el
  backend candidato independiente de Kodi. Conserva su selector
  de propiedad y su activación controlada.
- La lista negra MAC eth0 del addon de mantenimiento queda
  aplazada. El cifrado legacy es infraestructura histórica.

Los apartados C07–C10 conservan decisiones y evidencias por fase.
Las menciones a lectores separados o materialización completa
preferente corresponden a esas fases.

Fecha inicial: 2026-12-14. Revisión de permisos y distribución de catálogos: 2026-12-15. Estado: DISEÑO ACORDADO / implementación y validación física pendientes.
Este documento complementa EMUELEC_COORDINATION.md y el contrato gaming-v1, sin modificarlo.

## 1. Referencias y alcance

- Base pública de integración Cloud: c249255ff46fb528651d63a1f5c0b75ae2bf1840.
- Contrato v1: 2ebff0c03f72b4db86480283e52c54ee202aa9da.
- Implementación C03-R: d8f9273039597c76dc73160ca0a3f8724056dd71.
- C05-B reportado por el operador como PASS LAB en rama local feature/cloud-persistent-daemon, HEAD c16d5767b613dba5d86b67ace17692c9e7d9b47f; no se ha verificado el commit remoto ni el piloto físico.
- Consumidor: [continuidad EmuELEC R11/R12](https://github.com/masQelec/EmuELEC-Addon/blob/docs/continuity-2026-12-14/docs/CONTINUITY_2026-12-14.md).
- C05-C/C07-A: integración de almacenamiento y propiedad del daemon. C07-B: publicación y sincronización de catálogos. C07-C: caché/descarga y verificación de recursos para gaming remoto (nombre de subfase propuesto).

No modificar el candidato C03-R durante la integración del consumidor. LOCAL y USB no dependen de la nube. CLOUD continúa devolviendo CLOUD_RESOURCE_UNVERIFIED hasta disponer de verificación efectiva. No hay PASS físico nuevo ni autorización implícita de despliegue.

## 2. Cuenta Gaming y almacenamiento

Decisión del operador: OneDrive Personal gratuito de 5 GiB para desarrollo, cuenta de 5 TB cuando el proyecto esté consolidado. La cuenta de laboratorio fue autenticada en Ubuntu y rclone about informó 5 GiB totales, 0 B usados y 5 GiB libres. Identidad distinta de las cuentas multimedia corroborada en C07-A2 según informe del operador. No repetir autenticación sin necesidad. El archivo OAuth se conserva fuera de Git en el entorno privado del operador; su ruta local concreta no pertenece a esta documentación pública.

Tercer montaje opcional e independiente. Nomenclatura propuesta: remote lógico gaming, account3.conf en el directorio de configuraciones aisladas y /storage/.mnt/cloud/3. Confirmar nombres, wrapper y unidad systemd al inspeccionar convenciones reales. Los dos montajes multimedia actuales y sus cuatro binds no se modifican. La ausencia de Gaming no bloquea multimedia ni juegos LOCAL/USB.

En la base 21, validate_master_layout exige dos OneDrive y dos Google Drive; general_only rechaza OneDrive no reconocido; el plan y el runtime MASTER enumeran dos configuraciones aisladas. Adaptar de forma explícita y compatible, no quitar las validaciones estructurales. Mantener el formato multimedia existente y separar la compatibilidad/capacidades Gaming. Rechazar identidad de unidad duplicada, configuración incompleta o propietario no autorizado. No añadir una sección nueva al archivo general sin adaptar y verificar el inventario.

Cifrado: para contenidos autorizados, mantener la política de privacidad del operador de cifrado de contenido con nombres visibles, claves Gaming independientes y separación respecto a OAuth. Revisar la compatibilidad con los mecanismos existentes sin copiar claves. No utilizar cifrado para eludir controles de derechos de autor o condiciones del proveedor. No publicar secretos, configuraciones reales, tokens renovables ni claves en Git; evitar entregar credenciales del MASTER a CLIENTES. Ubuntu es el único escritor y administrador de contenido Gaming. MASTER y CLIENTES son lectores estrictos, incluido catálogo y media. Separar credenciales de administración y acceso lector; un montaje --read-only por sí solo no acredita el mínimo privilegio OAuth. Diseñar autenticación, rotación y revocación del acceso lector sin distribuir credenciales de escritura. Si el proveedor no permite delegar lectura de forma segura, evaluar un servicio de entrega autenticado de solo lectura; no habilitar clientes con credenciales administrativas. Revisar MQC2 y su modelo de seguridad, sin asumir que una envoltura cifrada convierte un secreto compartido en acceso restringido.

Cloud será propietario de los montajes, recuperación, credenciales y transferencias. Usar propietario único por cuenta y los fences/leases existentes; migrar progresivamente a daemon, nunca duplicar escritores entre daemon y Kodi. Distinguir enlace, ruta, DNS, HTTPS, OAuth, cuota, topología y salud. Backoff, jitter y Retry-After; no desmontar un montaje vivo por fallo temporal. Preservar datos y operaciones críticas, y diferir trabajo no imprescindible en GAMING. No hardcodear cuota, rutas remotas de identidad de juegos ni IDs de cuenta. Cambio de cuenta futuro mediante configuración, reconciliación y verificación de contenidos, con rollback.

## 3. Propiedad de los catálogos y separación de proveedores

Revisión de arquitectura del operador, 2026-12-15: OneDrive Gaming almacena ROMs, BIOS y ports autorizados. Los catálogos, gamelist, metadatos y recursos gráficos autorizados se generan y mantienen localmente en MASTER; Cloud los distribuye mediante el repositorio masQelec/cloud.masqelec. Esta decisión sustituye la propuesta anterior de publicar catálogos en OneDrive mediante Ubuntu. Ubuntu continúa siendo único escritor de OneDrive Gaming; MASTER y CLIENTES mantienen acceso lector. MASTER es el publicador autorizado de catálogos en GitHub, no escritor de OneDrive.

Reutilizar el sistema existente de catalog.zip, catalog.version, UTC y SHA-256 del módulo service.cloud.masqelec/lib/core_catalog.py (rama 21, inspección de constantes y comparación de versión). Separar las rutas, locks y estado de Gaming de multimedia. No importar xbmc en el daemon; extraer únicamente primitivas headless compartibles y preservar comportamiento multimedia. Inspeccionar el publicador actual antes de decidir cómo reutilizar su implementación.

EmuELEC es propietario del scraping, modelo de metadatos, fuentes ROM, gamelist y presentación. En MASTER mantiene catálogo y media local. Cloud detecta cambios locales, empaqueta, publica, descarga y valida. CLIENTES nunca scrapean la biblioteca CLOUD ni escanean OneDrive durante navegación. LOCAL y USB son independientes; conservar partidas, configuraciones, favoritos y datos personales fuera de paquetes compartidos.

Propuesta de detección: Ubuntu registra altas, modificaciones y bajas al administrar ROMs/BIOS/ports y proporciona un inventario incremental versionado; MASTER lo consume y realiza reconciliaciones remotas acotadas solo cuando se necesiten. No confiar en inotify FUSE para cambios externos ni convertir cada apertura de EmulationStation en un escaneo remoto. EmulationStation MASTER scrapea solo juegos nuevos o cambios relevantes. Cloud observa los cambios locales de metadatos, agrupando ráfagas; no publicar archivos a medio escribir. Coordinar señal de generación completada con EmuELEC. No exigir que Ubuntu esté encendido para publicar metadatos de un inventario ya confirmado.

## 4. Estructura lógica propuesta

OneDrive Gaming (solo contenido autorizado):

    roms/<system>/...
    bios/...
    ports/...
    ports_scripts/...

Repositorio masQelec/cloud.masqelec (rutas ilustrativas, pendientes de contrastar con el layout real):

    gaming/manifest.json
    gaming/catalogs/<system>/<system>_<UTC-date>_r<revision>.zip
    gaming/media/<content-id>...

`ports_scripts/` es independiente de `ports/`. Ambos se descargan y verifican antes del lanzamiento local. El consumidor acredita procedencia, compatibilidad, rutas y permisos de ejecución. Las partidas, estados guardados, configuración, favoritos y estadísticas permanecen localmente fuera de la caché y del árbol de catálogo. Un port que escriba durante la ejecución recibe un área persistente separada.

MASTER y CLIENTES mantienen localmente gamelist, catálogos y recursos gráficos. Los ZIP no contienen ROMs, BIOS ni ports. Las rutas de datos remotos son relativas al root Gaming, independientes de la cuenta OneDrive o el montaje concreto. El catálogo incluye identificadores estables, sistema, dependencias multidisco/BIOS/ports, tamaño, SHA-256 y referencias de media. No publicar URLs con tokens, credenciales, claves ni datos personales.

Cada plataforma tiene revisión propia. El manifiesto global referencia una generación consistente, con paquete, revisión, tamaño y SHA-256 por plataforma. Fecha UTC informativa; no identificar cambios solo por fecha. Definir firma/autenticidad, compatibilidad de esquema y protección contra rollback no autorizado; clave de publicación exclusiva del MASTER, clave pública verificadora en CLIENTES. Un cambio de cuenta no debe perder favoritos/partidas. Formato de intercambio aún pendiente de acuerdo con EmuELEC.

Media: distribuir imágenes autorizadas mediante objetos por hash o paquetes acotados, sin incluirlas otra vez en cada ZIP de texto. No incluir vídeos de presentación en el almacenamiento compartido ni en los catálogos Gaming. Definir presupuesto y retención para los recursos gráficos estáticos. Respetar licencias de scraping y distribución. No hay publicación de media real autorizada por este documento.

## 5. Publicación MASTER transaccional en GitHub

1. MASTER consume inventario confirmado y actualiza metadatos de los juegos afectados en almacenamiento local.
2. Cloud detecta generación local completada y cambios por hash; prepara ZIP reproducibles y objetos media nuevos en staging; valida esquema, rutas, tamaños y referencias.
3. Publica en masQelec/cloud.masqelec exclusivamente los paquetes modificados y objetos nuevos, con autorización limitada a la publicación prevista. No distribuir credenciales de escritura a CLIENTES. No reutilizar a ciegas credenciales de actualización de producción; revisar el mecanismo existente.
4. Publica manifiesto firmado como último punto de commit, o publica todos los objetos y manifiesto en una única actualización atómica de Git si el mecanismo lo permite. Verificar disponibilidad e integridad antes de anunciar la generación; no asumir que CDN/raw se actualiza instantáneamente.
5. Conservar generación anterior válida y objetos todavía referenciados. Aplicar retención explícita y control de tamaño. No borrar entradas por una reconciliación fallida o un montaje vacío temporal.

Mantener cola persistente de publicación, confirmación de revisión, reintentos y backoff. Si GitHub o Internet no están disponibles, conservar generación anterior publicada y cambios locales pendientes. Evitar duplicar trabajadores o publicar paquetes idénticos. No requiere escritura OneDrive desde MASTER ni intermediación Ubuntu. No modificar rama/canal multimedia de producción durante desarrollo; preparar namespace y rama de laboratorio.

## 6. Sincronización local MASTER/CLIENTE y apertura de EmulationStation

CLIENTES consultan un único manifiesto pequeño en GitHub (ETag/validadores si fiables), comparan revisión/hash local y descargan solo ZIP de plataformas cambiadas y objetos media necesarios. No consultan OneDrive para sincronizar catálogos, imágenes o navegar. Usar staging, autenticidad, hashes, rutas seguras, límites de tamaño/espacio, entradas duplicadas, enlaces y schema; activar generación completa mediante puntero/rename local atómico. Conservar última generación válida offline y rollback. Altas/modificaciones/bajas afectan solo a datos administrados de CLOUD; LOCAL/USB y datos personales intactos.

EmulationStation al abrirse escanea ROMs locales y USB según su política y carga catálogos CLOUD locales, no enumera ni hace stat por juego sobre OneDrive. Si exige archivos existentes para mostrar juegos, coordinar un adaptador o descriptor local con el consumidor; no asumir que gamelist-only funciona. MASTER realiza reconciliación incremental del inventario remoto fuera de navegación normal, no un escaneo completo en cada apertura. Coordinar recarga tras sincronización sin reiniciar Kodi innecesariamente.

Planificación propuesta: manifiesto GitHub al arranque real, cada 30 minutos configurable, al recuperar conectividad si hay trabajo pendiente o por actualización manual. No repetir al reiniciar solo Kodi o abrir EmulationStation si el estado sigue vigente. Apertura y navegación usan datos locales inmediatamente. Diferir trabajos no esenciales durante gaming. Un worker, backoff y jitter para evitar ráfagas de clientes; ningún polling de OneDrive por juego.

## 7. Media y caché de ROMs

Texto: ZIP completos por sistema inicialmente. Imágenes, logos y capturas autorizadas: objetos por hash o paquetes iniciales acotados, sincronizados desde GitHub a local. Decisión del operador (2026-12-15): eliminar los vídeos de presentación de EmulationStation en el alcance de Cloud Gaming. No realizar scraping, empaquetado, publicación, sincronización, streaming por URL ni caché de vídeos; tampoco crear montajes o servicios específicos para ellos. Usar imágenes estáticas y metadatos locales. Coordinar con EmuELEC la desactivación de las previsualizaciones y los temas compatibles; conservar archivos personales existentes, sin borrarlos ni afectar la reproducción multimedia de Kodi, los juegos o sus cinemáticas. Navegación no debe depender de acceso remoto.

Cuando se selecciona un juego CLOUD, Cloud recibe la ruta relativa exacta y dependencias desde el catálogo local. Descargar solo archivos necesarios desde OneDrive mediante acceso lector autorizado, con caché local, staging, SHA-256, tamaño, espacio y activación atómica. No buscar recursivamente el juego, no validar por red toda la biblioteca. Las operaciones internas de rclone pueden implicar consultas de directorio o metadatos: medir solicitudes reales, no prometer una única llamada por archivo. Respetar límites, Retry-After, backoff y concurrencia acotada. No eludir restricciones del proveedor. Juego ya en caché verificada: sin nueva descarga cuando no cambió su versión. Proteger juego activo y dependencias, LRU y reserva de disco; preservar partidas, ROMs personales y USB. Evitar cachés duplicadas.

CLOUD_RESOURCE_UNVERIFIED permanece hasta que el verificador de recursos concretos esté acreditado; montaje disponible no basta para READY. Coordinar verificador y consumidor sin modificar unilateralmente gaming-v1.

## 8. Pruebas y aceptación

C07-A: inventario de dos y tres cuentas; Gaming opcional, offline y degradado; identidad duplicada; propiedad única y rollback; multimedia y cuatro binds preservados; compatibilidad v1 y clientes antiguos. Acreditar lectura y escritura únicamente desde Ubuntu con objeto sintético autorizado y lectura íntegra desde MASTER; comprobar que acceso lector no permite escritura. No exigir subida desde MASTER ni intentar superar rechazos de permisos. C07-A3 reportó PASS físico de Type=notify, FUSE lector y rollback; la subida rechazada no es requisito funcional del MASTER. Todavía pendientes escritura Ubuntu, lectura de objeto existente con SHA-256, renovación OAuth, custodia externa y activación permanente. Usar credenciales sintéticas en laboratorio.

C07-B: publicación MASTER-GitHub pendiente durante desconexión, reanudación idempotente y rechazo de inventario obsoleto; alta, modificación, baja y cambio de media de un juego; solo plataforma modificada; manifiesto sin cambios no descarga paquetes; publicación/descarga interrumpida; hash inválido, schema desconocido, ZIP inseguro, disco lleno, rollback y pérdida de red; última generación local utilizable; LOCAL/USB y datos personales preservados. Medir bytes, solicitudes, CPU/PSS/I/O y tiempos. Objetivo de navegación normal y sincronización de catálogos: cero accesos a OneDrive, acreditado con instrumentación del consumidor; no asumir que gamelist-only basta. No repetir scraping ni escaneos remotos en cada cliente. Acreditar que los catálogos y la sincronización excluyen vídeos de presentación y que su desactivación no provoca solicitudes remotas ni altera juegos o datos personales.

C07-C: descarga bajo demanda, integridad, reserva de disco, caché activa protegida, recuperación, fuente CLOUD no verificada bloqueada y recurso verificado admisible. Medir impacto de transferencias en NG/NE y separar resultados LAB de FÍSICO.

Usar archivos sintéticos o contenidos autorizados; no realizar carga masiva ni afectar el proveedor. Integrar en una ventana física acordada, con SHA de ambos proyectos y rollback. Reutilizar fixtures, pruebas y evidencias por commit; ejecutar solo nuevas y regresiones afectadas, salvo cambios transversales. No publicar releases o activar montajes reales sin autorización.

## 9. Traspaso y pendientes

Codex Cloud debe incorporar este documento a su rama local de C05-C/C07-A mediante importación documental dirigida; no reemplazar su WIP por la rama documental. Codex EmuELEC debe revisar la sección de catálogos y acordar schema, IDs, rutas y responsabilidades con Cloud antes de implementar el intercambio. Mantener un documento canónico de formato compartido; no crear especificaciones divergentes. STATUS_EMUELEC.md debe registrar SHA y estado real de implementación, fixtures, pruebas, bloqueos y próximo paso.

Pendientes: separación acreditada de permisos de lectura/escritura, configuración y acceso seguros, migración de propietarios, verificador CLOUD, formato definitivo de catálogos, integración del publicador MASTER-GitHub, acceso de publicación limitado, presupuesto de imágenes estáticas, implementación de publicación/consumo, piloto C03-R y validación física NG/NE. El incidente R12 no está atribuido a una tarea concreta; FUSE_CHILD_STILL_ACTIVE sigue siendo posible. No hay cambios funcionales en esta entrega documental.

## 10. C08 · Lectura parcial verificada

Base Cloud `425021cd8f5c0c2e2e3ddd270610684d6d30e276`, documentación
`73c52781312f1f1951a4a6368f209bc29a8f16c7`, consumidor
`7051dda96e3e0fe2d205efb9f68aa9f9eef277c8` y productor actualizado
`8e2aba2dc8d3083e80d9ec13be1eda3350df8526`.

- Ubuntu es el único escritor de OneDrive. La biblioteca permanece
  descomprimida, con rutas canónicas y revisiones inmutables. MASTER y
  CLIENTES usan perfiles crypt lectores independientes. La raíz Gaming
  se configura localmente y la prueba OAuth verifica ACL por separado.
  [Piloto lector](GAMING_READER_PREFLIGHT.md#c07-a9--piloto-nativo-de-rclone-desde-ubuntu).
- Cloud administra su montaje Gaming y su caché dispersa VFS de solo
  lectura. EmuELEC administra la caché técnica, la preparación local y
  las partidas permanentes. Código, scripts ejecutables y runtimes se
  verifican y ejecutan desde almacenamiento nativo. Cloud sincroniza
  catálogos firmados e imágenes estáticas de GitHub, sin vídeos de
  presentación. Navegación, LOCAL y USB funcionan sin OneDrive.
- `gaming-range/1` es un candidato local separado de `gaming-v1`. El
  catálogo v2 puede declarar estrategia por recurso y, para `REMOTE_READ`,
  SHA-256 por bloques de tamaño fijo. Se comprueba cada bloque completo
  antes de liberar bytes. El SHA-256 total y la correspondencia remota
  se acreditan antes de firmar. El consumidor fija arranque, sesión y
  generación. Se abren y mantienen los recursos autorizados hasta
  acreditar la salida. Los perfiles incapaces de consumir rangos
  verificados requieren una selección explícita de
  `FULL_LOCAL_FALLBACK`. El fallo remoto nunca selecciona esa opción.
- El prototipo abre clausuras compuestas únicamente por recursos
  verificables por bloques. CUE/GDI, M3U y sus dependencias conservan
  rutas relativas, nombres, orden y deduplicación del contrato v2. La
  proyección para núcleos que abren archivos por ruta y las clausuras
  mixtas (por ejemplo BIOS técnica más datos remotos) quedan pendientes.
  `CLOUD_RESOURCE_UNVERIFIED` sigue vigente para el objetivo C08.
- El dueño único C05-B
  (`c16d5767b613dba5d86b67ace17692c9e7d9b47f`) admite la selección en
  NORMAL antes de drenar. Su adaptador de laboratorio conserva lecturas
  de la sesión en DRAINING y GAMING sin consultar Kodi ni ejecutar la
  cola aplazable. Mantener el aislamiento C03-R
  (`d8f9273039597c76dc73160ca0a3f8724056dd71`), la admisión PVR y el
  retorno a Kodi. El prototipo es una llamada local del dueño existente,
  sin servicio, socket nuevo o activación al arranque. Para integrar
  lecturas largas se requiere un despacho acotado que preserve el reloj
  y la respuesta del daemon, Tvheadend, grabaciones y conectividad.
- El tamaño máximo VFS es un objetivo de limpieza. Los ficheros abiertos
  pueden excederlo. Comprobar espacio disponible antes de admitir y antes
  de leer, limitar lecturas e imponer concurrencia y presupuesto de
  arranque en el destino. Evitar cualquier limpieza externa del VFS.
  Ante una caída, seguir navegando sobre el catálogo local y servir
  bloques disponibles. Una lectura fría puede fallar. La recuperación
  debe volver a verificar los bloques bajo la generación fijada. En
  laboratorio la reapertura recuperó el acceso sin remontar. El
  descriptor anterior también respondió en la ejecución registrada,
  pero devolvió EIO en una repetición de desarrollo.
- Las copias NG y NE archivadas tienen `full` y límite de lectura por
  tramo. NG v1.52.2 carece de lectura anticipada configurable, que NE
  v1.61.1 sí ofrece. Ambas carecen de reserva mínima VFS. Se preparó
  v1.76.1 ARMv7 para NG y AArch64 para NE como candidatos independientes
  de multimedia. QEMU user verificó versión y opciones. La medición
  FUSE obtuvo bloques verificados sobre crypt y HTTP local en Ubuntu.
  El tráfico real, arranque sin red, caída durante una partida y
  consumo sostenido de recursos en NG/NE requieren pruebas objetivo.
  [rclone mount](https://rclone.org/commands/rclone_mount/) ·
  [Binarios oficiales](https://rclone.org/downloads/).

Criterios del siguiente ensayo NG/NE: hardware y versiones exactas,
catálogo local desde arranque sin Internet, recuperación sin reiniciar
Kodi o multimedia, lecturas frías y calientes contadas por separado,
integridad por bloque tras un corte, presupuesto de disco y recursos
bajo carga PVR, cambios CUE/M3U y cierre con SRAM íntegra. Acreditar por
separado EmulationStation, Mali/EGL/GLES, mandos, audio y rendimiento.
GDI en dispositivo espera un Flycast compatible.
[Inventario y pruebas de publicación](GAMING_CACHE_AND_INVENTORY.md#c08--publicación-por-correspondencia-verificable) ·
[Traspaso Ports](GAMING_PORTS_HANDOFF.md#c08--entrega-r00-g1-y-piloto-2048) ·
[Catálogo firmado](catalog-v2-draft/README.md).

## 11. C08-D/E/F · Bytes consumidos por el núcleo

El PCSX acreditado requiere rutas y el binario NG/NE pasa por stdio
para medios. La opción de compilación `USE_LIBRETRO_VFS` está disponible
en fuentes, pero este ensayo conserva el core acreditado. Rutas inmutables,
FUSE lector y un SHA-256 cotejado por fuera son condiciones insuficientes
para autenticar los bytes entregados por una lectura posterior.
[ABI de contenido Libretro](https://docs.libretro.com/development/cores/developing-cores/).

Se justifica una vista POSIX FUSE por sesión para consumidores que abren
rutas. Es pequeña y efímera. Solo publica la clausura autenticada.
Carece de archivos técnicos y de caché propia. `direct_io` evita que la
caché de páginas de la proyección sirva bytes sin pasar otra vez por el
verificador. Usa los descriptores del montaje rclone ya existente.
Cada lectura devuelve solo el bloque comprobado de la generación
fijada. M3U se deriva localmente de los discos firmados. CUE/GDI validan
los bytes y los destinos exactos antes de montar. Cualquier apertura
exterior, escritura o ejecución queda fuera de esta vista de solo
lectura y `noexec`. La prueba POSIX acreditó tanto sustitución del
nombre conservando el inode fijado como modificación sobre el mismo
inode con rechazo antes de devolver bytes.

El adaptador del propietario C05-B autoriza cada petición. Un trabajador
acotado realiza la lectura con la identidad fijada. El dueño comprueba
de nuevo la sesión antes de contestar. Se admiten lecturas en DRAINING y
GAMING. La prueba ejecuta la llamada del consumidor y el montaje en el
proceso de laboratorio propietario. La conexión con el bucle y la
recuperación del daemon del dispositivo, el supervisor de grupos de
procesos y la ventana real de Tvheadend requieren validación objetivo.

El núcleo puede completar su prueba de cambio de disco aun recibiendo
EIO. La proyección invalida la ejecución ante el primer fallo de
integridad o de lectura. El supervisor detiene el proceso y desmonta la
vista antes de liberar. El laboratorio conserva una copia local separada
de la SRAM para el ensayo fallido y relanza desde el save confirmado.
En destino, el perfil de sesión debe recuperar el save previo y ascender
las escrituras nuevas solo tras una salida confirmada de toda la sesión.
Sin esta garantía se usa exclusivamente el fallback local autorizado
o se bloquea con `CLOUD_RESOURCE_UNVERIFIED`.

El laboratorio reutilizó RetroArch y PCSX NG/NE sobre QEMU user. Probó
EXE PS-X pequeño, CUE/BIN remoto, cambio M3U, CHD sintético, pérdida de
conectividad durante el cambio y relanzamiento. El transporte fue HTTP
loopback con crypt. Los perfiles Gaming quedan separados de multimedia.
El candidato usa 32 KiB de buffer, 32 KiB de lectura anticipada, tramos
rclone de 64 KiB, verificación de 64 KiB en el fixture y un trabajador.
Las cifras no certifican el presupuesto de KodiELEC. El próximo perfil
solo se compara si la línea base física muestra latencia, memoria o
throttling limitantes. GDI/Flycast queda pendiente en el consumidor.
[Piloto físico coordinado](GAMING_MASTER_PREFLIGHT.md#c08-f--ventana-reversible-ng).

## 12. C08-G/H/I · Perfiles VFS y sesiones

La biblioteca Gaming permanece descomprimida. Ubuntu conserva la
escritura. MASTER y CLIENTES leen mediante perfiles Gaming aislados
de sus montajes multimedia. GitHub distribuye metadatos, catálogos
firmados, referencias de versiones, gamelists e imágenes estáticas.
Cloud mantiene disponibilidad, OAuth y rangos verificados. EmuELEC
administra frontend, caché técnica, mandos, audio, saves y retorno a
Kodi. El productor mantiene código, runtimes, variantes y licencias.
El fallback de materialización completa sigue requiriendo decisión
explícita. [Vinculación de manifiestos](GAMING_PORTS_HANDOFF.md#c08-g--aceptación-de-r00-g2-y-chocolate-doom).

El timedemo `demo1` en Chocolate Doom 3.1.1 completó 2.664 tics,
2.556 lecturas lógicas y 332 desplazamientos hacia atrás. La fase
sin instrumentación pesada del productor costó 0,273 s. La línea
local comparable con la traza Cloud costó 1,344 s. Las medidas
de arranque y tiempo total no son FPS de una partida real.

| Perfil | Configuración buffer / tramo / límite / anticipación | Frío / caliente a 60 ms | HTTP frío / caliente | Caché física fría |
| --- | --- | --- | --- | --- |
| A `off` | 1 MiB / 256 KiB / 1 MiB / 0 | 44,80 / 44,03 s | 632 / 625 | 0 |
| B `full` | 1 MiB / 256 KiB / 1 MiB / 256 KiB | 5,78 / 1,46 s | 121 / 2 | 17.526.784 B |
| C `full` | 2 MiB / 1 MiB / 4 MiB / 1 MiB | 3,99 / 1,35 s | 53 / 0 | 21.827.584 B |
| D `full` | 2 MiB / 2 MiB / 8 MiB / 4 MiB | 4,04 / 1,41 s | 45 / 0 | 24.973.312 B |

La criba usa FUSE rclone sin página del kernel y HTTP loopback con
crypt. Cada timedemo se ejecuta en un proceso nuevo. `minimal` y
`writes` no aportan caché dispersa para este patrón exclusivamente
lector. No se repitieron. Streams paralelos quedan a cero. La
comparación con y sin página del kernel se hizo solo con C. El
montaje experimental se reinició de forma controlada sin limpiar
su caché. El relanzamiento tras remontar volvió a generar tráfico.
No se promete persistencia caliente entre montajes.
[rclone mount y modos VFS](https://rclone.org/commands/rclone_mount/).

C es el candidato general provisional para contrastar en equipo. Con
proyección verificada a 60 ms completó en 8,41 s en frío y 6,56 s
en caliente. El segundo lanzamiento mantuvo cero peticiones al origen.
Una repetición con el último marcador de inicialización `ST_Init`
registró 6,88 s en frío y 5,65 s en caliente hasta ese marcador.
Los percentiles p50/p95/p99 de lectura fría fueron 1,49/3,20/6,79 ms
en la serie principal. El rclone del fixture alcanzó
102.088 KiB RSS y 102.080 KiB PSS. Los picos muestreados de PSS del
dueño con proyección y del motor fueron 32.579 y 20.461 KiB,
respectivamente. Corresponden a procesos y momentos distintos.
El coste observado en caliente frente a FUSE directo fue de 5,19 s,
incluida la proyección y la autenticación por bloques. C y D se
contrastaron verificados a 20 y 120 ms. D reduce peticiones y tiempo
frío a 120 ms, a costa de más tráfico, disco y memoria en la
medición. Conservar D como comparador en WAN. Mantener el perfil
PCSX ya acreditado hasta medir ese patrón en hardware. No extender
la elección Doom a CHD, ISO, PSP, Dreamcast ni SMG.

La vista de sesión no tiene disco propio. Para C, el WAD conservó
28.787.748 B aparentes con 23.805.952 B físicos tras la ejecución
verificada. Hubo 41 peticiones en frío, 34 respuestas 206 y 7
operaciones de metadatos. Los bytes servidos por el origen fueron
50.575.228, con peticiones solapadas y lectura anticipada. Las
peticiones del origen no representan aciertos ni fallos exactos de
bloque. La vista usa un trabajador acotado y conserva sus archivos
abiertos. Limitar sesiones concurrentes, comprobar espacio antes
de leer y medir peak RSS/PSS con frontend y servicios activos.
El tamaño máximo VFS es un objetivo de limpieza con archivos
abiertos. La reserva de 64 MiB y el máximo de 96 MiB son parámetros
del fixture, con presupuesto de destino pendiente.

En el corte del origen local, la apertura fría falló y recuperó en
el mismo montaje. La cabecera recuperó en el mismo descriptor.
El directorio y un lump frío necesitaron reabrir, con la cabecera
caliente disponible durante el corte. Un corte en la partida
instrumentada paró el consumidor y liberó la vista. El siguiente
intento recibió EIO en el rclone todavía abierto. Un reinicio
del rclone experimental dedicado con su caché intacta permitió
completar el demo. La política en destino debe esperar el cierre de
los procesos y recursos y acreditar el estado del montaje. Mantener
el controlador v1 y recuperar exclusivamente el lector Gaming.
La salida guarda fuera de la vista. Las pruebas de SRAM y saves
anteriores se reutilizan.

C05-B admite la selección en NORMAL y conserva lecturas de una
sesión fijada durante DRAINING y GAMING. Mantener las rutas de
trabajo C03-R/C05-B y el montaje Gaming vivos con Kodi detenido.
Posponer STRM, escaneos, firmware, addons, limpieza pesada y
sincronización no urgente. Preservar Tvheadend, grabaciones, SSH,
ZeroTier, BlueZ, conectividad y multimedia. El enlace al bucle real
del daemon y su presupuesto conjunto se validarán en la ventana
compartida. El laboratorio no acredita tráfico, latencia ni
throttling de OneDrive. Los contadores RC no se usaron como métricas
HTTP de proveedor. [RC de rclone](https://rclone.org/rc/).

## 13. C09 · Tráfico, verificación y recuperación

Base `87a4ae356452f64882c6d6c14000f8e90fcf92d6`, documentación
`8d53b82bc832f55b7bd8332fb6324e9f45cacfe6`. La traza C08 del
timedemo a 60 ms contenía 50.575.228 bytes de respuesta HTTP 206
y solo 26.483.268 bytes distintos de ciphertext. El solapamiento
de 24.091.960 bytes se calcula uniendo los rangos servidos, no
comparando el archivo disperso con el tráfico HTTP. Los tramos
crecientes y la anticipación en C coinciden con relecturas tras
saltos. La traza del motor registró dos aperturas y 3.160
`read` de la vista, 2.729 de 4 KiB. No se asignó por separado
una cantidad a cada apertura. El WAD cifrado ocupa 28.794.820 B
frente a 28.787.748 B de WAD, una diferencia de 7.072 B por
objeto. Los rangos repetidos dominan sobre esa diferencia.

| Variante verificada a 60 ms | Frío / caliente | HTTP frío / caliente | Tráfico frío | VFS física |
| --- | --- | --- | --- | --- |
| C de C08 | 8,409 / 6,559 s | 41 / 0 | 50.575.228 B | 23.805.952 B |
| C09-256, fuente directa | 12,427 / 7,287 s | 132 / 0 | 27.942.996 B | 16.240.640 B |
| C09-512, fuente directa | 11,281 / 6,710 s | 66 / 0 | 31.089.620 B | 16.240.640 B |
| C09-512, páginas del kernel en la fuente y pruebas reutilizadas | 6,678 / 2,373 s | 54 / 0 | 24.927.732 B | 16.863.232 B |

Las variantes 256 y 512 usan buffer 256 KiB y anticipación VFS cero.
La primera fija tramos de 256 KiB. La segunda comienza en 512 KiB
y limita el crecimiento a 1 MiB. Son múltiplos de los bloques de
verificación de 256 KiB. La variante final conserva C09-512, deja
la caché del kernel habilitada solo en el montaje fuente
rclone y mantiene `direct_io` en la proyección. Usa
`--vfs-handle-caching 0s` y cero streams paralelos. La variante
final reduce aproximadamente un 51 % el tráfico frío y aumenta
las peticiones de 41 a 54, con 47 GET 206. C es el control y
D sigue reservado a la comparación de alta latencia. La matriz
mide combinaciones dirigidas y no estima el efecto aislado de
cada opción. [Opciones VFS de rclone](https://rclone.org/commands/rclone_mount/).

La proyección sigue autenticando el bloque completo leído en cada
petición. `preadv` llena memoria de la petición y reduce copias
intermedias. Se conserva un máximo de 1 MiB de pruebas inmutables
por sesión. Solo se usan para recursos mayores que ese presupuesto.
Se puede omitir SHA-256 cuando el bloque **recién leído** coincide
byte por byte con una copia que ya pasó el hash firmado. Si un
byte difiere, la lectura falla antes de entregar contenido, incluso
cuando el cambio está fuera de los bytes pedidos dentro del bloque.
La prueba no se conserva entre sesiones. Inode, tamaño y mtime
no autorizan datos. La caché del kernel en la fuente puede servir
una copia anterior firmada, por lo que versiones inmutables
siguen siendo condición de publicación. Cualquier bloque que
llega a la proyección pasa por la autenticación.

En caliente, los 3.182 bloques verificados implicaron releer
833.949.840 B. Los SHA-256 bajaron de 3.182 a 310 y las otras
2.872 comprobaciones compararon el bloque completo. CPU de hash:
1,98 → 0,17 s. Espera acumulada de las lecturas: 1,54 → 0,10 s.
CPU del proceso dueño: 3,56 → 1,25 s. Ambas mediciones conservan
la traza del motor para comparación. La diferencia entre los
0,273 s locales del productor y los 1,344 s de la traza Cloud
incluye instrumentación y condiciones de ejecución. No se midió
una cuenta independiente de cambios de contexto. El sobrecoste
caliente frente a FUSE directo C08, 1,374 s, bajó de 5,186 a
0,999 s en esta comparación local. PSS frío muestreado:
101.956 KiB de rclone, 32.636 KiB del dueño con proyección y
20.573 KiB de Doom. La caché de página requiere medir memoria
disponible en equipo aunque no aparezca íntegra en PSS.

rclone 1.76.1 retiene los descargadores hasta 5 s tras cerrar el
último descriptor con la configuración que usó C08. Tras los
503, sus descargadores habían agotado el umbral interno y
conservaban el último error. Reabrir de inmediato podía
recuperar ese mismo estado. El ensayo dirigido con retención
0 s hizo fallar la lectura, canceló Doom, desmontó la
proyección y liberó la sesión. Al recuperar HTTP, el
relanzamiento completó 2.664 tics con el mismo PID de rclone.
Esto apunta al descargador reutilizado, con la proyección
cerrada y la caché de disco conservada. La prueba no acredita
que todos los EIO tengan la misma causa. [Cierre de objetos VFS](https://github.com/rclone/rclone/blob/v1.76.1/vfs/vfscache/item.go) ·
[Umbral de errores y descargadores](https://github.com/rclone/rclone/blob/v1.76.1/vfs/vfscache/downloaders/downloaders.go).

Tras un fallo, cerrar la admisión de esa sesión, reaprovechar
el guardado válido y comprobar salida real, desmontaje de la
vista, cierre de descriptores y liberación de la sesión. Solo
entonces, con conectividad restaurada, abrir un rango autorizado
y comprobar su SHA-256 de bloque. Si falla con el mismo estado
interno, usar el procedimiento reversible del supervisor para
reiniciar únicamente el lector Gaming inactivo, conservando
su caché. El montaje administrativo Ubuntu queda fuera de
este procedimiento. [Piloto y presupuesto](GAMING_MASTER_PREFLIGHT.md#c09--presupuesto-conjunto-y-prueba-real).

## 14. Raíz común emulators y coordinación del catálogo (2026-12-16)

Decisión del operador: la interfaz definitiva de EmuELEC ofrece USB y
GamingCloud, independientes y simultáneos. LOCAL queda como compatibilidad
interna del contrato v1, no como fuente ordinaria de ROMs. El usuario abre
EmulationStation una vez, y el catálogo combinado y el dispatcher resuelven
la procedencia de cada juego. No se cambia v1 unilateralmente; CLOUD sigue
bloqueado con `CLOUD_RESOURCE_UNVERIFIED`. Un catálogo disponible no
autoriza acceso al juego ni admisión remota.

| Fuente | Raíz | Propietario del montaje |
|---|---|---|
| GamingCloud | `/storage/emulators` | Cloud |
| FUSE nativo Gaming | `/storage/.mnt/cloud/3` (`gaming_crypt:`, RO) | Cloud |
| USB | `<montaje USB observado>/emulators` | KodiELEC; EmuELEC selecciona por UUID |
| Datos personales | userdata de `script.emuelec.masqelec` (ID acordado para consolidación, pendiente de verificar migración) | EmuELEC |

Ambas fuentes tienen `roms/<sistema>/`, `bios/`, `ports/` y
`ports_scripts/` bajo su raíz. GamingCloud expone un único bind desde el
FUSE existente, no cuatro nuevos procesos rclone. USB no se monta sobre
`/storage/emulators`; sus dispositivos conservan raíces independientes.
El slot 3, los dos FUSE multimedia y sus cuatro binds no cambian.
Los archivos y directorios preexistentes en el destino se conservan:
si no es un directorio vacío, seguro y sin montajes, la activación se
bloquea en vez de ocultar, mover o borrar datos.

El catálogo firmado, su inventario y los objetos verificados permanecen
bajo propiedad de Cloud (contrato C12/C13); la representación de
EmulationStation, imágenes, configuración, saves, favoritos y estadísticas
son locales en userdata del addon EmuELEC, con los permisos y estado
persistente válidos del supervisor. Metadatos USB asociados a identidad
de dispositivo y juego, nunca publicados por el MASTER. No duplicar
cachés, escanear OneDrive para navegar ni distribuir vídeos de presentación.
PortMaster únicamente en Ubuntu; carga manual de ports preparados.

### Candidato de mantenimiento Cloud (opt-in)

`lib/gaming_mount_view.py` implementa la vista fija, sin iniciar ni parar
rclone. Su observación usa exclusivamente mountinfo: un solo FUSE
`gaming_crypt:`, raíz / y RO; una sola vista con el mismo dispositivo,
tipo, origen y fsroot, RO; se rechazan apilados, submontajes y vistas ajenas.
`storage_observation.read()` expone el campo **interno** `gaming_view`
junto a la observación existente de slot 3. Gaming v1 conserva exactamente
el esquema anterior; `VIEW_PRESENT_RO_UNVERIFIED` no acredita OAuth,
acceso, salud efectiva, recurso ni lanzamiento. No amplía permisos FUSE
ni los de DynamicUser: la exposición de una ruta no habilita a un proceso
sin permiso. La entrega de bytes y las verificaciones deben seguir el
mecanismo Cloud autorizado y acreditado con EmuELEC.

El candidato ofrece status/attach/detach/reconcile para el coordinador de
mantenimiento. Las mutaciones requieren autorización explícita, UID 0,
admisión NORMAL y lease crítico de quiesce con lock dedicado a la vista.
El destino existente se verifica como directorio vacío propiedad de root sin
enlaces ni permisos de escritura inseguros en sus padres. No se crea
ningún directorio automáticamente. El registro privado de intención y
recibo bajo /run identifica boot, namespace, dispositivo y mount IDs;
las operaciones son idempotentes bajo identidad demostrada. Un fallo sin
mutación permite repetir, y una mutación incierta se conserva pendiente.
Reconcile solo cierra una intención si no queda vista o recupera un recibo
de detach comprobado; no adopta montajes ajenos ni una vista aparecida
durante attach interrumpido. Nunca fuerza ni hace lazy umount, ni toca
montajes multimedia, tokens, configuración o journals ajenos.

Puerta previa para activar: lector C autorizado, unidad nativa ya activa,
slot 3 RO verificado, destino vacío y confiable, sesión NORMAL, ningún
consumidor en uso, preflight y ventana física autorizada. El coordinador
de Cloud debe retirar la vista propia antes de detener o recuperar el
slot 3; no detener el FUSE si la retirada falla. Ante una caída inesperada
del nativo, no desmontar una vista incierta automáticamente y no admitir
CLOUD. Resolver pendientes por identidad con ventana autorizada antes
de reintentar. No se habilita unidad, timer, inicio automático ni ninguna
llamada desde el addon periódicamente en esta revisión: la activación
operativa C y el acoplamiento al ciclo nativo siguen pendientes, no se
adelantan al lector ni al verificador de recursos.

### Traspaso para EmuELEC

- Consumir la raíz lógica `/storage/emulators` mediante el mecanismo
  autorizado de recurso Cloud; no ejecutar mount/umount ni importar
  módulos internos Cloud. USB por UUID en su raíz `emulators` separada.
- Recuperar `combine()` R14 y los gates/dispatcher existentes. Una entrada
  «Iniciar EmuELEC», configuración USB/GamingCloud independiente.
  Conservar catálogo offline, datos personales y juegos USB sin OneDrive.
- Para USB-only, reutilizar la admisión USB ya acreditada. Para la
  coexistencia de navegación, conservar IDs por origen y no solicitar
  bytes remotos por juego durante el listado. La ejecución Cloud o una
  sesión combinada con acceso remoto requieren propuesta coordinada de
  admisión/recurso/recuperación y fixtures antes de activar; no declarar
  nueva fuente ni cambiar los esquemas unilateralmente.
- Solicitar ACK sobre la raíz, userdata, layout USB y estrategia de
  catálogo/admisión. El cambio de identidad del addon y su migración le
  corresponden a EmuELEC, sin alterar Cloud R18.

Validación LAB (Python 3.12.16, copia de archivos Git del HEAD de partida
`667d55897a78c5a3188f44b3b17c8bd7843f7a6a`): 12 pruebas nuevas de
topología, autorización, estado, idempotencia, reconciliación y
preservación multimedia; 6 regresiones de observación y 3 de Gaming v1
(esquema cerrado con campo interno adicional, CLOUD bloqueado y
LOCAL/USB conservados). 21/21 PASS con fixtures y comandos simulados;
sin FUSE ni montaje real, sin despliegue. NG/NE, compatibilidad del
binario mount/umount y namespace efectivo, acceso real del consumidor,
permiso OAuth lector y recuperación de caída nativa: NOT TESTED.
