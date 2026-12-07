# Transición coordinada de listas IPTV

El mantenimiento PVR usa la versión instalada y la confirma con el proceso y
la API HTTP activos. La lista tradicional se usa en versiones antiguas.
Tvheadend 21.3.14 puede reproducir HLS cuando la lista supera la validación de
metadatos. Cuando ya hay una lista HLS instalada, un cambio de URLs con los
mismos metadatos exactos sigue la vía ordinaria, aunque la lista TS remota
use otros CUID. La transición excepcional requiere Tvheadend 21.3.15
o posterior de la familia 21, respuesta válida de la API nativa y una
aprobación local explícita vinculada a esa red y a ambas listas.

Cloud intenta el mantenimiento ordinario primero. Solo consulta la
aprobación ante un conflicto de metadatos o para continuar una transición
pendiente. Un refresco ordinario no requiere huellas aprobadas ni reinicio.

El destino sigue siendo `/storage/.user/playlist.m3u`. Para una transición
aprobada Cloud descarga y valida HLS, consulta `preview_playlist` y entrega
la revisión y las atestaciones a `stage_playlist`. Tvheadend decide las
identidades y escribe tanto la playlist como la configuración. Las rutas
ordinarias mantienen el comportamiento previo, incluido
`HLS_PLAYLIST_METADATA_MISMATCH`.

## Aprobación local

El archivo `playlist-transition-approval.json` reside en el directorio de
datos del addon Cloud, junto al directorio `tvheadend-update`. Debe ser
regular y privado, propiedad del usuario del addon. La distribución y las
pruebas no instalan una aprobación real. Los campos son:

| Campo | Contenido |
| --- | --- |
| `schema` | `1`. |
| `network` | UUID de la única red IPTV automática que usa la ruta local. |
| `old_sha256` | SHA256 exacto de la lista local anterior, renderizada. |
| `hls_template_sha256` | SHA256 de la plantilla HLS decodificada en UTF-8, antes de renderizar. |
| `transport_origin` | Origen acreditado para el planificador nativo, sin rutas ni credenciales. |
| `restart_until` | Fin de la ventana autorizada, como segundos Unix. |
| `reject_matches` | Opcional. Mapa de CUID HLS a listas de CUID TS cuya asociación se rechaza. Cloud envía el mismo mapa y los SHA256 de ambas listas renderizadas en la prevalidación y la preparación nativa. |
| `identity_changes` | Atestaciones nativas `add`, `remove`, `add_channels`, `retire_channels`. CUID para las altas, UUID locales para las bajas. |
| `kodi` | Listas `present`, `absent` y `groups` con etiquetas esperadas en Kodi. |

Se comprueba la actividad con el control existente, tanto antes de preparar
como antes de solicitar el reinicio de Tvheadend. El diario nativo se
confirma antes de solicitar el reinicio. Cloud escribe por separado un
recibo durable con hashes y la fase, bajo el bloqueo del actualizador de
Tvheadend. Si se pierde la aceptación de `stage_playlist` o falla la
petición de reinicio en un punto indeterminado, Cloud aplaza nuevos intentos.
Un arranque autorizado permite a Tvheadend recuperar su propio diario.
Consultas posteriores reconocen el resultado por el hash local, la
convergencia de los muxes, la salud de Tvheadend y los nombres y grupos
esperados en Kodi. Mientras falte alguna señal se mantiene el aplazamiento.
El recibo se elimina tras confirmar la convergencia. Una nueva ejecución
sobre la misma lista es idempotente.

Kodi conserva su propio estado. El addon consulta JSON-RPC sin reiniciar
Kodi y espera si su caché aún no refleja la transición. La continuidad de
identificadores PVR requiere contrastar HTSP e iUniqueId en el laboratorio.
La comprobación de etiquetas del addon observa convergencia visible.
