# Cloud Gaming — arquitectura de almacenamiento y catálogos C07

Fecha: 2026-12-14. Estado: DISEÑO ACORDADO / implementación y validación física pendientes.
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

Decisión del operador: OneDrive Personal gratuito de 5 GiB para desarrollo, cuenta de 5 TB cuando el proyecto esté consolidado. La cuenta de laboratorio fue autenticada en Ubuntu y rclone about informó 5 GiB totales, 0 B usados y 5 GiB libres. Identidad distinta de las cuentas multimedia aún por verificar localmente. No repetir autenticación sin necesidad. El archivo OAuth se conserva fuera de Git en el entorno privado del operador; su ruta local concreta no pertenece a esta documentación pública.

Tercer montaje opcional e independiente. Nomenclatura propuesta: remote lógico gaming, account3.conf en el directorio de configuraciones aisladas y /storage/.mnt/cloud/3. Confirmar nombres, wrapper y unidad systemd al inspeccionar convenciones reales. Los dos montajes multimedia actuales y sus cuatro binds no se modifican. La ausencia de Gaming no bloquea multimedia ni juegos LOCAL/USB.

En la base 21, validate_master_layout exige dos OneDrive y dos Google Drive; general_only rechaza OneDrive no reconocido; el plan y el runtime MASTER enumeran dos configuraciones aisladas. Adaptar de forma explícita y compatible, no quitar las validaciones estructurales. Mantener el formato multimedia existente y separar la compatibilidad/capacidades Gaming. Rechazar identidad de unidad duplicada, configuración incompleta o propietario no autorizado. No añadir una sección nueva al archivo general sin adaptar y verificar el inventario.

Cifrado: para contenidos autorizados, mantener la política de privacidad del operador de cifrado de contenido con nombres visibles, claves Gaming independientes y separación respecto a OAuth. Revisar la compatibilidad con los mecanismos existentes sin copiar claves. No utilizar cifrado para eludir controles de derechos de autor o condiciones del proveedor. No publicar secretos, configuraciones reales, tokens renovables ni claves en Git; evitar entregar credenciales del MASTER a CLIENTES. MASTER es autoridad de gestión; diseñar acceso mínimo, de solo lectura para clientes cuando sea posible, y autenticación/rotación/revocación antes de cualquier distribución. Revisar MQC2 y su modelo de seguridad, sin asumir que una envoltura cifrada convierte un secreto compartido en acceso restringido.

Cloud será propietario de los montajes, recuperación, credenciales y transferencias. Usar propietario único por cuenta y los fences/leases existentes; migrar progresivamente a daemon, nunca duplicar escritores entre daemon y Kodi. Distinguir enlace, ruta, DNS, HTTPS, OAuth, cuota, topología y salud. Backoff, jitter y Retry-After; no desmontar un montaje vivo por fallo temporal. Preservar datos y operaciones críticas, y diferir trabajo no imprescindible en GAMING. No hardcodear cuota, rutas remotas de identidad de juegos ni IDs de cuenta. Cambio de cuenta futuro mediante configuración, reconciliación y verificación de contenidos, con rollback.

## 3. Propiedad de los catálogos

MASTER es autoridad editorial de la biblioteca CLOUD. EmuELEC es propietario del scraping, modelo de metadatos, fuentes ROM, gamelist y presentación; en MASTER mantiene el catálogo remoto y la carpeta de metadatos/media. Cloud proporciona publicación, transferencia, validación, planificación, estado y almacenamiento; no debe reimplementar un scraper ni importar módulos privados de EmuELEC. CLIENTES consumen catálogos publicados, nunca ejecutan scraping de la colección CLOUD ni escanean OneDrive durante navegación.

Los catálogos LOCAL y USB son independientes; el consumidor puede combinarlos con CLOUD manteniendo identidad de fuente. Las partidas, configuraciones, favoritos, estadísticas y otros datos personales permanecen fuera de los paquetes administrados por MASTER.

Detección MASTER: cambios de biblioteca mediante eventos del gestor/importador y reconciliación incremental periódica para cambios externos; no confiar en inotify de FUSE para cambios efectuados directamente en OneDrive. Mantener inventario local, huellas y trabajos pendientes. Scrapear nuevos juegos o entradas con cambios relevantes, no toda la biblioteca. Agrupar ráfagas de modificaciones; las reconciliaciones completas son excepcionales y acotadas. Permitir actualización manual.

## 4. Estructura lógica remota propuesta

Rutas relativas al root Gaming, no son aún un contrato cerrado:

    roms/<system>/...
    bios/...
    ports/...
    catalogs/manifest.json
    catalogs/<system>/<system>_<UTC-date>_r<revision>.zip
    media/<content-id>...

Los ZIP no contienen ROMs. Cada plataforma tiene revisión propia. El manifiesto global referencia una generación consistente y cada plataforma tiene paquete, revisión, tamaño y SHA-256. Fecha UTC es informativa; no usarla sola para identificar novedades. Los identificadores de juego y recurso no dependen de la cuenta OneDrive, ruta de montaje o nombre local. Un cambio de cuenta no debe perder favoritos/partidas.

Ejemplo ilustrativo de manifiesto (wire format PENDIENTE de acuerdo, no API v1 existente):

    {"schema":1,"revision":18,"updated_at":"2026-12-14T22:30:00Z",
     "systems":{"nes":{"revision":1,"package":"nes/nes_20261214_r001.zip"},
                "psx":{"revision":8,"package":"psx/psx_20261214_r008.zip"}}}

La especificación final incluirá identificador de biblioteca, tamaños y SHA-256 de paquetes y objetos, versión compatible y semántica de eliminación. Distinguir autenticidad del manifiesto e integridad por hash: definir firma o autenticación verificable antes de producción. Mantener protección contra rollback no autorizado; un rollback deliberado debe identificarse como tal.

ZIP por plataforma: gamelist.xml o formato acordado, IDs estables, rutas relativas y referencias a recursos, tamaños/hashes de ROMs y demás componentes necesarios, metadatos, géneros, fechas, colecciones editoriales y versión de esquema. Representar multidisco/BIOS/ports con dependencias explícitas. No distribuir contenidos o metadatos sin autorización/licencia aplicable.

## 5. Publicación MASTER transaccional

1. Detectar cambios respecto al inventario confirmado y actualizar metadatos afectados.
2. Generar paquete reproducible y validar esquema, inventario, rutas, tamaños y hashes.
3. Publicar los nuevos objetos gráficos y ZIP inmutables de las plataformas modificadas; verificar su disponibilidad e integridad.
4. Publicar el manifiesto central en último lugar como punto de commit; usar el mecanismo de reemplazo/validación soportado por el proveedor, sin asumir rename atómico de FUSE remoto.
5. Conservar generación anterior válida y referencias aún utilizadas. No eliminar objetos hasta política de retención/rollback y reconciliación segura.

Una subida interrumpida no invalida el manifiesto anterior. Un fallo temporal de red o montaje no equivale a catálogo vacío ni autoriza retirar juegos. Solo cambios editoriales explícitos o una reconciliación completa acreditada generan bajas. Publicador único y revisión monotónica; no superponer dos generaciones. Evitar escanear y subir nuevamente archivos sin cambios.

## 6. Sincronización CLIENTE

Consultar únicamente manifest.json en el flujo normal de sincronización, con validadores HTTP/ETag si están disponibles y son fiables; no listar recursivamente el remoto. Comparar revisiones y hashes. Descargar solo ZIP de plataformas cambiadas y objetos gráficos ausentes/nuevos. Eliminar entradas CLOUD retiradas al activar la generación completa; no borrar datos personales ni archivos LOCAL/USB. La caché remota tiene su propia política.

Descargar a staging local, comprobar autenticidad/integridad, rutas relativas seguras, límites de tamaño y espacio, entradas duplicadas, enlaces, referencias y schema; rechazar archivos ZIP malformados y extracciones fuera del staging. Activar por puntero/rename local atómico solo después de validar la generación; conservar última versión válida. Si una descarga falla, no mezclar generaciones inconsistentes; continuar usando el catálogo anterior offline. Definir coordinación de recarga con EmuELEC sin reiniciar Kodi innecesariamente.

Planificación propuesta: consultar manifiesto en arranque real, cada 30 minutos configurable, al recuperar conectividad si hay trabajo pendiente o por actualización manual; no repetir al reiniciar solo Kodi o abrir EmuELEC. Apertura y navegación consumen caché local inmediatamente. Diferir sincronización no esencial durante gaming. Reutilizar C04/C05, un worker de sincronización y backoff; no polling por juego ni tormentas de transferencias.

## 7. Media y caché

Texto y metadatos: ZIP completos por sistema en la primera versión, sin parches binarios. Carátulas, capturas, logos y otros recursos: objetos identificados por hash y descarga incremental; opcionalmente paquetes iniciales para alta de cliente. Vídeos opcionales bajo demanda, no incluir toda la media en cada revisión de texto. Evitar recomprimir imágenes/vídeos si no aporta reducción significativa. Deduplicación segura y limpieza de objetos huérfanos solo después de confirmar referencias y retención.

ROMs y dependencias se descargan bajo demanda a caché local verificada (staging, hash, tamaño, espacio y activación atómica). No ejecutar descargas incompletas. Proteger juego activo y sus dependencias; LRU y reserva de disco para caché remota, sin eliminar partidas, ROMs personales o USB. Evitar duplicar cachés innecesariamente entre rclone y EmuELEC. La fuente CLOUD requiere verificador autorizado de los recursos concretos antes de READY; no basta con que el montaje exista. El detalle de esta verificación y su interacción con el consumidor se acuerda antes de habilitar CLOUD.

## 8. Pruebas y aceptación

C07-A: inventario de dos y tres cuentas; Gaming opcional, offline y degradado; identidad duplicada; propiedad única y rollback; multimedia y cuatro binds preservados; compatibilidad v1 y clientes antiguos. Usar credenciales sintéticas en laboratorio.

C07-B: alta, modificación, baja y cambio de media de un juego; solo plataforma modificada; manifiesto sin cambios no descarga paquetes; publicación/descarga interrumpida; hash inválido, schema desconocido, ZIP inseguro, disco lleno, rollback y pérdida de red; última generación local utilizable; LOCAL/USB y datos personales preservados. Medir bytes, solicitudes, CPU/PSS/I/O y tiempos. Objetivo de navegación normal: cero accesos a OneDrive, acreditado con instrumentación del consumidor; no asumir que gamelist-only basta. No repetir scraping ni escaneos remotos en cada cliente.

C07-C: descarga bajo demanda, integridad, reserva de disco, caché activa protegida, recuperación, fuente CLOUD no verificada bloqueada y recurso verificado admisible. Medir impacto de transferencias en NG/NE y separar resultados LAB de FÍSICO.

Usar archivos sintéticos o contenidos autorizados; no realizar carga masiva ni afectar el proveedor. Integrar en una ventana física acordada, con SHA de ambos proyectos y rollback. Reutilizar fixtures, pruebas y evidencias por commit; ejecutar solo nuevas y regresiones afectadas, salvo cambios transversales. No publicar releases o activar montajes reales sin autorización.

## 9. Traspaso y pendientes

Codex Cloud debe incorporar este documento a su rama local de C05-C/C07-A mediante importación documental dirigida; no reemplazar su WIP por la rama documental. Codex EmuELEC debe revisar la sección de catálogos y acordar schema, IDs, rutas y responsabilidades con Cloud antes de implementar el intercambio. Mantener un documento canónico de formato compartido; no crear especificaciones divergentes. STATUS_EMUELEC.md debe registrar SHA y estado real de implementación, fixtures, pruebas, bloqueos y próximo paso.

Pendientes: identidad de cuenta independiente, configuración y acceso seguros, migración de propietarios, verificador CLOUD, formato definitivo de catálogos, implementación de publicación/consumo, piloto C03-R y validación física NG/NE. El incidente R12 no está atribuido a una tarea concreta; FUSE_CHILD_STILL_ACTIVE sigue siendo posible. No hay cambios funcionales en esta entrega documental.
