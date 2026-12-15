# Contrato de integración masQelec-Ports

Propuesta para coordinar con el productor `masQelec-Ports`, línea base
`ba36dae`. Se consume su `manifest.json` de `schema_version=1`, descrito
en `docs/CONTRACTS.md` de ese repositorio. Cloud distribuye una referencia
firmada al manifiesto y a su paquete, sin mantener un segundo manifiesto
de ejecución. Los campos nuevos de esta propuesta requieren aceptación
explícita del productor antes de publicar un port consumible.

| Área | Datos del manifiesto del productor |
| --- | --- |
| Identidad y origen | `id`, `name`, `version`, `source` con repositorio y commit inmutable. El identificador de catálogo apunta al mismo ID de port. |
| Plataformas | `architectures.ng` y `.ne` conservan el estado de cada objetivo. Cada artefacto distribuye una lista `targets` y declara arquitectura ELF, ABI, libc y kernel mínimo. NG/NE comparten un artefacto solo con evidencia para ambos objetivos y el mismo hash. |
| Ejecutables y scripts | Cada artefacto declara ejecutables, lanzador opcional y hashes SHA-256 por ruta relativa interna, junto con el hash global del paquete de `hashes.package_sha256`. El script requiere aprobación del equipo de lanzamiento y va en el paquete verificado. |
| Dependencias y runtimes | `dependencies` fija ID, versión, destino y SHA-256 de dependencias empaquetadas o referenciadas. Los runtimes se identifican explícitamente con ABI y revisión. El supervisor elige un perfil permitido por hardware. |
| Gráficos | `graphics` declara API y versión mínima, perfil EGL/GLES o SDL, requisitos de GPU, pantalla y audio. EmuELEC vincula capacidades de entrada a su perfil local. |
| Recursos originales | `original_assets_required` y las referencias de datos declaran qué aporta el usuario. IDs, tamaños y hashes se comprueban antes de preparar. Los datos no redistribuibles quedan fuera del paquete. |
| Espacio y persistencia | `storage.install_bytes`, `temporary_bytes` y `persistent_paths` delimitan instalación, preparación y rutas persistentes autorizadas. EmuELEC asigna un perfil por ID de port y, si depende del formato, motor. |
| Procedencia y aprobación | `license` conserva SPDX, revisión y derechos de cada componente y recurso. `validation` distingue estático, laboratorio y físico por destino. `publication` exige aprobación del productor. |

El productor prepara fuentes, toolchains, adaptaciones, dependencias,
licencias y artefactos. Cloud transporta los paquetes como datos,
verifica firma y cierre de hashes, comprueba reserva e instala en un
árbol local separado de FUSE. `ports/` puede aportar datos y
`ports_scripts/` referencias de scripts; la presencia de un script
descargado no autoriza su ejecución. EmuELEC resuelve el ID con su
registro local de motores, administra mandos y sesiones y protege tanto
la vista activa frente a LRU como las partidas fuera de la caché. El
uso de PortMaster puede ser un adaptador opcional. Se conservan el
frontend y el lanzamiento existentes para LOCAL y USB.

No hay paquete de producción, binarios ni código nuevo del productor
en esta fase. El siguiente acuerdo con masQelec-Ports debe precisar la
estructura interna de los artefactos de `schema_version=1` o versionar
su evolución si no fuera aditiva. Cloud mantiene `CLOUD_RESOURCE_UNVERIFIED`
hasta que el consumidor y los perfiles objetivo estén acreditados.

## C07-B6 · Referencias y aceptación entre proyectos

Contrato contrastado con `masQelec-Ports`
`f067c2b1c540cd94900e1026ee314c5f403a6276`, descendiente de
`859b9e961c86c32735f68b315aded13136e01275`. El productor conserva la
autoridad sobre el archivo `manifest.json`, el ZIP por variante o grupo
de variantes, sus hashes y las licencias. La revisión de preparación
Cloud parte de `782bdcf031c5b1114a16a3ed2ae5044f7cc74555` y el repositorio
EmuELEC de `7051dda96e3e0fe2d205efb9f68aa9f9eef277c8`. El estado del
consumidor se registra en su laboratorio.

El enlace en el catálogo identifica ID, versión y objetivo mediante
descriptores existentes de ruta, bytes y SHA-256 para el manifiesto y
el ZIP. Cloud coteja el mismo hash publicado por el productor y entrega
una copia instalada localmente. EmuELEC combina el manifiesto recibido
con su perfil local acreditado de runtimes, gráficos y arquitectura. Un
script referenciado en `ports_scripts/` requiere que el manifiesto del
productor lo identifique y que el adaptador lo apruebe. La sesión asigna
rutas persistentes según el perfil del consumidor. Cada objetivo exige
evidencia y licencias propias aunque comparta los bytes con otro.

En el subtipo experimental 2048, `id=masqelec-2048`,
`engine=libretro`, `core`, `core_sha256`, `profile_sha256`,
`frontend_required` y `storage` ya tienen representación concreta.
`payload_files` fija el tamaño y SHA-256 de cada miembro. El
`port-dependencies.json` externo es la misma representación que el
`manifest.json` del ZIP. Se contrastaron igualdad y hashes para NG y NE
con los artefactos R00-D2-E1. El catálogo permanece deshabilitado y el
manifiesto declara publicación bloqueada. El adaptador necesita
RetroArch API 1 con contenido vacío y perfil persistente propio. El
paquete SDL2 es una línea de runtime del mismo productor.

Las variantes con ejecutables o scripts generales amplían esa misma
fuente de verdad cuando el productor acepte sus campos. Este corte
prepara ese acuerdo y sus referencias. Se mantiene el esquema único y
el productor conserva su código y releases.

## C08 · Entrega R00-G1 y piloto 2048

Consumir `schema_version=1` del productor, fijado en
`8e2aba2dc8d3083e80d9ec13be1eda3350df8526` sobre el piloto
`f067c2b1c540cd94900e1026ee314c5f403a6276`. Sus traspasos
`docs/handoffs/R00_G1_PORTS_TO_CLOUD.md` y
`docs/handoffs/R00_G1_PORTS_TO_EMUELEC.md` describen árboles
descomprimidos, variantes, recursos compartidos y los manifiestos únicos.
Cloud solo añade metadatos de distribución e integridad en el catálogo
firmado. Conserva los cuatro valores del productor `REMOTE_READ`,
`LOCAL_TECHNICAL`, `LOCAL_PREPARATION` y `FULL_LOCAL_FALLBACK`.
Los tres últimos requieren política del consumidor. EmuELEC resuelve
ABI, runtimes, preparación, ejecución y persistencia en local.

Primer piloto 2048: fijar variante NG/NE, verificar el manifiesto y
el núcleo `core/2048_libretro.so`, y prepararlo como
`LOCAL_TECHNICAL` en la caché nativa. El índice R00-G1 declara ambos
conjuntos de datos vacíos. SDL2 sigue siendo un runtime independiente.
La referencia `ports_scripts` se trata como dato hasta que exista un
adaptador autorizado. El juego conserva sus saves locales y carga
sin ROM. Acreditar arranque y cierre, caché técnica y save en ambas
variantes. Usar un fixture sintético independiente para comprobar
lectura remota por rangos. La aprobación de publicación del port y
sus licencias sigue bajo custodia del productor.

## C08-F · Piloto conjunto 2048 en laboratorio

Con el productor `8e2aba2dc8d3083e80d9ec13be1eda3350df8526`, fijar
la generación R00-G1
`544373c2cd0ea8e593df0fc43eec164fe0abb54d82a038eb61b9a2a35e6c125d`.
La prueba consume el catálogo local por ID y autentica los manifiestos
originales de NG/NE contra el índice y la referencia del productor.
La selección `LOCAL_TECHNICAL` verifica cada núcleo antes de incorporarlo
a la caché. El frontend RetroArch de EmuELEC lo abre sin ROM. El
directorio de guardado nativo es privado y se mantiene al cerrar
y liberar la sesión. En QEMU user el directorio se creó dentro del
árbol de raíz del invitado para respetar el recorrido `openat` de 2048.
El segundo lanzamiento de cada variante reutiliza su caché técnica.
Se guardaron 40 bytes en ambas variantes. Esta evidencia acredita el
flujo local de preparación. La publicación y el frontend físico
conservan sus puertas.

El HEAD verificado del productor avanzó a
`539b4b3363fab1d7bda4df17ee27d7b11efea5c8` durante el ensayo.
Ese commit prepara Chocolate Doom. El manifiesto de 2048, sus fuentes
y la evidencia R00-G1 de referencia son idénticos entre ambas revisiones.

## C08-G · Aceptación de R00-G2 y Chocolate Doom

Fuente de Chocolate Doom 3.1.1 y Freedoom Phase 2 0.13.0 BSD-3-Clause
fijada en `539b4b3363fab1d7bda4df17ee27d7b11efea5c8`. HEAD del
productor observado `f678ae8564010cf483b5abcaf791de02d314316b`, con
entrega Cave Story independiente. R00-G2 permanece idéntico. Véanse
`docs/handoffs/R00_G2_BINDING.md` y `docs/handoffs/R00_G2_CLOUD_ACK.md`
en el repositorio productor. EmuELEC base
`7051dda96e3e0fe2d205efb9f68aa9f9eef277c8`, addon
`71826a133ee7435014d4d3818498a771724a8fc6`, Cloud base
`7d4770d01aeac07dc82accc6eeee824ce65da284`. Los cambios de Cloud se
mantienen en la rama local de coordinación.

El campo aditivo `producer` en la entrada ports fija una versión y
descriptores `{path,bytes,sha256}` por ABI. La ruta exacta es
`gaming/ports/<id>/<version>/<arch>.json`. El cliente autentica la
generación con la firma Ed25519 existente, comprueba los bytes del ZIP
fijado por la generación y después el descriptor del manifiesto
productor `schema_version=1`. No se añade una firma ni se transforma
el manifiesto del productor. Se compara su JSON UTF-8 original byte a
byte mediante SHA-256 antes de interpretarlo, con nombres duplicados
rechazados. La identidad de generación se fija en la sesión, fuera del
ZIP. El SHA-256 total del WAD compartido y los 110 bloques de 256 KiB
coinciden entre las dos variantes y el catálogo. Cada lectura sigue
pasando por el verificador de bloques.

La resolución local del piloto comprueba la clausura nativa, manifiesto,
arquitectura ELF, hash del ejecutable, SDL2_mixer y el binario SDL2
referenciado por hash en el manifiesto productor. La referencia SDL2
corresponde al **binario**, no al SHA-256 del JSON del runtime. El
lanzador declarado concuerda con el catálogo y queda como metadato.
El consumidor acreditado invoca el ejecutable desde almacenamiento
nativo. Los ZIP son artefactos administrativos. El WAD se proyecta en
solo lectura. Los saves y la configuración pertenecen al perfil local.
El formato admite metadatos de runtime independientes. Los artefactos
R00-G2 mantienen sus rutas firmadas `ports/runtimes/`. Un espacio
lógico `runtimes/` en una publicación futura necesita la versión
y las referencias correspondientes, sin mover los objetos vigentes.

Preflight de publicación: preparar un directorio de versión inmutable
para recursos comunes y específicos. Verificar los bytes, licencias,
manifiestos, directorios persistentes y correspondencia en la vista
lectora. Preparar después el ZIP y el manifiesto de generación. Activar
la generación firmada como último paso. Mantener generaciones
anteriores y archivos en uso hasta cerrar sus sesiones y preservar
rollback. Los artefactos R00-G2 tienen publicación bloqueada. El
resolutor los admite solo con la marca explícita de laboratorio.
No se ha publicado ningún objeto experimental ni se ha agregado al
inventario acreditado de OneDrive.

Para el siguiente port, declarar el patrón de I/O y medir el consumo
real antes de promover otro perfil Gaming. El piloto Doom acredita
el camino POSIX verificado con un único WAD remoto compartido.
EmuELEC sigue siendo dueño de los ejecutables locales, los mandos,
el audio, el guardado y la salida. Los lanzamientos físicos requieren
el ciclo de servicio y un perfil de seguridad objetivo.
[VFS y recuperación](CLOUD_GAMING_ARCHITECTURE.md#12-c08-ghi--perfiles-vfs-y-sesiones) ·
[Piloto compartido](GAMING_MASTER_PREFLIGHT.md#c08-i--secuencia-compartida-ng-y-ne).

## C09 · Continuidad del traspaso

Contratos de referencia sin cambios. Productor Chocolate Doom
`539b4b3363fab1d7bda4df17ee27d7b11efea5c8`, HEAD observado
`f678ae8564010cf483b5abcaf791de02d314316b`, EmuELEC
`7051dda96e3e0fe2d205efb9f68aa9f9eef277c8` y addon
`71826a133ee7435014d4d3818498a771724a8fc6`.
Cloud C08 `87a4ae356452f64882c6d6c14000f8e90fcf92d6`.
El perfil C09-512 mejora el timedemo local con los bloques
firmados existentes. Se conservan el WAD compartido por ABI,
las versiones inmutables, el manifiesto productor y Ed25519.
EmuELEC conserva control de sesión, caché técnica, saves y
retorno a Kodi. Si el lector queda en EIO, cerrar la sesión
antes de reabrir rangos. Mantener IPC v1 y
`CLOUD_RESOURCE_UNVERIFIED` antes de acreditar el objetivo.
[Resultados y recuperación](CLOUD_GAMING_ARCHITECTURE.md#13-c09--tráfico-verificación-y-recuperación).

## C12 · Transporte de manifiestos

Cloud prepara un catálogo local firmado con los manifiestos schema_version=1
NG/NE de 2048 y Chocolate Doom, los ZIP y las carátulas. El enlace firmado
cubre SHA-256 y tamaño para `gaming/ports/<id>/<versión>/<ng|ne>.json`.
Los metadatos de laboratorio siguen marcados como bloqueados por el
productor. El WAD Freedoom permanece como referencia compartida en el catálogo.
Productor inspeccionado `f678ae8564010cf483b5abcaf791de02d314316b`.
Cave Story R01-P3 usa NXEngine Libretro y permanece
`blocked-experimental` con activos originales sujetos a comprobación.
Su entrega todavía carece de compatibilidad operativa con el resolutor
actual. El [ciclo C12](catalog-v2-draft/README.md#c12--ciclo-operativo-y-traspaso-a-emuelec)
define el orden de publicación y activación.
