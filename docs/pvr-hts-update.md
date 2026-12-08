# Actualización de pvr.hts en KodiELEC 21.3.3

Cloud 2.3.25 admite la actualización a pvr.hts 21.3.0 desde 21.2.6.1 y 21.2.6.2.1.
Se conserva el nombre de la biblioteca validada y el identificador de addon.
El diario de 21.2.6.2.1 se conserva. Una transacción anterior sin resolver
aplaza la actualización.
La publicación es independiente de Tvheadend. Cada entrada de
`pvr/pvr.hts/manifest.json` declara compilación exacta de KodiELEC,
versión, SHA256 y tamaño. Los ZIP se resuelven bajo
`pvr/pvr.hts/<COREELEC_ARCH>/`. El cliente comprueba el identificador de
addon y la arquitectura ELF antes de extraer el contenido.

Cloud registra la regla nativa de Kodi que bloquea la actualización
oficial de pvr.hts antes del intercambio, durante el arranque protegido.
La regla se escribe únicamente tras preparar un paquete verificado y con
Kodi detenido. Se respalda la base de addons antes del cambio. Cloud
aplaza la preparación si hay actividad PVR o falta la protección de
arranque.

La preparación conserva el addon original y se completa en el siguiente
arranque normal. La unidad existente realiza el intercambio de directorios
antes de iniciar Kodi. Cloud confirma la nueva versión tras comprobar que
Kodi ha cargado la biblioteca y expone canales PVR. Si se reinicia antes
de confirmar, se restaura el addon anterior en el siguiente arranque
protegido. Un diario revertido impide reintentos de este mismo candidato.
El directorio de datos de pvr.hts se conserva durante el intercambio.

El manifiesto de distribución queda preparado fuera del repositorio
público. Debe coordinarse con las imágenes 21.3.3 verificadas. No se
habilita la instalación de estos ZIP en otras compilaciones.
