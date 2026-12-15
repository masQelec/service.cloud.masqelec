# C07-A4 · Ubuntu administrador, MASTER y CLIENTES lectores

La [arquitectura canónica](CLOUD_GAMING_ARCHITECTURE.md) mantiene OneDrive
Gaming para ROMs, BIOS y ports autorizados. Solo Ubuntu administra ese
contenido. MASTER publica catálogos a GitHub y consume OneDrive con
permiso lector. CLIENTES reciben catálogos de GitHub y acceden a
contenido OneDrive exclusivamente mediante el futuro acceso lector.

## Resultado de Ubuntu

La configuración privada existente de Ubuntu subió un archivo sintético
por `gaming_crypt:`. La lectura descifrada produjo el mismo SHA-256
`93b2f8bbec07f92c6ad34ed5c4c21ecac49418e07d40e9e6db5c4ab71fd47957`.
Se comprobó la cabecera crypt y que el objeto subyacente no estaba en
claro. Ubuntu eliminó solo esa ruta y verificó su ausencia en las dos
vistas. El refresh natural cambió el token del candidato local; las
opciones y las identidades permanecieron intactas. No se repitió el
consentimiento OAuth. El resultado histórico de escritura en MASTER no
acredita un scope lector y deja de ser un requisito funcional.

## Preparación lectora, pendiente de concesión

1. Crear una identidad lectora separada y dar acceso de **visualización**
   a la carpeta Gaming. Tramitar una concesión delegada propia con
   `Files.Read` y `offline_access` si la política requiere renovación.
   Incluir otros scopes mínimos solo si son necesarios para descubrir el
   destino. Microsoft documenta `Files.Read` para cuentas personales
   y archivos compartidos con el usuario. La versión actual de rclone
   permite configurar `access_scopes` y sus defaults incluyen permisos
   de escritura. [Microsoft Graph](https://learn.microsoft.com/en-us/graph/permissions-reference#filesread) · [rclone OneDrive](https://rclone.org/onedrive/#onedrive-access-scopes)
2. Registrar el resultado del consentimiento o la evidencia del proveedor
   para esa concesión, con scope efectivo lector y sin compartir el
   token administrativo. Configurar repositorio/drive y raíz para referir
   la misma biblioteca cifrada. Comprobar la identidad del recurso
   compartido y el acceso de la identidad lectora. Un valor local de
   `access_scopes` o el flag `--read-only` por sí solo no acredita
   el alcance de una credencial preexistente. No trasladar el candidato
   de Ubuntu a MASTER.
3. Preparar archivos privados del slot 3 con el OAuth **lector**, el
   wrapper `gaming_crypt:` y las claves crypt autorizadas por canal
   separado. Usar permisos 0700/0600. Antes de ejecutar la unidad,
   validar que el mecanismo de refresh del rclone objetivo conserva
   el alcance mínimo. La compatibilidad de opciones de la documentación
   de rclone actual con 1.52.2 y la raíz compartida todavía requiere
   validación específica. No renovar a ciegas con los scopes por defecto.
4. Si el proveedor o esa versión no permite compartir el subárbol y
   certificar su alcance, usar un servicio de lectura autenticado con
   permisos mínimos y revocación por cliente, pendiente de diseño y
   autorización. Evaluar entrega de archivos concretos por identificador
   y límites del proveedor. Mientras falte una concesión segura, dejar
   MASTER y CLIENTES sin credenciales Gaming y sin distribución.
   MQC2 multimedia no se reutiliza para repartir esos secretos.

La credencial compartida lectora aún no existe en el laboratorio.
El respaldo local cifrado ya verificado se conserva sin cambios.
El operador dispensó la copia externa para la cuenta de laboratorio
vacía. No se transfirió el respaldo ni la clave de apertura.

## Próxima ventana lectora autorizada

Antes de activar la unidad candidata, repetir solo las guardas
operativas del MASTER y verificar el lease del arranque y el escritor
único del archivo OAuth lector. Ubuntu vuelve a subir el mismo contenido
sintético con un nombre exclusivo y guarda su ruta exacta y SHA-256.
Durante la ventana, montar solo en lectura mediante
`masqelec_rclone_gaming@crypt.service` y leer esa ruta para cotejar
SHA-256. No buscar el archivo por enumeración de biblioteca ni
realizar una prueba negativa de escritura desde MASTER. Observar una
recuperación del montaje y la renovación natural si llega a producirse.
Ubuntu elimina solo su objeto de prueba tras la lectura. Si falla el
montaje, retirar solo el slot 3 y comprobar los dos FUSE y cuatro binds.
La herramienta histórica de escritura en MASTER tiene su CLI retirado.
No se habilita el arranque permanente sin superar los requisitos.

## C07-A5 · Alternativas de acceso lector

Candidato preferente: identidad independiente y concesión lectora al
contenido Gaming, con OAuth *delegado* y mínimo privilegio. Microsoft
documenta `Files.Read` para cuentas personales y para descarga de
contenido con un elemento conocido y autorizado. El descubrimiento
por enlaces compartidos debe comprobarse por separado. El backend
OneDrive de rclone documenta limitaciones en «Shared with me» y en
accesos directos que remiten a otra unidad.
[Permisos Graph](https://learn.microsoft.com/en-us/graph/permissions-reference#filesread) ·
[Descarga Graph](https://learn.microsoft.com/en-us/graph/api/driveitem-get-content?view=graph-rest-1.0) ·
[OneDrive en rclone](https://rclone.org/onedrive/#can-not-access-shared-with-me-files).

Si no puede acreditarse esa concesión con OneDrive Personal y el rclone
del dispositivo, evaluar un servicio autenticado de entrega de solo
lectura. Entregaría únicamente bytes de recursos autorizados por ID y
revisión, con cuotas y sin entregar el token administrativo. Sigue
pendiente de acuerdo e implementación. `--read-only` permanece como
defensa adicional y no acredita el alcance del token.

En la futura ventana MASTER, usar únicamente la credencial lectora
acreditada. Comprobar lectura del archivo sintético preparado desde
Ubuntu, hash, recuperación, renovación natural, exclusión de propietario
y continuidad multimedia. Retirar el archivo exclusivamente desde Ubuntu.
