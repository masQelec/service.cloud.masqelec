# Actualización protegida de complementos PVR

Cloud consulta la rama numérica que corresponde a la generación detectada mediante Kodi. Las ofertas protegidas se publican en `pvr/tvheadend/manifest-v2.json` y `pvr/pvr.hts/manifest-v2.json`. Los manifiestos anteriores quedan disponibles para Cloud anteriores a 2.3.32.

Cada oferta contiene el identificador de addon, la generación de Kodi, la versión, el destino exacto, la ruta canónica del ZIP, el tamaño, SHA256 y las compilaciones de firmware cuya ABI se ha comprobado. Las ofertas de pvr.hts incluyen además el SHA256 de la biblioteca de fábrica para cada compilación. Esa huella identifica el binario de referencia y conserva la distinción entre compilaciones con diferentes versiones de fábrica.

Para publicar otra versión, verificar instalación y reversión en las compilaciones que se declaren compatibles, subir cada ZIP en su ruta canónica y comprobar su descarga. Activar después las ofertas. Una versión superior puede llegar desde esos manifiestos sin cambios en Cloud. Una versión igual o anterior a la efectiva no genera intercambio.

Cloud valida la copia efectiva, la arquitectura, el contenido del ZIP y la compatibilidad ABI. Tvheadend usa el selector nativo para comprobar también sus dependencias. El intercambio se ejecuta en el arranque normal, antes de iniciar Kodi y Tvheadend. La preparación requiere que la unidad de arranque ejecute el helper compatible de Cloud y que no exista reproducción o grabación activa. Un fallo sin confirmación se revierte en el siguiente arranque normal. La reversión de Tvheadend recupera la copia de configuración previa al intercambio. El cliente PVR conserva su directorio de datos entre versiones, por lo que la publicación de su ZIP exige compatibilidad con esos datos.

Los firmwares sin ruta de recuperación compatible deben actualizarse por el mecanismo de firmware. Para retirar una oferta se revierte el manifiesto. Los dispositivos con una versión superior conservan esa versión. KodiELEC Settings se distribuye con el firmware.
