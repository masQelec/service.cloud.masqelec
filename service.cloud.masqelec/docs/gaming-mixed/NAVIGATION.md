# GamingCloud para EmuELEC 1.0.0

## Vista de navegación `gaming-navigation/1`

La distribución de laboratorio usa `gaming/navigation/v1/manifest.json`
en `masQelec/cloud.masqelec`, rama `lab/gaming-catalog-v2`.
El manifiesto contiene `schema`, `library`, `revision`, `generation`
y `bytes`. La revisión es creciente. La generación identifica los
bytes canónicos del índice `gaming/navigation/v1/index-<generation>.json`.
Cloud valida tamaño, SHA256 y esquema y comprueba los medios estáticos
antes de sustituir la vista local. El índice se publica antes que el
manifiesto y el manifiesto se reemplaza por comparación y actualización
atómica. Esta vista se distribuye mediante HTTPS y no tiene una firma
adicional ni autoridad de ejecución.

Cloud guarda el último manifiesto e índice válidos en
`/storage/.kodi/userdata/addon_data/service.cloud.masqelec/gaming-navigation-v1/view.json`.
El supervisor privilegiado invoca desde el addon
`python3 -B -m lib.gaming_navigation view`. El resultado
`OK` incluye `view:{manifest,index}` y `storage`, con estados
`OFFLINE`, `MOUNT_UNAVAILABLE` o `UNVERIFIED`. En ausencia de
copia válida devuelve `UNAVAILABLE` o `NAVIGATION_UNVERIFIED`.
Fijar la generación de la vista al abrir EmulationStation y entregar
al frontend solo el documento de datos. El frontend combina USB y
GamingCloud por plataforma sin acceso a las credenciales ni al módulo
privilegiado. La navegación offline usa la misma vista local.

Cada clave de `index.games` es un ID estable `gc-<32 hex>`, derivado
de la biblioteca y la ruta normalizada. Un cambio editorial o la
sustitución del archivo en la misma ruta conserva el ID. Un renombrado
observado como baja y alta recibe otro ID. La fila tiene `platform`,
`format`, `title`, `description`, `images`, `availability` y,
cuando el inventor aporta metadatos de versión, `resource_revision`.
La revisión de recurso permite detectar cambios de tamaño o mtime.
La integridad se acredita por el mecanismo de admisión.
`availability=UNVERIFIED` significa que ver un registro no concede
una reserva. Las imágenes son PNG, JPEG o WebP con tamaño y SHA256.
`python3 -B -m lib.gaming_navigation image SHA256` entrega solo
bytes locales validados de una imagen referenciada, en base64. La
vista carece de rutas ROM, argumentos de ejecución, vídeos y datos USB.

## Inventario y publicación

El mantenimiento periódico enumera por descriptor las cuatro raíces
del montaje gestionado y comprueba sus recibos antes y después. Solo
consulta directorios y metadatos. Descarta symlinks, montajes internos,
rutas fuera del espacio admitido, BIOS como entrada independiente,
pistas auxiliares, partidas, configuraciones y archivos sin formato
de juego reconocible. Las entradas nuevas aparecen con su nombre de
archivo si todavía no tienen edición. El cierre C13 existente
`gaming-runtime-v1/inbox/ready.json` puede enriquecer la vista con
texto e imágenes y nunca añade candidatos ausentes en el inventario.
C12 aporta metadatos ya publicados cuando están disponibles.
Una baja requiere dos observaciones concordantes separadas al menos
300 s. Una vista completamente vacía se bloquea por seguridad.

El rol MASTER puede publicar cuando dispone de su credencial GitHub
limitada a la distribución de laboratorio. El fichero privado
`gaming-navigation-v1/transport.json` en el userdata admite
`read_token` y `publish_token`. El rol CLIENT solo lee. La descarga
no necesita account3, OAuth GamingCloud ni acceso OneDrive. Los
intentos se aplazan bajo Gaming v1 u offline. La lista vigente se
conserva también si falta una imagen prometida, el JSON está roto o
la revisión retrocede.

## Admisión, entrega y cierre

Gaming v1 conserva sus mensajes y una sesión de interfaz sirve para
varios juegos. El supervisor consulta la vista y usa
`gaming-mixed/1 open` para fijar la autoridad C12 antes de reservar.
Para un ID visible invoca
`python3 -B -m lib.gaming_navigation resolve SESSION BOOT SYSTEM GAME_ID GENERATION`.
Cloud cruza la identidad con el catálogo C12 local autenticado que
está fijado para esa sesión. `OK` devuelve biblioteca, generación C12,
plataforma e ID interno para los pasos existentes `prepare`,
`handoff`, `attach` y `release`. El resultado del cruce es una
selección para someter al gate. `prepare` sigue validando clausura,
montaje, integridad, reserva y estrategia. Estados de cruce incluyen
`NAVIGATION_CHANGED`, `MIXED_DISABLED` y
`CLOUD_RESOURCE_UNVERIFIED`. No usar los metadatos visibles como
rutas de ejecución o como criterio de elevación.

La oferta acreditada en laboratorio sigue siendo
`LOCAL_PREPARATION` de un archivo para el consumidor anterior.
La vista enumera otras plataformas y Ports aun cuando estén
pendientes de ejecución. La negociación `content-set/1`, la entrega
multifichero, BIOS, Ports autorizados y `REMOTE_READ` requieren
cerrar el consumidor EmuELEC y acreditar la proyección por plataforma.
El cierre global sigue esperando nueva instancia Kodi y cgroups vacíos.
Los guardados y datos particulares siguen fuera del catálogo.

NG ARM32 y NE AArch64 CPython 3.11 se empaquetan con sus dependencias
de lectura C12. El flujo de metadatos es independiente del ABI.
NE físico y proyección remota efectiva quedan pendientes. Para
revertir en una ventana autorizada, cerrar el juego y EmulationStation
y acreditar `RELEASED/NORMAL`. Reinstalar el ZIP R48 previamente
cotejado, conservando el userdata, montajes y credenciales vigentes.

[Esquema JSON del índice](navigation.schema.json)
