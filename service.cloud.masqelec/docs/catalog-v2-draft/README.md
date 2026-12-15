# C07-B · Borrador 2 de intercambio Cloud ↔ EmuELEC

La [arquitectura canónica](../CLOUD_GAMING_ARCHITECTURE.md) prevalece.
Esta revisión conserva el borrador C07-B1 y sus fixtures históricos
como evidencia fijada en `5320f1909903e0f7583dabe3250d2a130ec60e26`.
Cambia la ubicación a GitHub y excluye vídeos de presentación.
Aún requiere acuerdo de ambos proyectos. No modifica gaming-v1.

## Proveedores y responsabilidades

- **OneDrive Gaming** contiene únicamente ROMs, BIOS, ports y sus scripts autorizados.
  Ubuntu es su único escritor. MASTER y CLIENTES usarán credenciales
  lectoras acreditadas, por separado del administrador.
- **MASTER** edita en local. EmuELEC realiza scraping incremental y
  marca una generación local completa. Cloud prepara el catálogo y
  publica en el namespace `gaming/` de `masQelec/cloud.masqelec`.
  Ubuntu no reúne ni publica los metadatos de MASTER.
- **CLIENTE** consulta GitHub y activa una generación local verificada.
  EmuELEC consume esa vista local, incluidas imágenes estáticas.
  Fuentes LOCAL/USB, partidas, favoritos y configuraciones siguen fuera
  del árbol administrado. No se modifica la reproducción de Kodi ni los
  vídeos personales o las cinemáticas propias de juegos.
- **Inventario previo al scraping.** Proponer un diario local de Ubuntu
  por biblioteca con generación, IDs, plataforma, ruta relativa, tamaño,
  SHA-256 y vínculos multidisco/BIOS/ports. Se confirma al terminar una
  operación administrativa. El MASTER consume solo inventario confirmado
  y reconcilia rutas concretas en caso necesario. El transporte del
  inventario queda por acordar. No depender de inotify FUSE ni interpretar
  una desconexión como biblioteca vacía.

## Intercambio propuesto

Esquemas [manifiesto](manifest.schema.json),
[plataforma](catalog.schema.json) y [firma](signature.schema.json).
El paquete es un ZIP determinista con `catalog.json`, sin payloads de
juego. IDs de biblioteca/juego independientes de cuenta o ruta,
revisiones globales y por plataforma, bajas explícitas y recursos por
hash conservan la semántica del borrador anterior. UTC informa la
fecha de publicación. La revisión y la huella determinan cambios y
protegen frente a vueltas atrás. La representación local de la
gamelist de EmulationStation sigue pendiente de acordar con su consumidor.
El formato aditivo para ports usa `launch.port_script` bajo `ports_scripts/`,
`launch.dependencies` para datos descargables y `launch.bios` para BIOS
autorizadas. Los datos de ports residen bajo `ports/`. Cada recurso lleva
tamaño y SHA-256. El descriptor local CLOUD no es un comando procedente
del catálogo. El consumidor verifica procedencia, permisos, compatibilidad
y rutas y lanza exclusivamente desde una copia local validada.

| Objeto GitHub | Ruta |
|---|---|
| Puntero de publicación | `gaming/manifest.json` |
| Firma Ed25519 separada | `gaming/catalogs/signatures/r<revision>.json` |
| ZIP de plataforma | `gaming/catalogs/<system>/<system>_<UTC-date>_r<revision>.zip` |
| Imagen estática | `gaming/media/sha256/<dos-hex>/<sha256>` |

Se firma el prefijo ASCII `masqelec-cloud-catalog-draft2\n` seguido de
los bytes UTF-8 exactos de `manifest.json`. La confianza y el ID de
biblioteca llegan por canal autorizado, fuera del propio manifiesto.
Se valida con la primitiva Ed25519 existente. Cada firma y cada objeto
son inmutables. La clave privada permanece bajo control del publicador
autorizado. Los límites LAB son 16 KiB menos el prefijo para el manifiesto,
16 MiB para ZIP y 8 MiB por imagen. El presupuesto total por biblioteca y
la retención se determinarán según las mediciones y condiciones de GitHub.

## Implementación de laboratorio

`lib/gaming_catalog.py` ejecuta la construcción ZIP desde una generación
local completa, detecta las plataformas modificadas por contenido y
valida firma, referencias y tamaño. El publicador verifica los objetos
y cambia el manifiesto por comparación con su valor previo. El
consumidor descarga solo los ZIP y objetos que faltan, verifica el
snapshot, y activa mediante un puntero atómico. Mantiene la última
generación navegable sin transporte y permite rollback local sin bajar
el máximo firmado. Se reutilizan:

- SHA-256, UTC, ZIP y un `catalog.version` interno, con la revisión
  adicional y sin cambiar el formato STRM existente.
- `catalog_workspace.publish_file_atomic` para staging y activación local.
- El lock privado existente y `firmware_signature.verify_signature`
  con dominio de firma independiente.
- `Schedule.run` del planificador C04/C05 para registrar trabajos
  pendientes ante fallos de transporte. La fuente de una publicación
  pendiente debe seguir siendo una generación local duradera. El
  disparador real y la señal de generación completa requieren acuerdo
  con EmuELEC. El adaptador de esquema y el transporte se inyectan
  explícitamente. Las pruebas usan JSON Schema y un GitHub simulado.

`core_catalog.py`, sus validaciones STRM y el catálogo de películas y
series siguen intactos. `catalog_utils.py` publica el ZIP multimedia
antes de `catalog.version` y usa la API Contents. No sirve llamar ese
publicador directamente para Gaming: sus credenciales y rutas son
multimedia y el reintento con nuevo SHA no conserva la precondición
del manifiesto Gaming. El transporte futuro debe distinguir ausencia
de fallo de red, confirmar bytes disponibles y rechazar un cambio
concurrente del punto de commit. La inspección pública de la distribución
mostró `21`, `develop`, `master` y un canal R45. El canal Gaming no se
creó ni se eligió una rama de producción. La autorización del publicador
debe estar limitada al repositorio de distribución y a un canal protegido.
`lib/gaming_github.py` hace cumplir el namespace `gaming/` con un
transporte inyectado, GET de contenido y actualización con el SHA de
GitHub como precondición. Se valida solo frente a HTTP simulado. La
integración real requiere el transporte autenticado y canal autorizados.
[GitHub Contents API](https://docs.github.com/en/rest/repos/contents).
El namespace en el adaptador no cambia los permisos del servidor y no se presupone que
un token con escritura Contents esté limitado a ese subdirectorio.
Los CLIENTES nunca reciben credenciales de escritura.

Los ensayos acreditan cero solicitudes OneDrive para publicación,
sincronización y vista local **en el simulador**. La apertura real,
navegación, búsqueda y ejecución desde caché todavía necesitan medición
en el consumidor. Las comprobaciones de salud se contabilizarán por
separado. La selección futura de un juego CLOUD usará solo su ruta y
dependencias conocidas, caché atómica, tamaño/hash y pin de sesión.
Las peticiones internas de rclone y la LRU de recursos Gaming siguen
pendientes de medir en físico. La [caché simulada](../GAMING_CACHE_AND_INVENTORY.md)
ya comprueba LRU, reserva y sesiones activas. `CLOUD_RESOURCE_UNVERIFIED`
no se habilita como READY.

## Fixtures y traspaso para Codex EmuELEC

Los manifiestos firmados [r001](fixtures/generations/r001/manifest.json)
y [r002](fixtures/generations/r002/manifest.json), la
[clave pública sintética](fixtures/synthetic-publisher.pub.pem) y los
[objetos bajo gaming/](fixtures/gaming/) son ejemplos de laboratorio.
Incluyen una actualización NES y reutilización PSX multidisco con BIOS
referenciada. No contienen ROMs, BIOS ni credenciales.

> Revisa los tres esquemas y el contrato en
> `service.cloud.masqelec/docs/catalog-v2-draft/` de la rama Cloud
> `feature/cloud-gaming-storage`, junto con
> `tests/test_gaming_catalog_v2.py` y los fixtures firmados de este
> directorio. Propón el formato de generación local
> completa y su señal, IDs con fuentes LOCAL/USB/CLOUD, adaptación
> gamelist o descriptor local, recarga atómica y persistencia de datos
> personales. Revisa `launch.port_script` y `ports_scripts/` independientes
de los datos `ports/`. Verifica las rutas nativas de datos personales y
la persistencia local de los ports que escriban fuera de la caché.
Elimina las previews de vídeo del alcance Gaming, sin
> borrar contenido personal ni cambiar Kodi. Acredita apertura,
> navegación, búsqueda e imágenes desde local y define cómo medir
> cero accesos a OneDrive, incluida ejecución de caché ya válida.
> Mantén gaming-v1, CLOUD_RESOURCE_UNVERIFIED y el candidato C03-R.
> Devuelve discrepancias y plan de validación conjunta antes de
> congelar esquema, activar un transporte real o cambiar el consumidor.
