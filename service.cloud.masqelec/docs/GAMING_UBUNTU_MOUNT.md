# Montaje administrativo Gaming en Ubuntu

`gaming-cloud.service` es un servicio systemd del usuario ubuntu con
readiness de rclone (`Type=notify`). Monta `gaming_crypt:` en
`/home/ubuntu/GamingCloud` en lectura/escritura, sin `allow-other`,
con acceso 0700 a directorios y 0600 a archivos. El arranque del
servicio de usuario ocurre al iniciar sesión. Se conserva la política
de sesiones de Ubuntu y no se cambia ningún servicio global.

Se reutilizan el perfil administrativo validado, su token y la carga
privada de las claves Gaming. El helper toma el mismo lock exclusivo que
las operaciones de laboratorio con ese perfil. El control de rclone
escucha solo en loopback y exige credenciales locales privadas. Se usan
dos transferencias simultáneas, cuatro comprobadores, un límite de cuatro
peticiones por segundo y reintentos espaciados. systemd puede recuperar
un proceso que falle. La recuperación de una caída real de red queda por medir.

La caché VFS privada persiste en `~/.cache/masqelec-gaming/`, usa modo
`writes`, espera diez segundos antes de subir y tiene un objetivo de 8 GiB,
sujeto a los archivos abiertos o pendientes. Conservarla durante cualquier
desconexión. Cerrar primero las aplicaciones que escriban en el montaje.
El helper rechaza el desmontaje si detecta subidas pendientes, errores
o falta de espacio. El desmontaje normal rechaza un montaje en uso.

```bash
systemctl --user status gaming-cloud.service
python3 -B ~/.local/libexec/masqelec/gaming_ubuntu_mount.py quota
python3 -B ~/.local/libexec/masqelec/gaming_ubuntu_mount.py pending
gio open ~/GamingCloud
python3 -B ~/.local/libexec/masqelec/gaming_ubuntu_mount.py restart
python3 -B ~/.local/libexec/masqelec/gaming_ubuntu_mount.py safe-stop
```

El explorador GTK dispone del marcador GamingCloud. Las rutas preparadas
son `roms/`, `roms/gba/`, `bios/`, `ports/` y `ports_scripts/`.
Alojan únicamente contenido autorizado. Los catálogos y las imágenes se
distribuirán mediante GitHub. Las partidas y configuraciones se guardan
localmente fuera de la caché.

Para retirar el servicio, ejecutar primero `safe-stop` y comprobar que la
unidad está inactiva. Después usar `systemctl --user disable gaming-cloud.service`.
Conservar la caché, la configuración privada y el contenido remoto.
`systemctl --user start gaming-cloud.service` permite reanudar el montaje
mientras la unidad permanezca instalada.

## C07-A7 · Recuperación tras un cuelgue

El journal acreditó que la unidad `Type=notify` agotaba 90 s antes de
`READY=1` y terminaba rclone con SIGINT. En los arranques se observó
actividad de recuperación y descenso de metadatos `Dirty`, mientras
FUSE seguía ausente y `vfs/stats` no respondía. `core/stats` y la cuota
sí pudieron responder por separado. Concuerda con el escaneo VFS previo
al montaje descrito por rclone. El journal acredita el timeout, no
identifica la causa del cuelgue de Ubuntu ni atribuye todos los retrasos
a la red o al proveedor. [rclone mount](https://rclone.org/commands/rclone_mount/)
· [Escaneo VFS](https://github.com/rclone/rclone/issues/4595)
· [Semántica de systemd](https://www.freedesktop.org/software/systemd/man/latest/systemd.service.html#TimeoutStartSec=).

Se cargó `90-c07-a7-recovery.conf` con `TimeoutStartSec=3h` mediante
`daemon-reload`, en la espera automática sin PID. Se mantuvo la unidad
de origen y no se solicitó un arranque. El siguiente intento automático
mantiene la identidad, el lock, la caché y `Type=notify`. El override es
reversible retirando solo ese archivo y recargando el gestor cuando la
cola esté confirmada. La cuota y los errores se verifican por RC. El
contador `Dirty` local indica el progreso de recuperación y no sustituye
la lectura final de la cola.

El candidato `tools/gaming-cloud-supervised.conf` mantiene 90 s de
arranque normal. La acción `supervised-mount` extiende el plazo de
arranque solo mientras hay metadatos sucios o ilegibles. Declara
recuperación demorada si el recuento no cambia durante diez minutos,
conserva el proceso durante esa fase y trata la salida de rclone antes
de FUSE como fallo. El supervisor señala `READY=1` solo con el FUSE de
GamingCloud presente. Si el hijo falla y deja su FUSE huérfano, el
supervisor intenta un desmontaje normal mientras conserva el lock.
En el servicio permanente, el PID principal es el supervisor y rclone
es su hijo. Para repetir el relevo, verificar cola
vacía, ausencia de errores, `Dirty=0` y ausencia de usuarios activos del
montaje. El 15 de diciembre quedó activo `80-c07-a7-supervised.conf` con
el helper independiente `gaming_ubuntu_supervisor.py`. El helper
anterior se conserva y el ajuste temporal quedó con extensión `.disabled`.
Para revertir una vez superadas las mismas guardas, detener con
`safe-stop`, retirar solo el drop-in permanente, devolver al ajuste
temporal la extensión `.conf`, recargar el gestor e iniciar el servicio.
El retorno usa el helper anterior y la misma caché.

Para el cierre, exigir FUSE auténtico, RC VFS con cero activas,
pendientes y errores, reserva local disponible y cuota enlazada al
perfil Gaming. Contrastar SHA-256 de una muestra previamente marcada
para recuperación con una lectura directa del remoto por el rclone
existente, fuera de FUSE. Registrar cantidades y resultados sin rutas
de contenido ni datos OAuth. Para probar futuras interrupciones, usar
otra caché y otro origen local con una escritura sintética pendiente.

## C07-A8 · Cierre y referencia KodiELEC

Se cierra el incidente de readiness FUSE con las evidencias C07-A7.
El supervisor permanente y el procedimiento reversible siguen vigentes.
La causa del cuelgue original de Ubuntu continúa indeterminada.

El tercer montaje Gaming de KodiELEC puede adoptar la separación entre
arranque, recuperación, FUSE disponible y fallo. Tendrá una unidad,
credencial lectora, lease, punto FUSE y caché exclusivos. Solo publicará
readiness tras comprobar su propio origen FUSE. Mantendrá un presupuesto
de arranque para el caso sin recuperación. Su política de caché lectora
se validará por separado; Ubuntu conserva toda escritura en OneDrive.
La referencia se aplica solo al tercer montaje. Los supervisores y las
unidades de los dos montajes multimedia quedan bajo su contrato actual.

El cierre del montaje es independiente de las revisiones del inventario.
[Reconciliación acotada del inventario](GAMING_CACHE_AND_INVENTORY.md#c07-a8--recibos-de-recuperación).

## C10 · Copia del original y verificación de OneDrive

Abrir `/home/ubuntu/GamingCloud` en el explorador y crear
`Cloud-Gaming-C10`. Copiar desde el explorador el original local
`/home/ubuntu/Cloud-Gaming-C10-local/C10-GamingCloud-original.bin`.
El original mide 33.554.432 bytes y su SHA-256 es
`4657d9701b3d8c19c5549074a78b91463d2ba05ef40b06bd2364ea5feab47267`.
La escritura pasa por el crypt existente. Mantener el montaje y sus
claves. El explorador puede terminar antes de que rclone suba el fichero.

Desde el worktree Cloud, comprobar el destino exacto y el fin de
la cola. El segundo comando valida la copia FUSE, comprueba los
metadatos respectivos, lee las vistas remotas cruda y crypt mediante
el RC del proceso existente y coteja la firma de formato crypt y el
SHA-256 descifrado. Usa temporales privados y solo lee el objeto C10.

```bash
cd /home/ubuntu/GitHub/cloud-lab/C05-C-C07-A/work
PYTHONPATH=service.cloud.masqelec:. python3 -B -m tools.gaming_c10_probe
PYTHONPATH=service.cloud.masqelec:. python3 -B -m tools.gaming_c10_probe --verify
```

Solicitar la lectura remota al alcanzar `READY_FOR_REMOTE_READBACK`.
La cola vacía por sí sola puede preceder a la copia. Con nombres crypt
visibles el objeto crudo añade `.bin` al nombre original.
[Formato de rclone crypt](https://rclone.org/crypt/).
