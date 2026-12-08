# Actualización de pvr.hts en KodiELEC 21.3.3

Cloud 2.3.25 admite el salto de pvr.hts 21.2.6.1 a 21.2.6.2.1.
La publicación es independiente de Tvheadend. Cada entrada de
`pvr/pvr.hts/manifest.json` declara compilación exacta de KodiELEC,
versión, SHA256 y tamaño. Los ZIP se resuelven bajo
`pvr/pvr.hts/<COREELEC_ARCH>/`. El cliente comprueba el identificador de
addon y la arquitectura ELF antes de extraer el contenido.

El gestor opera si Kodi ya tiene desactivada la actualización oficial
para pvr.hts. La preferencia sigue perteneciendo al usuario. Si está
habilitada o no se puede acreditar, Cloud aplaza la entrega. También
aplaza si hay reproducción, suscripciones, grabaciones o temporizadores
próximos, o si la protección de arranque no está acreditada.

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
