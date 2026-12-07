# Compatibilidad de la playlist con Tvheadend

El mantenimiento PVR de arranque y el periódico comparten el coordinador,
para MASTER y CLIENTE. Se recupera primero cualquier transacción pendiente.
El actualizador nativo mantiene su requisito de convergencia de la playlist
local antes de sustituir Tvheadend. En un primer arranque puede aplazar la
actualización durante un ciclo mientras se instala la primera playlist.
Tras la actualización o reversión, se comprueban addon.xml, el hash del
ejecutable en marcha y la versión de addon del API. Se selecciona por versión
numérica estable. Kodi 21 con Tvheadend 21.3.14 o superior de la familia 21
puede usar HLS. Otros majors mantienen la ruta tradicional. No se modifica
el selector de releases de Tvheadend.

Si no se puede verificar la versión se conserva la lista local. Una instalación
sin lista puede empezar con la tradicional. Tanto playlist.m3u como
playlist_HLS.m3u se escriben exclusivamente en /storage/.user/playlist.m3u.
El proceso conserva las credenciales locales y nunca registra las URLs de
canal. Antes del reemplazo atómico se revalida la identidad bajo el mismo
bloqueo que usa el gestor Tvheadend. Los ciclos posteriores comprueban
convergencia mediante el API y el mecanismo de importación existente.

La transición HLS exige la misma secuencia y metadatos de canales que la
lista tradicional validada. Se permiten cambios de URL. Un fallo de descarga,
integridad o metadatos conserva el último archivo. Una transición hacia la
lista tradicional desde HLS exige conservar los metadatos de la lista activa.
Si el operador baja Tvheadend fuera del gestor y la lista tradicional no es
compatible con esas identidades o no puede descargarse, el ciclo informa el
fallo y se detiene. El downgrade manual requiere verificar primero la lista
tradicional. El gestor nativo nunca propone un downgrade y no se cambia
playlist durante su transacción.
