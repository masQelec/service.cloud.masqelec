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

## C07-A6 · Consentimiento lector y descarga directa

Ruta prioritaria de laboratorio: una identidad Microsoft Personal
lectora dedicada, invitada como **personas específicas** con permiso
**puede ver** sobre una carpeta sintética. La cuenta administrativa de
Ubuntu mantiene su autenticación y su configuración. OneDrive Personal
no permite otorgar permisos sobre el elemento raíz del drive. Para
conservar el layout activo, se ensayará primero con una carpeta de
laboratorio y luego se evaluará una concesión privada por carpeta
`roms`, `bios`, `ports` y `ports_scripts`. Evitar enlaces públicos.
[Invitaciones Graph](https://learn.microsoft.com/en-us/graph/api/driveitem-invite?view=graph-rest-1.0).

1. En OneDrive web, desde la sesión propietaria, abrir **Compartir** en
   la carpeta sintética, elegir **Personas específicas**, desactivar
   la edición e invitar a la cuenta lectora. En un perfil de navegador
   separado, iniciar sesión con la lectora y aceptar la invitación.
   Usar únicamente una muestra propia en la ventana autorizada.
2. En Ubuntu LAB, preparar una autorización delegada separada con
   `Files.Read` y `offline_access` si la aplicación necesita
   renovación. Revisar la pantalla de consentimiento y los scopes
   concedidos. Si el cliente requiere un scope de escritura, cancelar.
   El equipo que prepara el lector conservará los IDs de unidad y
   carpeta por un canal privado. Resolver directamente con
   `GET /drives/{drive-id}/items/{item-id}` y descargar el recurso
   conocido mediante `/content`. Verificar lectura, denegación de
   recursos no compartidos, renovación y revocación. No registrar el
   token, URLs temporales de descarga ni IDs de cuenta.
   [Metadatos](https://learn.microsoft.com/en-us/graph/api/driveitem-get?view=graph-rest-1.0) ·
   [Descarga](https://learn.microsoft.com/en-us/graph/api/driveitem-get-content?view=graph-rest-1.0).
3. El endpoint de descubrimiento `/shares` documenta `Files.ReadWrite`
   como mínimo delegado para cuentas personales, por lo que queda
   fuera de la ruta lectora. rclone moderno permite `access_scopes`,
   `drive_id` y `root_folder_id`, pero el acceso a «Shared with me»
   tiene limitaciones y no se acreditó lectura cruzada con IDs directos.
   rclone 1.52.2, el del último MASTER, no ofrece `access_scopes` en la
   receta del backend. Ensayar primero Graph y rclone moderno aislado,
   conservando el rclone global. Una prueba criptográfica incluirá
   descifrado en Cloud y comparación del hash esperado.
   [Shares](https://learn.microsoft.com/en-us/graph/api/shares-get?view=graph-rest-1.0) ·
   [rclone OneDrive](https://rclone.org/onedrive/#can-not-access-shared-with-me-files) ·
   [rclone 1.52.2](https://github.com/rclone/rclone/blob/v1.52.2/backend/onedrive/onedrive.go).

Si el acceso directo queda acreditado, usar identidad y token separados
por lector autorizado cuando la administración lo permita. Si falla con
la menor concesión, evaluar un plano de entrega autenticado. Cada cliente
obtiene solo el recurso solicitado y se prefiere descarga directa del
proveedor tras autorización, siempre que sea compatible con las
condiciones del proveedor y su confidencialidad. Una pasarela remota
de solo lectura queda como alternativa. Ubuntu y MASTER no actuarán
como retransmisores permanentes. No distribuir credenciales de escritura.

## C07-A7 · Puertas separadas para MASTER y CLIENTES

Preparar primero una concesión lectora de laboratorio. Registrar el rol,
la clase de concesión, `Files.Read`, el resultado de una ruta concedida
y el rechazo de una ruta fuera de la concesión. Mantener el token y los
IDs de Graph en el perfil privado. Un lector realiza exclusivamente
GET sobre el `driveItem` conocido. En `/content`, enviar el bearer solo
a Graph y seguir la URL preautenticada por HTTPS sin credenciales del
perfil. Exigir tamaño y SHA-256 tras descifrar. Omitir las URLs firmadas
de la evidencia. [Descarga Graph](https://learn.microsoft.com/en-us/graph/api/driveitem-get-content?view=graph-rest-1.0)

El pase de laboratorio habilita solicitar una ventana MASTER, previa
autorización expresa. La identidad MASTER conserva su concesión de
lectura y sus credenciales de publicación GitHub separadas. Un CLIENTE
piloto tendrá su propia concesión de lectura y deberá superar la prueba
de revocación sin afectar MASTER. Sin identidad, invitación y
consentimiento, ambos roles permanecen pendientes. Ubuntu es el único
escritor de Gaming en OneDrive.

## C07-A8 · Consentimiento del operador en un piloto sintético

1. En Ubuntu crea una carpeta local temporal de prueba y un texto
   `reader-probe`. Calcula su SHA-256. Usa un perfil crypt desechable del
   escritor con `filename_encryption=off` y `directory_name_encryption=false`
   sobre otro directorio **local**. `rclone --config <perfil-local> copyto
   <texto> writer:reader-probe` produce `reader-probe.bin`. Desde OneDrive
   web en Ubuntu, el propietario sube ese fichero cifrado a una carpeta
   privada de prueba. Compartir con **Personas específicas → Puede ver**
   a una identidad lectora MASTER de ensayo y una identidad CLIENTE de
   ensayo, ambas separadas del propietario. Cada una acepta su invitación
   desde un perfil de navegador separado. No usar la biblioteca real.
2. Desde la sesión del propietario, obtener los tres IDs de Graph de esa
   carpeta sintética, su unidad y `reader-probe.bin`, por metadatos exactos
   de la carpeta y su fichero. Entregar solo esos IDs, el SHA-256 esperado
   y un perfil crypt local 0600 para el **fixture**. Su única sección es
   `[probe]`, con `type=crypt`, `remote=/nonexistent`, los dos modos de
   nombres anteriores y las claves desechables del fixture. El perfil
   administrativo y las claves de Gaming permanecen en Ubuntu.
3. En una aplicación pública de laboratorio para cuentas personales,
   habilitar el flujo de dispositivo y configurar Microsoft Graph con
   permiso delegado `Files.Read`. En un entorno Python aislado con MSAL,
   desde el worktree Cloud, ejecutar una vez por identidad:

   ```bash
   PYTHONPATH="$PWD/service.cloud.masqelec" /ruta/venv/bin/python -B \
     tools/gaming_reader_oauth_lab.py --client-id "$LAB_CLIENT_ID" \
     --account "$READER_ACCOUNT" --drive "$FIXTURE_DRIVE_ID" \
     --folder "$FIXTURE_FOLDER_ID" --item "$FIXTURE_ITEM_ID" \
     --crypt-profile "$FIXTURE_CRYPT_CONFIG" --sha256 "$FIXTURE_SHA256"
   ```

   Usar una terminal privada. Abrir la URL de dispositivo mostrada por el
   comando con la identidad lectora seleccionada y cotejar el permiso de
   lectura. El comando realiza listado de una página, lectura por ID,
   descifrado local, hash y renovación. Para certificar ausencia de
   escritura, conservar los scopes devueltos en forma de lista de nombres
   y cotejar **Puede ver** en Administrar acceso del propietario. El
   cliente no tiene operaciones de escritura. El bearer solo va a Graph;
   el CDN del piloto es `*.files.1drv.com`. Si el proveedor usa otro
   destino, verificarlo antes de ampliar la lista.
4. Cuando lo solicite la consola, retirar a esa identidad el acceso a la
   carpeta sintética y continuar. Un `403` o `404` de Graph confirma
   revocación del acceso a la carpeta. Un fallo de transporte o un `401`
   del token no se acepta como prueba de revocación. Verificar por
   separado que retirar CLIENTE no cambia el acceso de MASTER. Los
   informes solo guardan el rol, número de consultas y estados PASS/FAIL.

El transporte, la renovación, la reconexión y la revocación se probaron
con respuestas sintéticas. La lectura crypt y el hash se comprobaron con
rclone local y perfiles desechables. La concesión efectiva en OneDrive
requiere los pasos interactivos anteriores.
[Flujo de dispositivo](https://learn.microsoft.com/en-us/entra/identity-platform/v2-oauth2-device-code) ·
[Listado autorizado](https://learn.microsoft.com/en-us/graph/api/driveitem-list-children?view=graph-rest-1.0) ·
[Descarga Graph](https://learn.microsoft.com/en-us/graph/api/driveitem-get-content?view=graph-rest-1.0).

## C07-A9 · Piloto nativo de rclone desde Ubuntu

El fixture `reader-probe.bin` ya está preparado en el directorio privado
indicado abajo, junto con su SHA-256 en claro y un perfil crypt desechable.
El operador debe subir **solo el fichero binario cifrado**, desde la sesión
propietaria en Ubuntu, a una carpeta OneDrive nueva que no contenga otros
recursos. Compartir con las dos identidades Microsoft Personal mediante
**Personas específicas → Puede ver**. Cada identidad debe aceptar su propia
invitación en un perfil de navegador separado. Desde el propietario, obtener
los IDs de unidad y carpeta según el procedimiento anterior. Conservar esos
IDs localmente. Usar una app pública de laboratorio para cuentas personales
con devolución `http://localhost:53682/` y permiso delegado `Files.Read`.

Desde el worktree Cloud, inicializar y consentir **un perfil por vez**:

```bash
pilot="$HOME/.local/state/masqelec-gaming/c07-a9-reader-pilot"
export PYTHONPATH="$PWD/service.cloud.masqelec:$PWD"
role=master  # Repetir luego con client en otro perfil de navegador.
python3 -B -m tools.gaming_native_reader_pilot init-role "$role" \
  --drive "$FIXTURE_DRIVE_ID" --folder "$FIXTURE_FOLDER_ID" --client-id "$LAB_CLIENT_ID"
rclone --config "$pilot/$role.conf" config reconnect reader:
python3 -B -m tools.gaming_native_reader_pilot verify "$role"
python3 -B -m tools.gaming_native_reader_pilot refresh "$role"
```

Abrir la pantalla de consentimiento en el perfil del lector escogido y
cotejar identidad y alcance de lectura. Si rclone solicita la unidad,
usar el ID propietario de la carpeta de ensayo y conservar su raíz
fijada. El verificador rechaza cambios de unidad, raíz, app o scopes
pedidos. `verify` lista y lee con procesos nuevos, sin montar FUSE ni
usar caché. `refresh` vence solo la entrada local del perfil de prueba
y exige un nuevo token de acceso y una lectura crypt con el mismo
SHA-256. Para una reconexión explícita, repetir `config reconnect` con
la misma identidad y volver a ejecutar `verify`.

La pantalla OAuth acredita los permisos de la app. **Administrar acceso**
en OneDrive debe acreditar por separado **Puede ver** para cada lector.
Ni `Files.Read` ni el archivo de configuración demuestran por sí solos
que el backend pueda abrir esa carpeta compartida. Retirar a CLIENTE,
ejecutar `python3 -B -m tools.gaming_native_reader_pilot revoked client`
y volver a comprobar `verify master`. Después retirar a MASTER y ejecutar
`revoked master`. Solo se acepta un rechazo definitivo del proveedor en
un `cat` remoto nuevo, con una lectura previa del mismo perfil y carpeta.
Un token inválido o un fallo de conectividad se registra como inconcluso.

La versión local 1.60.1-DEV ofrece los tres parámetros requeridos, pero
rclone documenta límites de «Compartido conmigo». Si falla la raíz fijada
tras el consentimiento, registrar el resultado sin ampliar scopes y
comparar con el piloto Graph por IDs y descifrado crypt local descrito
arriba. Una pasarela lectora queda como alternativa sujeta a autorización.
[Backend OneDrive](https://rclone.org/onedrive/#can-not-access-shared-with-me-files) ·
[Reconectar rclone](https://rclone.org/commands/rclone_config_reconnect/).

## C08-D · Acceso directo y accesos directos

El fichero de ensayo ya está preparado en
`~/.local/state/masqelec-gaming/c07-a9-reader-pilot/reader-probe.bin`.
Para cada lector Personal, el operador conserva una captura depurada
de **Administrar acceso → Puede ver** y abre la invitación desde su
propio perfil de navegador. El procedimiento C07-A9 inicializa los
dos perfiles con la unidad y carpeta exactas y completa
`rclone config reconnect reader:` con la identidad correspondiente.
Los perfiles y los identificadores quedan en Ubuntu.

Probar primero la unidad y raíz fijadas mediante los comandos
`verify` y `refresh`. Repetir `verify` tras una reconexión explícita.
Si el backend no logra abrir la raíz pero el lector la ve en la web,
probar el flujo Graph por `drive-id` e `item-id` del procedimiento
anterior y verificar SHA-256 tras crypt. Conservar evidencia de
lectura correcta y del rechazo definitivo tras revocar cada lector
por separado. La inspección de la ACL acredita el permiso efectivo
sobre la carpeta. El scope acredita el permiso OAuth delegado.

rclone documenta que **Compartido conmigo** carece de acceso directo
como vista. Su alternativa usa **Agregar acceso directo a Mis archivos**.
Microsoft indica que en OneDrive Personal esta acción requiere **Puede
editar**, por lo que un perfil que solo recibe **Puede ver** conserva
su ACL y usa el camino por IDs. Si un acceso directo ya está presente,
solo se considera testeable cuando mantiene la ACL de lectura y aparece
como carpeta utilizable con la misma identidad y el mismo objeto.
Un `.url` o un enlace público no entra en el piloto.
[Backend OneDrive de rclone](https://rclone.org/onedrive/#can-not-access-shared-with-me-files) ·
[Accesos directos en OneDrive](https://support.microsoft.com/en-gb/onedrive/add-shortcuts-to-shared-folders-in-onedrive) ·
[Microsoft Graph por ID](https://learn.microsoft.com/en-us/graph/api/driveitem-get?view=graph-rest-1.0).

## C09 · Punto de reanudación del operador

El único fichero que se sube a OneDrive es
`~/.local/state/masqelec-gaming/c07-a9-reader-pilot/reader-probe.bin`
(110 bytes cifrados). Desde la sesión propietaria en Ubuntu,
crear una carpeta OneDrive privada nueva, por ejemplo
`Cloud-Gaming-C09`, subir el fichero y compartir la carpeta con
**Personas específicas → Puede ver**. Usar cuentas Microsoft
Personal independientes para MASTER y CLIENTE. Cada persona
acepta la invitación en su propio perfil de navegador. Confirmar
en **Administrar acceso** que las dos identidades solo tienen
permiso de vista y que el fixture carece de enlaces públicos.

Desde la sesión Graph autorizada del propietario, consultar
`GET /me/drive/root:/Cloud-Gaming-C09?%24select=id,parentReference`
(si se eligió otro nombre, codificar esa ruta real). Tomar
`id` para `FIXTURE_FOLDER_ID` y `parentReference.driveId` para
`FIXTURE_DRIVE_ID`. El cliente de la aplicación pública de
laboratorio es `LAB_CLIENT_ID`. Los identificadores se usan
solo en Ubuntu. Para el piloto Graph por IDs, consultar también
el fichero con `GET /drives/{drive-id}/items/{folder-id}:/reader-probe.bin`
y usar su `id`. [Obtener driveItem](https://learn.microsoft.com/en-us/graph/api/driveitem-get?view=graph-rest-1.0).

Ejecutar el bloque del
[piloto rclone existente](#c07-a9--piloto-nativo-de-rclone-desde-ubuntu)
desde `/home/ubuntu/GitHub/cloud-lab/C05-C-C07-A/work`.
Primero `role=master` y luego `role=client`, con el navegador
correcto en cada consentimiento. `init-role` escribe el perfil
aislado y fija unidad, raíz y aplicación. `config reconnect
reader:` abre el consentimiento. `verify` exige listado exacto
y SHA-256 de los bytes crypt. `refresh` exige un token nuevo.
Repetir una reconexión explícita y `verify` por rol.

Acreditar una lectura correcta por ambos antes de retirar
cualquier acceso. Revocar CLIENTE en **Administrar acceso**,
ejecutar `revoked client` y volver a ejecutar `verify master`.
Revocar entonces MASTER y ejecutar `revoked master`. Conservar
resultado y hora sin incluir credenciales, IDs públicos ni
URLs de descarga. Un 401, error OAuth, timeout o fallo de
conectividad deja la revocación inconclusa. Si falla la raíz
autorizada por rclone, registrar el rechazo saneado y probar
Graph por IDs manteniendo la misma ACL de lectura. El acceso
directo a «Mis archivos» que exige edición queda fuera del
piloto. [Accesos directos OneDrive](https://support.microsoft.com/en-gb/onedrive/add-shortcuts-to-shared-folders-in-onedrive).

## C10 · Un lector compartido y admisión de dispositivos

C10 sustituye para este piloto la preparación anterior de dos
identidades lectoras. Ubuntu sigue siendo el único escritor.
MASTER y CLIENTE pueden usar **una cuenta Microsoft lectora común**.
Si ya hay un perfil lector Gaming con acceso efectivo acreditado,
reutilizarlo. Si hace falta, desde Ubuntu, compartir solo
`Cloud-Gaming-C10` con esa única cuenta mediante **Personas
específicas → Puede ver** y consentir una vez el perfil Gaming
aislado usando el scope `Files.Read` y renovación OAuth. Fijar
unidad y raíz autorizadas. Mantener el wrapper crypt de la
biblioteca Gaming y las dos claves ya instaladas. El material
del fixture cifrado C07 pertenece al piloto histórico.

El Cloud actual descarga configuración multimedia por HTTPS,
autentica MQC2 y pasa el resultado por guardas de identidad,
layout y aplicación transaccional. En `rclone_token_sync.py`
y `rclone_two_mount_config_routes.py` las rutas existentes
pertenecen a multimedia. `rclone_two_mount_client_apply.py`
acepta solo los índices 0/1. `gaming_storage.prepare_account`
ya valida el slot 3 y sus claves separadas. Reutilizar la
recepción autenticada, la validación y la custodia privada,
con entrega Gaming separada bajo el canal autorizado existente.
El instalador de multimedia queda fuera del camino Gaming.
No se ha encontrado una ruta de entrega automática Gaming en
este checkout. Confirmar el punto de entrega privado y probar
la aplicación del slot 3 antes de declarar recepción automática.
La confidencialidad de MQC2 por sí sola no concede un permiso
lector ni decide la admisión del dispositivo. No publicar
el perfil escritor, la configuración privada ni claves en Git.

Preflight de seguridad del perfil lector: comprobar el permiso
efectivo en **Administrar acceso**, el scope real del token de
la sesión y el acceso crypt a la raíz fijada. El montaje
`--read-only` añade una defensa local. Renovar mediante el
mismo titular lector y la misma raíz, con la custodia del perfil
Gaming como referencia para redistribución autorizada. Acreditar
que una renovación en MASTER y la recepción o reconexión de
CLIENTE mantienen ambos accesos sin competencia con la
configuración escritora de Ubuntu. Si el backend restringe la
carpeta compartida, seguir el acceso por IDs de C08-D bajo la
ACL de lectura. [OneDrive en rclone](https://rclone.org/onedrive/#can-not-access-shared-with-me-files).

El addon de mantenimiento conserva la decisión por MAC eth0.
Cloud consume el estado autorizado del dispositivo desde su
canal de confianza, junto con el rol local. Antes de recibir
la configuración o admitir una sesión Gaming, exigir decisión
vigente y permitir solo el estado autorizado. Estado ausente,
caducado o bloqueado cierra la admisión. El punto de entrega de
ese estado debe confirmarse en la integración con mantenimiento.
Cloud no replica listas ni convierte la MAC en autorización
de Microsoft. Un veto de mantenimiento bloquea el uso
administrativo en el dispositivo. Para invalidar el acceso
OAuth compartido, usar los controles del proveedor y rotar el
perfil lector. Ese cambio puede afectar a todos sus dispositivos.

### C10 · Consentimiento único tras el readback

El original de 33.554.432 B ya fue acreditado en OneDrive.
Si no hay lector reutilizable, compartir **la carpeta existente**
`Cloud-Gaming-C10` con una sola cuenta mediante **Personas
específicas → Puede ver** y aceptar desde esa cuenta. Usar el ID
de la aplicación pública OneDrive de lectura. El preparador
obtiene unidad y carpeta sin imprimir sus IDs. El perfil se
guarda en el directorio privado `~/.local/state/masqelec-gaming/c10-reader`.
Conserva las claves crypt de Gaming y carece del token de Ubuntu.

```bash
cd /home/ubuntu/GitHub/cloud-lab/C05-C-C07-A/work
export PYTHONPATH=service.cloud.masqelec:.
read -r -p 'ID de la aplicación lectora: ' LAB_CLIENT_ID
python3 -B -m tools.gaming_c10_reader prepare --client-id "$LAB_CLIENT_ID"
rclone --config "$HOME/.local/state/masqelec-gaming/c10-reader/account3.conf" config reconnect gaming:
python3 -B -m tools.gaming_c10_reader verify --acl-confirmed
```

Ejecutar el último comando tras comprobar **Puede ver** en
OneDrive. La comprobación remota coteja el SHA-256 descifrado
y deja una atestación privada ligada al perfil exacto. Si el
lector ya está preparado, omitir `prepare`. Si la renovación
cambia el perfil, volver a atestiguar la configuración renovada
antes de distribuirla. Ningún token, secreto crypt ni URL
de descarga se registra.

### C10 · Recepción automática preparada

`gaming_slot3_delivery.py` reutiliza MQC2, la comprobación
`gaming_storage.prepare_account` y la escritura privada
transaccional. MASTER empaqueta el par lector atestiguado con
destino y revisión. El receptor consulta exclusivamente su
ruta lógica `gaming/config/slot3/<dispositivo>.mqc2` a través
del canal privado autorizado. Comprueba la admisión del addon
de mantenimiento antes de recibir y antes de guardar. La pareja
queda en un único sobre 0600 para aplicar en ventana autorizada.
El sobre se conserva como marca contra retrocesos. El receptor
queda deshabilitado por defecto y el ensayo no escribe en los
perfiles activos.

Queda por enlazar el proveedor real de admisión con el obtentor
privado del canal Cloud y su clave confidencial. La derivación
legacy del primer elemento de `authorized_keys` usa material
público y no se toma como clave confidencial de este perfil.
No publicar la ruta lógica ni sobres reales hasta confirmar
los controles del canal. El piloto físico es solo MASTER.

### C10-B · Identidad propietaria y autorización real

rclone 1.60.1-DEV en Ubuntu expone `--onedrive-access-scopes`.
El perfil escritor de Gaming utiliza los valores por defecto:
carece de aplicación personalizada y de scopes explícitos. El
valor por defecto de rclone incluye permisos de escritura.
La credencial escritora queda exclusivamente en Ubuntu.
[Opciones OAuth de rclone](https://rclone.org/onedrive/#onedrive-access-scopes).

Microsoft admite `Files.Read` delegado para cuentas Personal.
Por tanto una identidad propietaria puede conceder lectura por
medio de otra aplicación OAuth dedicada. La ACL de propietario
sigue permitiendo escritura cuando se usa otro grant. Además,
`Files.Read` alcanza los archivos del usuario y `root_folder_id`
limita la ruta de rclone, sin reducir el permiso del token.
El refresh token está ligado a la combinación usuario/aplicación
y puede pedir permisos que esa combinación ya tenga concedidos.
[Permisos Graph](https://learn.microsoft.com/en-us/graph/permissions-reference#filesread) ·
[Renovación OAuth de Microsoft](https://learn.microsoft.com/en-us/entra/identity-platform/refresh-tokens).

Para aceptar la identidad propietaria se necesita una aplicación
dedicada con un `client_id` distinto, sin grants de escritura,
consentimiento nuevo, evidencia del scope devuelto por Microsoft
al consentir y renovar, y lectura crypt acreditada. El texto
`access_scopes` de la configuración indica lo solicitado. La
verificación C10 del lector compartido no aporta esa evidencia
para el caso propietario. Mientras esas condiciones sigan
pendientes, el piloto utiliza una única cuenta lectora con ACL
**Puede ver**. El propietario puede elegir acreditar el grant
dedicado en Ubuntu antes de distribuirlo.

### C10-B · Canal y autorización de dispositivo

Auditoría del flujo actual: MASTER publica el sobre MQC2 tras
probar la credencial en copia y cotejar la generación. CLIENTE
detecta error OAuth, autentica la entrega y aplica el cambio
transaccional a su cuenta multimedia. Legacy y v2 usan rutas
distintas. Los planes locales exigen FUSE de solo lectura. La
clasificación MASTER en `device_utils.is_master_device()`
cruza MAC eth0 y nombre ZeroTier. Esa condición identifica rol
y no expresa la decisión de mantenimiento.

La ruta verificada de Cloud apunta a
`raw.githubusercontent.com/masQelec/cloud.masqelec`, repositorio
público comprobado mediante su metadata. La clave legacy de
MQC2 se deriva de la primera línea válida de `authorized_keys`,
material público. No se encontró un recuperador privado apto
para entregar la credencial del slot 3 ni el contrato efectivo
del addon de mantenimiento en los checkouts y repositorios
disponibles. No se concluye que estén ausentes en el dispositivo.

Para ligar el candidato C10 al canal autorizado, hace falta la
referencia al recuperador privado con autenticación y clave
confidencial, y el punto que publica la decisión vigente de
mantenimiento. `gaming_slot3_delivery.stage_reader` recibe esas
dos dependencias y verifica dispositivo, revisión, sobre,
identidad OneDrive y separación de multimedia. El rechazo
ocurre antes de recibir y de escribir el candidato si falta
una decisión válida. La lista negra sigue bajo el addon. Su
bloqueo restringe admisión local. La revocación del grant
Microsoft se administra por separado.
[Repositorio Cloud inspeccionado](https://github.com/masQelec/cloud.masqelec).
