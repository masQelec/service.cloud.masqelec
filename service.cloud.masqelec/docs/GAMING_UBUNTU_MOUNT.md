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
