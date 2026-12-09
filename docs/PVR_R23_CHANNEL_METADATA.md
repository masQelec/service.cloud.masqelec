# R23 · Nombres históricos IPTV

## Incidencia y estado

**Estado de R23-C.** El candidato Cloud 2.3.26 conserva la corrección validada en R23-B. La matriz se comprueba por integración con los artefactos exactos de KodiELEC y selección del addon con Kodi de escritorio. La prueba posterior en equipos físicos queda como verificación operativa.

El CLIENTE NG observado tenía 716 muxes, servicios y canales. Sus URLs ya coincidían con la playlist HLS. En 115 canales un nombre fijo de Tvheadend prevalecía sobre `iptv_sname`. Kodi mostraba el nombre recibido por HTSP. `DEFERRED_KODI_CONVERGENCE` conservaba el recibo de migración y el retorno de playlist impedía llegar a pvr.hts.

Según la auditoría de producción aportada, las seis pruebas individuales pasaron y el cambio manual normalizó los 115 canales. La siguiente ejecución cerró el recibo y llegó a `STAGED_FOR_BOOT`. El reinicio físico de ese CLIENTE sigue pendiente.

## Autoridad del bouquet gestionado

R23-B toma el nombre de la playlist como autoridad para los canales inequívocamente ligados al bouquet gestionado. Si la identidad del canal y el stream están acreditadas, un nombre fijo discrepante pasa a `autoname=True`, incluso si alguna vez se editó deliberadamente dentro del bouquet. Los canales manuales que carecen de ese vínculo, los ajenos y las asociaciones ambiguas quedan fuera. Un canal que ya muestra el nombre esperado se deja intacto.

El CUID posicional se reasignó entre generaciones de playlist. La auditoría inicial revisó 23 revisiones de la plantilla y encontró dos coincidencias históricas exactas de los seis pares aportados. El inventario se conserva como evidencia complementaria reproducible. El runtime sólo consulta el hash HLS autorizado de la política de transición existente. La plantilla HLS autorizada incorpora CUID para las 716 entradas. El parser exige ese campo en esta generación y aplaza si falta, se repite o discrepa del que anuncia el mux. [Inventario histórico](/home/ubuntu/GitHub/service.cloud.masqelec/docs/PVR_R23_CHANNEL_NAME_HISTORY.json)

| CUID HLS | Nombre fijo observado | Nombre de la playlist | Resultado R23-B |
|---|---|---|---|
| 941 | `\|ES\| A3SERIES` | `A3SERIES HD` | PASS |
| 189 | `\|ES\| AMC` | `AMC` | PASS |
| 246 | `\|ES\| LA 2 FHD` | `LA 2 FHD` | PASS |
| 216 | `\|ES\| AMC LIVING FHD` | `AMC LIVING FHD` | PASS |
| 4 | `\|ES\| M+ LALIGA FHD` | `M+ LALIGA HDR` | PASS |
| 942 | `\|ES\| FDF FHD` | `FDF` | PASS |

La reparación usa el recibo de migración HLS existente y se ejecuta tras verificar el hash y la convergencia de la playlist y antes de `kodi_converged()`. Correlaciona la red por URL local y UUID del recibo, el bouquet por `iptv-network://<uuid>`, y el canal con su único servicio y mux. Exige coincidencia de CUID, URL íntegra, `iptv_sname` y numeración. Excluye vínculos múltiples y campos incompletos. La puerta de Kodi conserva su criterio anterior. Si una asociación estructuralmente ambigua impide satisfacer la comprobación, el recibo permanece.

Bajo el lock de ciclo de vida de Tvheadend, Cloud vuelve a comprobar identidad, transacciones, actividad de Kodi y Tvheadend y estado de la playlist antes de cada escritura. Sólo envía `{"uuid": …, "autoname": true}` a `idnode/save`. La API permite comprobación y escritura mediante llamadas separadas, por lo que un cambio administrativo simultáneo puede ocurrir entre ambas. El funcionamiento ordinario sin recibo y las plantillas ajenas a esta política conservan su ruta previa.

El recibo guarda el UUID antes de cada escritura. Ante un fallo parcial, Cloud reconstruye el plan desde la API y omite los canales que ya convergieron. `autoname` es un campo `PO_NOSAVE` en la versión publicada de Tvheadend. La persistencia nativa consiste en que el canal carezca de nombre fijo en su archivo de configuración. Cloud espera ese guardado y sincroniza el archivo y directorio antes de permitir que se cierre el recibo. Una lectura de Kodi por sí sola puede adelantarse al guardado, como se observó en el laboratorio.

El cambio nativo notifica HTSP y permite a Tvheadend recalcular asociaciones EPG automáticas y el icono público. La comprobación de lectura posterior compara los enlaces, la configuración de icono de usuario y las asociaciones EPG manuales expuestas por la API. Los diagnósticos contienen estado y contadores agregados.

Se mantiene `refetch_period=60` minutos. La errata `EXTRMADURA TV` se deja para una revisión separada de las plantillas autorizadas.

## Evidencia y límites de validación

- **PASS · Suite completa de Cloud.** 2708 pruebas. Incluye fallo parcial, reanudación, espera de persistencia, bloqueo por actividad, nombre de servicio anunciado irrelevante, conflicto de identidad y pruebas de compatibilidad. La integración con el mantenimiento verifica que alcanza el actualizador existente, con `STAGED_FOR_BOOT` simulado.
- **PASS · Perfil sintético con APIs simuladas.** 716 canales, 601 coincidentes y 115 discrepantes. Se comprobaron los seis pares del informe, 115 escrituras, convergencia Kodi simulada, cierre del recibo y segunda ejecución sin escrituras.
- **PASS · Perfil sintético con runtime real.** Binario Linux de Tvheadend del commit `78035b975f2103322e42c4ffb218c99208770628` y Kodi de escritorio. 716 canales, 115 escrituras de `autoname`, cierre del recibo después del guardado y convergencia Kodi real. Se conservaron los UUID de mux, servicio y canal, los ID HTSP y PVR Kodi, la numeración y los enlaces del bouquet. Después del reinicio de Tvheadend se comprobaron de nuevo los 716 nombres, UUID de canal e identidades HTSP y Kodi.
- **PASS · Prueba nativa de un canal con contenido HLS sintético.** Respetó los bloqueos por reproducción, grabación activa y grabación próxima. Conservó el temporizador y comprobó el UUID, canal, horas y SHA256 del archivo de una grabación real del laboratorio. Tras reiniciar Tvheadend siguió un cambio posterior de nombre con el mismo CUID.
- **Alcance del laboratorio.** La comprobación de versiones anteriores prueba enrutamiento y aplazamientos. Las pruebas de runtime usan perfiles sintéticos. El laboratorio no sometió un equipo físico a un corte de alimentación.

## Reproducción

Desde la raíz del código Cloud:

```bash
PYTHONPATH=service.cloud.masqelec python3 tools/pvr_channel_name_history.py ../cloud.masqelec
PYTHONPATH=service.cloud.masqelec:tests python3 -m unittest test_pvr_channel_metadata test_pvr_native_playlist test_pvr_native_integration test_tvheadend_activity test_pvr_hts_update
PYTHONPATH=service.cloud.masqelec python3 -m unittest discover -s tests -p 'test_*.py'
git diff --check
```

`tools/pvr_channel_metadata_runtime.py` se ejecuta con el builder `masqelec/tvheadend-builder:21-r4`, montando el directorio compilado de Tvheadend en `/binary`, el addon en `/addon` y los scripts en `/tools`. Usar `PYTHONPATH=/addon`. El binario existente del laboratorio se encuentra en `tvheadend-lab/build/20261207-004225-media-delivery/build.linux`. El modo por defecto funciona con red de contenedor aislada. Para reproducir la evidencia real de Kodi, usar `R23_REAL_KODI=1` con Kodi de escritorio y perfil temporal que escuche JSON-RPC localmente en 39980 y apunte pvr.hts a 39982. Verificar que 39980, 39981 y 39982 están libres antes de levantar el laboratorio. Para reproducción y grabación, montar `tvheadend-lab/fixtures/libav-http-r9f/hls` en sólo lectura y pasar la ruta de montaje en `R23_HLS_FIXTURE`. El perfil de escala se ejecuta con `tools/pvr_channel_metadata_large_runtime.py` y el mismo perfil Kodi de laboratorio nuevo. Ambos usan cuentas y playlists sintéticas.

## Validación de publicación R23-C

| Rol | Perfil exacto de firmware | Selección de paquetes | Mantenimiento simulado |
|---|---|---|---|
| MASTER | NG arm, build 20261208223744 | Tvheadend 21.3.21 y pvr.hts 21.3.0 para ARM de 32 bits | Arranque y periódico PASS |
| MASTER | NE aarch64, build 20261208223917 | Tvheadend 21.3.21 y pvr.hts 21.3.0 para AArch64 | Arranque y periódico PASS |
| CLIENTE | NG arm, build 20261208223744 | Tvheadend 21.3.21 y pvr.hts 21.3.0 para ARM de 32 bits | Arranque y periódico PASS |
| CLIENTE | NE aarch64, build 20261208223917 | Tvheadend 21.3.21 y pvr.hts 21.3.0 para AArch64 | Arranque y periódico PASS |

Los TAR e imágenes SYSTEM coinciden con las publicaciones 21.3.3. Ambos incluyen Python 3.11 de su arquitectura, Cloud 2.3.25 como addon de sistema, repository.masQelec 21.2 y Settings 21.3.6. Se probaron los selectores y la validación ELF y ZIP de los dos paquetes externos con esos `os-release`. Las dos imágenes contienen el prefijo HTTPS `masqelec_21` autorizado para Cloud en el binario Kodi. La prueba C++ existente del filtro comprobó que la excepción autoriza el ZIP 2.3.26 para ese addon y repo exactos.

El rol se evaluó con pares sintéticos de MAC y ZeroTier. MASTER genera y publica su catálogo. CLIENTE sincroniza el catálogo remoto y selecciona su trabajador rclone. El arranque y el temporizador PVR llaman al mismo coordinador en los dos roles. Las rutas de Cloud, el addon activo, las transacciones y la playlist bajo `/storage` son comunes. La integración usa un perfil temporal y simula las dependencias externas. En cada combinación el primer mantenimiento cerró la migración y el periódico devolvió `UNCHANGED`. El runtime de Kodi y Tvheadend usó el contenido extraído del ZIP definitivo y repitió las 115 escrituras y las 716 identidades después de reiniciar Tvheadend.

Se validó la selección de Cloud con Kodi de escritorio usando las copias de fábrica extraídas, el ZIP de distribución anterior y el ZIP candidato. Se ensayó la selección desde el addon de sistema y desde una copia 2.3.25 en el perfil de almacenamiento. Tras colocar el ZIP candidato en el perfil de laboratorio y volver a arrancar, Kodi seleccionó 2.3.26 y arrancó el servicio, conservando el addon de sistema, los ajustes y el archivo testigo en addon_data. El ensayo del actualizador automático de Kodi de escritorio se detuvo en la clasificación del repositorio local como privado para un addon de sistema. La excepción de KodiELEC para la URL de producción se verificó por separado en el código, la prueba C++ y los binarios de las dos imágenes. No se conectó a dispositivos de producción.

La regresión final ejecutó 2708 pruebas tanto con el código fuente como con el contenido extraído del ZIP definitivo. El procedimiento oficial `_tools/generate_repo.py` generó el ZIP. Como en la distribución anterior, el paquete habilita `firmware_policy.RUNTIME_ENABLED` y la rama de código fuente conserva su valor de desarrollo.

## Comprobación posterior en MASTER y CLIENTE

En cada equipo, sustituir el usuario y el nombre del equipo por los del acceso SSH autorizado. El bloque consulta versiones, montajes y estados. Repetir después de que termine el mantenimiento periódico y, si pvr.hts estaba en `STAGED_FOR_BOOT`, después del siguiente reinicio normal.

```bash
MASQ_DEVICE='root@NOMBRE_O_IP_DEL_EQUIPO'
ssh -F /dev/null -o StrictHostKeyChecking=yes "$MASQ_DEVICE" 'sh -s' <<'SH'
set -eu
awk -F= '/^(VERSION_ID|VERSION|COREELEC_ARCH|COREELEC_DEVICE)=/ {print}' /etc/os-release
for addon in     /usr/share/kodi/addons/service.cloud.masqelec     /storage/.kodi/addons/service.cloud.masqelec     /storage/.kodi/addons/service.tvheadend43     /storage/.kodi/addons/pvr.hts     /usr/share/kodi/addons/service.coreelec.settings     /storage/.kodi/addons/service.coreelec.settings; do
    if test -r "$addon/addon.xml"; then
        printf '%s  ' "$addon"
        sed -n 's/.*[[:space:]]version="\([^"]*\)".*/\1/p' "$addon/addon.xml" |
            sed -n '/^[0-9][0-9]*\.[0-9]/ {p;q;}'
    fi
done
receipt=/storage/.kodi/userdata/addon_data/service.cloud.masqelec/playlist-transition-receipt.json
if test -e "$receipt"; then echo 'MIGRATION_RECEIPT=PRESENT'; else echo 'MIGRATION_RECEIPT=ABSENT'; fi
awk '$5 ~ /^\/storage\/\.mnt\// {print "MOUNT", $5}' /proc/self/mountinfo
for log in /storage/.kodi/temp/kodi.log     /storage/.kodi/userdata/addon_data/service.cloud.masqelec/service.log; do
    if test -r "$log"; then
        grep -E 'Rol dispositivo detectado: (MASTER|CLIENT)|service.cloud.masqelec .*v2.3.26|channel_metadata [A-Z_]+ examined=|\[PVR\] (Mantenimiento|Playlist|Convergencia IPTV|Configuración|Salud|pvr_hts_update):' "$log" |
            tail -25 || :
    fi
done
SH
```

En una migración pendiente, cotejar el inventario de canales y temporizadores antes y después y esperar `Mantenimiento: OK`, `Convergencia IPTV: CONVERGED` y recibo ausente. El siguiente ciclo debe quedar sin escrituras de normalización. Un equipo con pvr.hts listo para el arranque puede mostrar `STAGED_FOR_BOOT` en el ciclo de preparación y `UPDATED` o `UP_TO_DATE` tras reiniciar.

## Distribución 2.3.26

El ZIP de ambas ramas de distribución tiene SHA256 `a07318f9c5949f478d5a3bc16d4c0ee3eb408f054f22f235f97867b6100ef459`. El índice de `masqelec_21` usa MD5 `c31a37c962963753c3194987070846b7` y el de `master` usa MD5 `f4898a428e7d9a4485e9d36d827a9845`. El ZIP 2.3.25 conserva SHA256 `c84eeb42c98399e76de08dfa1cbbad6d8191f997566c6f25ae332c46670baad5` en los dos índices.

[ZIP de KodiELEC 21](https://raw.githubusercontent.com/masQelec/repository.masQelec/masqelec_21/addons/1.0/Amlogic/arm/service.cloud.masqelec/service.cloud.masqelec-2.3.26.zip) · [ZIP de la distribución histórica](https://raw.githubusercontent.com/masQelec/repository.masQelec/master/addons/1.0/Amlogic/arm/service.cloud.masqelec/service.cloud.masqelec-2.3.26.zip)
