# C14-A/B — Activación optativa del backend Gaming

Base C13-P: 417a4783399e2e0ae382eb1873e28a275ccbb92b.
Continuidad: feature/gamingcloud-integration. No despliegue automático.

## Alcance

La unidad C05-B original sigue intacta. El nuevo drop-in de laboratorio
`lab/masqelec-cloud-backend.service.d/20-gaming-catalog.conf` conecta el
argumento C12 `--gaming-catalog-config` de forma explícita. No se instala
ni habilita desde Kodi. Mantiene ProtectSystem=strict y añade solo dos
rutas de escritura (catálogo y spool), más PrivateTmp para OpenSSL.
La configuración, claves públicas, inbox y exportación Ubuntu son de
solo lectura desde la unidad. El exportador y el operador son externos
a esta unidad. El spool se crea también en CLIENT para mantener un
único drop-in. No se requiere token para leer el canal público.

## Perfil candidato

El perfil habitual de Cloud debe existir. Preparar previamente como
propietario del servicio los directorios 0700:

- scheduler-v1 (existente C05-B)
- gaming-catalog-v2
- gaming-runtime-v1
- gaming-runtime-v1/spool
- gaming-runtime-v1/inbox (solo MASTER)

En gaming-runtime-v1, config.json y las claves PEM públicas fijadas
fuera del canal deben ser archivos regulares 0600. Ejemplo CLIENT,
sin credenciales (sustituir el ID y el nombre de la clave por los
valores acreditados de la generación C12):

    {"role":"CLIENT","branch":"lab/gaming-catalog-v2","library_id":"REEMPLAZAR","public_keys":{"REEMPLAZAR":"lab.pem"}}

MASTER añade inbox="inbox", spool="spool", baseline="baseline.json",
confirmed_export="confirmed.json". La base y exportación confirmada
se entregan por el canal administrativo existente, en archivos 0600.
No se admite journal_root en este perfil físico: el journal escritor
permanece en Ubuntu. El token de publicación es optativo, solo MASTER
y exclusivamente canal de laboratorio. No incluirlo en GitHub ni en
unidades systemd. En la primera prueba usar lectura sin token.

El preflight valida layout, rol, canal, permisos, dependencias de
Python mediante el constructor C12 y una verificación Ed25519 real
con el vector público RFC 8032. No ejecuta el ciclo ni hace peticiones
de red. No acredita todavía el contenido editorial ni la identidad
de las claves fijadas; la generación firmada se valida en el consumidor.
El preflight no modifica el selector ni inicia unidades.

## Validación antes de cualquier intervención física

Desde Ubuntu, sincronizar exclusivamente la rama de integración.
Ejecutar las pruebas dirigidas de preflight, daemon y runtime C12.
Verificar la unidad combinada con systemd-analyze en un entorno
de laboratorio. Comprobar Python del objetivo NG/NE con jsonschema
Draft202012Validator y sus dependencias, y /usr/bin/openssl con el
preflight. No instalar paquetes por pip en el dispositivo ni reducir
las protecciones si faltan dependencias. Registrar las versiones y
preparar una solución de empaquetado compatible si falta alguna.

En una futura ventana física autorizada, preparar los directorios y
perfil, verificar que el addon candidato coincide con el daemon,
aplicar el procedimiento de selección y rollback C05-B, instalar
la unidad y drop-in exclusivamente en el directorio systemd local
verificado del objetivo. Acreditar lectura real del canal, identidad
firmada, supervivencia a reinicio de Kodi, reinicio del daemon,
offline y recuperación, y preservación de PVR y multimedia.
No habilitar en arranque hasta completar la prueba reversible.
Si se necesita volver al modo addon, seguir C05-B: drenar sesiones,
detener propietarios, seleccionar addon, retirar el drop-in/unidad
candidata y restaurar el código emparejado si procede. Conservar
estado y configuración privada.

No se transfieren todavía escrituras OAuth, montaje ni recuperación
real desde Kodi al daemon. No se activa Gaming v1 READY por el
daemon solo. La lista negra y los pilotos permanecen pendientes.
