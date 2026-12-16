# Cloud 2.3.37 en MASTER NG

El laboratorio es `root@192.168.1.108`. El preflight de solo lectura encontró
Cloud 2.3.36.3, el journal multimedia v2 activo, dos FUSE y cuatro bind RO,
y un slot 3 RO atendido por `rclone_gaming_1.service` con
`storage-emulators.mount`. El `account3.conf` existente tiene los dos
remotos requeridos y permisos 0600. Se conserva en su ubicación.

## Instalación preparada

Ejecutar en la ventana exclusiva coordinada en #8. Confirmar en Kodi y
Tvheadend que han terminado reproducción, escaneos, limpieza, grabaciones y
partidas. Confirmar que no hay grabaciones previstas durante el corte.

1. Desde el host de laboratorio, copiar el ZIP y su fichero `.sha256` a
   `/storage/.cache/` del MASTER. Comprobar `sha256sum -c` allí y ejecutar
   `unzip -t service.cloud.masqelec-2.3.37.zip`.
2. Extraer primero en un directorio nuevo bajo `/storage/.kodi/addons` y
   comprobar que la raíz extraída es `service.cloud.masqelec` y el
   `addon.xml` indica 2.3.37. Detener Kodi para cambiar el directorio
   del addon. Renombrar el directorio efectivo de 2.3.36.3 a un respaldo
   fuera de `addons`, en el mismo filesystem, y mover al destino original el
   nuevo directorio. Conservar userdata y settings.
3. Detener los dos montajes del piloto en este orden. Confirmar en
   `/proc/self/mountinfo` que han desaparecido tanto `/storage/emulators`
   como `/storage/.mnt/cloud/3`. Inspeccionar los directorios subyacentes y
   confirmar que están vacíos.

   ```sh
   systemctl stop storage-emulators.mount
   systemctl stop rclone_gaming_1.service
   ```

4. Armar los marcadores NG privados y arrancar Kodi. El mantenimiento descarga
   y verifica el manifiesto y los binarios, comprueba los gates de actividad,
   cambia el runtime y valida los dos FUSE y cuatro bind. Después prepara y
   arranca los servicios GamingCloud con el `account3.conf` existente.

   ```sh
   umask 077
   rt=/storage/.config/masqelec/rclone-runtime
   install -d -m 700 "$rt" "$rt/gaming"
   printf 'NG\n' > "$rt/enable"
   printf 'NG\n' > "$rt/gaming/enable"
   systemctl start kodi.service
   ```

5. Verificar `cat "$rt/state"` devuelve `active`, y
   `/storage/.config/rclone/rclone version` devuelve v1.76.1.
   Verificar los dos servicios multimedia y los tres procesos rclone usan la
   misma generación. Comprobar `masqelec-gaming-slot3.service` y
   `masqelec-gaming-view.service`; el alias debe tener el mismo superblock
   que el slot y ambos deben aparecer RO. Comparar únicamente lo que invalide
   la integración nueva. El slot y el alias disponibles no cambian la
   admisión de partidas remotas de #8.

## Rollback

Conservar 2.3.37 durante la transacción de rollback. Abrir la misma ventana
protegida y crear el marcador privado de rollback con Kodi en ejecución.

```sh
umask 077
rt=/storage/.config/masqelec/rclone-runtime
printf 'NG\n' > "$rt/rollback"
```

El mantenimiento detiene solo las unidades GamingCloud gestionadas y los
servicios multimedia, restaura el ejecutable anterior y levanta los dos FUSE
y cuatro bind. Una interrupción en `switching` o `restoring` reintenta
esta secuencia. Esperar `restored` y verificar el servicio multimedia antes
de volver a 2.3.36.3. Si el primer corte se aplazó y nunca se escribió
`state`, retirar los marcadores de activación en vez de esperar
`restored`. Detener Kodi antes de restaurar el directorio anterior del
addon y arrancarlo después. Conservar el journal. El procedimiento restaura
binarios y addon. Los tres archivos OAuth vigentes permanecen en su sitio.

## Alta automática de CLIENT

El operador prepara una sola vez el perfil lector de MASTER. El perfil
publicable exige alcance efectivo `Files.Read` y `offline_access` y una
atestación de que la cuenta, carpeta y credencial obedecen el permiso lector.
El perfil de laboratorio existente puede montarse localmente. Su inventario
observado no acredita ese alcance de publicación. La renovación se hace en
el rclone nativo con su fichero vivo. El cliente recibe el mismo perfil
lector mediante TLS, sujeto a pertenencia a la red privada de ZeroTier ya
gestionada por el operador. Los clientes no requieren OAuth, certificados,
claves compartidas ni ficheros de configuración puestos a mano. La red
seleccionada debe contener únicamente miembros autorizados para leer
GamingCloud y mantener las reglas anti-suplantación del controlador.

El operador genera un certificado TLS para MASTER y guarda ambos ficheros
como `publisher.crt` y `publisher.key` con permisos 0600 dentro de
`$rt/gaming`. Registra solo el descriptor público de descubrimiento en
`lab/gaming-catalog-v2`, ruta
`gaming/config/slot3-enrollment/<sha256 del ID de red ZeroTier>.json`.
El descriptor tiene los campos `kind` igual a `slot3-unified/1`,
`network` igual al ID de red, `address` igual a la IPv4 privada de
MASTER en esa red, `cert_sha256` igual al SHA256 del certificado DER, y
`profile` igual a `gaming_slot3_runtime.fingerprint(account3, media_configs)`
tras atestar el perfil lector. El hash del perfil excluye los tokens OAuth.
El descriptor no contiene credenciales. El listener TLS usa TCP 47836
ligado a la interfaz ZeroTier. Habilitarlo con
`printf 'NG\n' > "$rt/gaming/publish"` bajo `umask 077`. Cerrar la
publicación retirando ese marcador y, para revocar el acceso del cliente a
la fuente, revocar el consentimiento del lector o su autorización en origen
según corresponda.

Un CLIENT NG con multimedia v2 activa descubre el descriptor en el trabajo
periódico. Verifica la red y el certificado antes de leer el perfil, coteja
los remotos y la identidad, verifica OAuth con una copia privada y confirma
`account3.conf` de forma atómica con permisos 0600. Una revisión ya aplicada
no se reaplica. Una pérdida de conectividad se reintenta y un fallo
confirmado de autenticación recupera usando una revisión nueva. El cliente
reconcilia directorios, unidades, FUSE y bind tras la instalación y en cada
arranque mediante el planificador existente. El alta se aplaza si falta
conectividad, pertenencia a la red, publicación lectora o ventana local
segura. NE queda excluido incluso si recibe el descriptor.

[Coordinación Cloud y EmuELEC #8](https://github.com/masQelec/service.cloud.masqelec/issues/8)
