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
