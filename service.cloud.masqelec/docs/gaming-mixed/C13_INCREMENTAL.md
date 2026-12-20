# C13 incremental · contrapropuesta Cloud para EmuELEC 1.0.13

Estado: acuerdo bilateral [ACK EmuELEC](https://github.com/masQelec/service.cloud.masqelec/issues/8#issuecomment-7895363329). Lector, merge, ACK y consulta de rol implementados en desarrollo; pruebas conjuntas y despliegue pendientes.
Referencia del consumidor: [7eda7df8 / propuesta C13](https://github.com/masQelec/EmuELEC-Addon/blob/7eda7df8b2faecc29a05c48812a50b09528a3563/docs/C13_INCREMENTAL_PROPOSAL.md).
La capability está implementada en el candidato; no está instalada ni autoriza despliegue. Gaming v1 y USB permanecen intactos.

## Identidad y revisión

- `library`, `gc-<32 hex>` y `resource_revision` identifican la fila de trabajo. Cloud ya calcula la revisión como SHA-256 de la representación canónica de ruta, tamaño y mtime_ns. El consumidor recibe una cadena opaca de 64 hex minúsculas, no un hash de contenido ni una ruta. No la calcula.
- Es obligatoria para una fila elegible C13 v2. El inventario MASTER actual con versions la emite; las vistas antiguas pueden omitirla. No inventar revisiones ni programar scraping de esas filas: esperar inventario actualizado.
- `inventory_generation`: SHA-256 de la vista pública observada. Cloud cruza cada gc-id/revisión con el inventario actual autenticado; una generación anterior no invalida automáticamente filas que siguen coincidiendo. La generación de origen debe ser reconocida como una vista previamente verificada; si no está disponible, pedir reexportación contra la vista actual sin volver a consultar el proveedor si coincide la revisión. Identidad retirada o revisión diferente: STALE, sin modificaciones.
- Para búsquedas se usa inicialmente el título público y plataforma/formato; nunca rutas privadas. El nombre inicial derivado del archivo es un título descriptivo, no una prueba de contenido. Si no basta, selección manual MASTER. No incorporar un segundo campo de búsqueda sin necesidad demostrada.

## Transporte y esquema propuestos

Reutilizar el perfil existente de Cloud `/storage/.kodi/userdata/addon_data/service.cloud.masqelec/gaming-runtime-v1/inbox/`.
El escritor autorizado es EmuELEC MASTER mediante su puente privilegiado existente.
Separar los marcadores: el legacy continúa con `ready.json` schema 1;
v2 usa `ready-v2.json` (exactamente schema:2 y sha256 del editorial.json).
Directorio inmutable `generations/<sha256>/editorial.json`, máx. 8 MiB, UTF-8 JSON.
Los objetos de imagen de esa generación están en
`generations/<sha256>/gaming/media/sha256/<primeros 2 hex>/<sha256>`.
La ruta relativa de medio coincide con gaming_catalog.media_path.
Cada descriptor contiene bytes, sha256 y type; PNG, JPEG, WebP, hasta 8 MiB por objeto, roles cover/logo/screenshot, sin vídeos. Verificar tamaño, digest y formato real según las guardas existentes, y límites agregados del lote antes de aplicar.
El marcador (máx. 4096 bytes) se hace visible únicamente tras cierre/fsync y reemplazo atómico; no sobrescribir lotes inmutables ni seguir enlaces. Una sola entrega pendiente global en el inbox; no reemplazar su marcador antes del ACK terminal. Cloud no sustituye marcadores ni ACK ajenos. El lector legacy no consume v2.

Aceptar la estructura propuesta `schema:2, library, inventory_generation, games`; por juego `resource_revision, metadata, images`.
Campos opcionales: title (256), description (4096), genre/developer/publisher/region/language (256), release_date (YYYY-MM-DD válida), players (entero positivo o intervalo validado por editorial_fields), rating (0..1).
Ausencia = preservar; un valor inválido no reemplaza el válido. No usar null, cadenas vacías o ausencia como borrado. Imágenes: fusionar por rol; validar todos los medios referenciados de la fila antes de aceptarla. EmuELEC conserva precedencia de edición manual frente a scraper; exporta únicamente campos intencionalmente actualizados, no copias por defecto que destruyan ediciones.
Cloud preserva metadatos de filas no incluidas, incluso con un lote no vacío; para una nueva revisión de recurso no hereda automáticamente edición de otro contenido. Inventario, admisión y estrategias mantienen su autoridad separada. No incluir rutas, credenciales, estadísticas, favoritos ni datos personales.

## Consumo y confirmación

Cloud integrará v2 en el trabajador MASTER normal, bajo las guardas y locks existentes de publicación, no durante Gaming. Validar filas contra el inventario actual, aplicar el delta a la vista completa y publicar únicamente tras autenticar, firmar y verificar readback. Mantener el último catálogo válido si falla. La falta de autorización de publicación, firma, red o derechos deja el trabajo pendiente; no concede ejecución.
Propuesta ACK duradero local `ack-v2.json`: schema:2, sha256 (lote exacto), library, generation (vista publicada y verificada), games (mapa gc-id a estado APPLIED/UNCHANGED/STALE/INVALID). APPLIED y UNCHANGED solo tras confirmar publicación/readback y persistencia de la vista; STALE/INVALID no se marcan como scraping completado, se reconcilian o corrigen. Un lote corrupto o no autorizado no obtiene ACK de éxito. Reintento idempotente por sha; si hubo publicación pero no ACK, reconstruirlo verificando el catálogo efectivo. Publicación de ACK atómica, no borrar generación hasta recibirlo. Si el catálogo no cambia, no incrementar su revisión artificialmente.
El cliente descarga catálogo y solo imágenes nuevas por SHA; jamás accede a proveedores ni a credenciales de scraping. Mantener generación fijada durante cada interfaz/sesión conforme al contrato actual.

## Rol y negociación

Se propone `python3 -B -m lib.gaming_navigation editorial-capabilities` mediante el mismo puente privilegiado que view/image. Respuesta version: gaming-navigation/1, result: OK, role: MASTER|CLIENT, editorial_protocols: lista (contendrá c13-editorial/2 únicamente si el lector y ACK están instalados). No exponer MAC, nombre de nodo ni secretos. La autorización se revalida en Cloud con la regla existente MASTER (MAC eth0 y nombre ZeroTier); no confiar en un rol declarado por EmuELEC. Fallo/desconocido deniega escritura y scraping integrado. Rol no equivale a permiso de redistribución o disponibilidad de credencial de publicación. Operación implementada en el candidato con el detector autónomo existente; no requiere importar Kodi. El rol desconocido devuelve BLOCKED y una lista de protocolos vacía.
No emitir v2 sin capability y ACK coordinado. El MASTER realiza scraping USB y GamingCloud exclusivamente; CLIENT importa gamelist.xml USB offline. Los permisos de redistribución de ScreenScraper no están acreditados: no publicar sus resultados sin confirmación. Se permiten datos/medios de autoría propia o autorizados, con el mismo formato.
Validación conjunta dirigida: alta/cambio/baja, delta parcial, revisión obsoleta, imágenes duplicadas y corruptas, lote interrumpido, ACK idempotente, compatibilidad legacy, CLIENT sin proveedor, preservación de admisión y juegos nuevos sin metadatos. Sin instalación física ni publicación productiva.

## Activación y límites de la implementación Cloud

- Para publicar v2, MASTER debe tener primero una generación de navegación autenticada por el binding vigente y su credencial de publicación de laboratorio. Cloud mantiene un historial privado acotado a las últimas 64 generaciones autenticadas observadas por el publicador v2. Una fuente no reconocida queda pendiente; el inventario ordinario sigue avanzando. EmuELEC puede reexportar contra la vista actual sin volver a contactar al proveedor.
- La autorización de redistribución es **independiente** de la capability y está desactivada inicialmente. Solo después de comprobar derechos de los contenidos procesados, el operador puede provisionar `gaming-navigation-v1/editorial-v2.json` en el userdata Cloud (root, 0600, directorio 0700), con JSON exacto `{"schema":2,"redistribution_authorized":true}`. No se crea automáticamente. Revocar retirando el permiso; conservar histórico y catálogo ya publicado. Cloud comprueba también el rol autónomo y la identidad del montaje antes de subir objetos editoriales y confirmar. EmuELEC conserva la responsabilidad de no exportar contenido sin derechos.
- El inbox y su padre deben ser privados, propiedad del usuario efectivo del trabajador (en destino root, 0700). ACK atómico 0600 sin sobrescribir un ACK existente; el productor retira su marcador/ACK después de consumirlo. Los lotes inválidos o no reconocidos no reciben éxito. Cuando v2 está habilitado o ya existe historial, la edición de una revisión conservada tiene prioridad sobre el nuevo seed legacy; la vía legacy y sus marcadores permanecen intactos.
- Evidencia: 20/20 pruebas dirigidas en snapshot de código GitHub (Python 3.12 y OpenSSL disponibles en el ejecutor), 12 de navegación (6 casos nuevos C13), 2 de contrato editorial y 6 de rol autónomo. Transporte GitHub simulado y datos sintéticos, sin OneDrive ni MASTER. No constituye prueba física, entrega EmuELEC ni acreditación del proveedor.
