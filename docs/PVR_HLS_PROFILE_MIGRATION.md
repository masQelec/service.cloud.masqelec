# Selección HLS y transición del perfil IPTV

Cloud 2.3.24 selecciona HLS en la ruta Kodi 21 a partir de Tvheadend 21.3.20.
La selección exige que la versión de /api/serverinfo coincida con addon.xml,
y que el ejecutable del proceso en ejecución coincida con el hash del addon.
La ruta TS se conserva para versiones anteriores. Si la identidad del proceso
no se puede acreditar, se conserva la lista local. Una bajada de versión que
dejaría identidades incompatibles queda bloqueada.

MASTER y CLIENTE recorren el mismo mantenimiento PVR en NG y NE. Se mantiene
/storage/.user/playlist.m3u. Una instalación nueva puede comenzar con la lista
TS validada, configurar Tvheadend y efectuar la transición automáticamente
cuando la red haya asimilado su lista TS.

La política pvr_hls_transition_policy.json acredita las dos plantillas
exactas y las decisiones revisadas de altas, bajas y rechazos del proveedor.
Cloud comprueba que la lista TS renderizada para la cuenta coincide byte por
byte con la vigente. A partir de la única red correspondiente y de los
inventarios en ejecución resuelve únicamente las bajas acreditadas a UUID
de mux y canal de ese perfil. El reconciliador nativo mantiene la autoridad
sobre identidades, correspondencias, DVR y referencias compartidas. Una
plantilla distinta, una red no convergida o una baja con asociaciones
ambiguas impide generar la autorización.

La autorización local liga el ejecutable, la red, el hash de la lista local
y el hash de la plantilla HLS. El preflight de Tvheadend produce una revisión
que se entrega a la fase de preparación nativa. Ante actividad incompatible
se aplaza la operación. El diario de Tvheadend coordina el cambio de la
playlist y las identidades durante el arranque. Cloud comprueba la
convergencia tras la recuperación y evita reinicios repetidos. Una
transacción cuya preparación o resultado no se pueda acreditar queda
aplazada para permitir la recuperación nativa. Las actualizaciones ordinarias
con identidades compatibles siguen el flujo habitual.

El plan acreditado para la pareja de plantillas actual conserva 681
identidades, da de baja 33 y da de alta 35. El fichero de política sólo
incluye hashes, identificadores de catálogo, decisiones y testigos de
convergencia. Los datos del perfil y las credenciales se obtienen localmente.
Una nueva pareja de plantillas requiere acreditar sus decisiones antes
de autorizar otra migración excepcional.
