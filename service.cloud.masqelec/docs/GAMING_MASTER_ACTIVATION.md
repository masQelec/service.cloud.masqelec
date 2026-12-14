# C07-A3 · Validación física y reversión del slot 3

Se trabajó en el MASTER autorizado, con su identidad verificada a partir
del preflight C07-A2 y SSH con comprobación estricta de clave de host. El
sondeo incremental confirmó las tres identidades distintas, compatibilidad
crypt, dos FUSE y cuatro binds, y el slot 3 libre. Cloud 2.3.36.1 estaba
habilitado y un proceso Kodi vivo mantenía el lease de servicio de Cloud.
No se observaron una sesión gaming activa, una solicitud de pausa o
unidades de otra prueba física. La transacción tomó el lock de ventana,
la admisión de Cloud y el fence de escritor.

## Custodia local

Se creó un archivo OpenPGP cifrado con AES-256 para el archivo que
contiene las claves crypt. El secreto aleatorio de apertura quedó en
otra ubicación privada del usuario. La restauración temporal 0700,
con archivo restaurado 0600, coincidió en todos los bytes con el
original, y una apertura con secreto incorrecto falló. Se eliminó el
temporal al terminar. El respaldo es local y no se verificó una copia
fuera de Ubuntu. Se reutilizaron las claves Gaming y el OAuth del
candidato anterior. No se modificó ni se volvió a autenticar el
candidato privado de Ubuntu.

## Instalación, prueba y resultado

| Comprobación | Resultado |
|---|---|
| Archivos privados y unidad del slot 3 | Instalación comprobada durante el ensayo. Reversión completa posterior. |
| Arranque supervisado | PASS físico. `Type=notify` llegó a active/running y el PID principal era el rclone nativo 1.52.2. |
| Exclusión y presentación | PASS físico. El proceso heredó el lock nativo. Se acreditó `gaming_crypt:` en `/storage/.mnt/cloud/3` como FUSE de solo lectura. |
| Cuota | Lectura correcta. 5 368 709 120 bytes totales y 0 B usados en la muestra. |
| Escritura sintética | FAIL. Se probó `rcat` y luego `copyto` con un archivo temporal. El diagnóstico dirigido de la subida devolvió `unauthenticated`. La cuota y el listado sí respondieron. No se atribuye el rechazo a un scope o a una causa OAuth más específica sin evidencia. |
| Lectura de contenido y SHA-256 | BLOCKED. La subida no creó un objeto verificable para la lectura FUSE. |
| Limpieza | Se verificó que el nombre exclusivo de prueba no quedó en la cuenta. Ningún objeto ajeno se incluyó en la limpieza. |
| Renovación OAuth | Pendiente. No se forzó renovación, revocación ni autenticación. |
| Reversión | PASS del slot 3. Se retiraron los archivos y la instancia de prueba. Se verificó ausencia de montaje y unidad. |
| Preservación | Kodi, Cloud, Tvheadend, los dos FUSE multimedia y los cuatro binds se confirmaron activos al finalizar. |
| Inicio permanente | Pendiente de superar la escritura, lectura, recuperación y renovación. El slot 3 quedó desmontado y sin inicio permanente. |

Cloud 2.3.36.1 carece del módulo de arranque C07 y su `flock` no permite
`--no-fork`. Se usó una instancia exclusiva del slot 3 con el lock
existente de Cloud y un lanzador exec que conserva PID y descriptor.
No se actualizó Cloud ni rclone. El [supervisor de la transacción](../../tools/cloud_gaming_master_activation.py)
mantiene admisión y fence durante arranque, parada y acceso OAuth.
El cliente rclone de la prueba de escritura opera solo con el FUSE
Gaming parado y el lock de cuenta adquirido. Si se detecta un fallo,
la limpieza usa el nombre aleatorio exacto de la prueba y la reversión
afecta únicamente a los archivos creados para el slot autorizado.

El próximo intento requiere revisar el rechazo de escritura con el
operador o propietario de la cuenta y reconfirmar la ventana. No
reinterpretar una lectura de cuota como permiso de escritura. La
lectura FUSE, la integridad SHA-256, la renovación y el arranque
permanente siguen pendientes. No se introdujeron ROMs ni catálogos
reales y no se habilitó acceso de CLIENTES.

Evidencia depurada en
`/home/ubuntu/GitHub/cloud-lab/C05-C-C07-A/c07-a3-b2-evidence`.
