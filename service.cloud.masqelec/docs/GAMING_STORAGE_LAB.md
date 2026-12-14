# C05-C / C07-A · Cuenta Gaming y cifrado

## Cuenta opcional

OneDrive Personal respondió a `rclone about` con 5 368 709 120 bytes
totales y 0 usados. Se utilizó una copia temporal privada del perfil
autenticado. La capacidad se toma de la respuesta del proveedor. El original
permanece intacto. Los 5 TB quedan reservados para una futura migración.

| Elemento | Ruta o nombre |
|---|---|
| OAuth y definición del wrapper | `/storage/.config/rclone/isolated-mounts/account3.conf` |
| Claves crypt, sin token | `/storage/.config/rclone/isolated-mounts/account3.crypt.conf` |
| OneDrive | `gaming:` |
| Origen en modo cifrado | `gaming_crypt:` |
| FUSE opcional | `/storage/.mnt/cloud/3` |
| Unidad candidata cifrada | `masqelec_rclone_gaming@crypt.service` |

La validación local ampliada admite los dos Drive y dos OneDrive
multimedia más un OneDrive Personal opcional. Rechaza identidades
OneDrive duplicadas, dependencias cruzadas y remotos adicionales sin
identificar. Los formatos MQC2 publicados, la vista habitual de
publicación y los índices CLIENT permanecen en dos cuentas. Una vista
de laboratorio expandida puede filtrarse de nuevo a la vista multimedia.
El fallo de Gaming no interviene en la salud de los dos montajes o
cuatro binds multimedia.

## Contenido cifrado y rutas legibles

La stanza del wrapper en `account3.conf` contiene solo:

```ini
[gaming_crypt]
type = crypt
remote = gaming:
filename_encryption = off
directory_name_encryption = false
```

Las dos claves independientes se conservan en un segundo archivo 0600.
Solo se materializan en el entorno del rclone del montaje crypt. El
argumento de montaje es `gaming_crypt:` y el FUSE es de solo lectura.
El token sigue teniendo su propio destino de actualización. El modo
plano exige una selección explícita y un perfil sin wrapper. Un perfil
cifrado incompleto falla al arrancar. Cambiar el modo con contenido
existente exige migrarlo.

El candidato Ubuntu está en `~/.config/rclone/gaming-lab/c07-a-crypt-candidate/`.
Tiene un `account3.conf` preparado desde la autenticación existente y
un `account3.crypt.conf` con dos secretos nuevos generados localmente.
Ambos son 0600 dentro de un directorio 0700. Los archivos permanecen
fuera del repositorio y de la evidencia. No se usó la configuración de
la cuenta de 5 TB.

No estaban disponibles los dos `accountN.conf` multimedia reales en
las rutas de configuración local ni en las copias de laboratorio
revisadas. Los [antecedentes de arquitectura](../../docs/ARCHITECTURE_AND_MODES.md)
acreditan `filename_encryption=off`. `directory_name_encryption=false`
aplica el requisito del operador. El cotejo directo y la comprobación
de identidades reales quedan en el preflight MASTER. Las pruebas
verificaron la independencia con perfiles sintéticos.

La prueba local de rclone cifró un archivo propio, mantuvo su directorio
y nombre lógico, recuperó el mismo SHA-256 y rechazó un bloque alterado.
El backend puede añadir el sufijo propio de crypt a un nombre legible.
Catálogos, manifiestos y claves de caché operan sobre la ruta lógica y el
SHA-256 del contenido descifrado. En NG/NE quedan por medir CPU,
temperatura, caudal y latencia de lectura con y sin crypt sobre el mismo
conjunto autorizado.

Custodiar las claves originales y su sal por separado de OAuth, dentro
de un respaldo cifrado con acceso administrativo y una copia de
recuperación independiente. Verificar la restauración contra un archivo
conocido antes de introducir contenido. El formato `obscure` de rclone
protege contra visualización casual. La seguridad del archivo depende
de permisos, custodia y cifrado del respaldo. Perder las claves impide
recuperar contenido cifrado con ellas.

## Propiedad y recuperación

| Trabajador | Propietario en esta entrega | Traspaso previsto |
|---|---|---|
| Observación y planificación headless | Daemon C05-B | Reutilizar planificador y selector C05-B |
| Sondeo Gaming, cuota y arranque | Daemon con adaptador sintético C05-C | Alta explícita de un adaptador MASTER tras verificar la unidad y el arranque supervisado |
| Renovación OAuth Gaming durante el montaje | Proceso rclone en el diseño candidato | Mantener el lock nativo del slot durante toda su vida |
| Recuperación de montajes multimedia, OAuth y transferencias reales | Kodi/Cloud | Migrar individualmente con guardas de journal, fence, lease y prueba de ausencia de escritor nativo |
| Sesiones y recursos declarados por EmuELEC | Controlador v1 | Mantener el contrato y preparar la verificación de recursos |

El adaptador aislado solo actúa en NORMAL, con Gaming habilitado y rol
MASTER acreditado. La ruta offline conserva el pendiente. Se reutilizan
backoff, jitter y Retry-After de storage. La puerta requiere owner
daemon vivo, admisión v1 y fence exclusivo. El sondeo de cuota toma el
lock de cuenta que hereda el proceso nativo. Si un montaje está presente,
inicia, está degradado o es inconcluso, la rutina conserva su estado y
evita tocarlo. La observación por mountinfo exige el origen esperado y
solo lectura. Por sí sola no prueba acceso a objetos remotos. La cuota
persistida es la última medición disponible.

La fábrica de recuperación está conectada al ciclo daemon solo como
inyección de laboratorio. No se registra un adaptador real en el CLI
ni se transfiere un escritor multimedia. Antes de activar la unidad
hay que demostrar el soporte de Type=notify en el rclone del dispositivo.
El adaptador real deberá mantener el lease de inicio hasta confirmar el
montaje o la salida del proceso, incluso si cae el controlador.
La unidad solo se verificó estáticamente en Ubuntu.

## Instalación MASTER futura y rollback

1. Confirmar rol MASTER, autorizaciones, modo daemon y ausencia de
   sesiones o leases incompatibles. Validar `account1.conf` y
   `account2.conf` mostrando únicamente veredictos de identidad y
   opciones crypt públicas. Confirmar directorio vacío y readiness del
   rclone objetivo.
2. Cotejar el candidato contra los dos perfiles multimedia actuales.
   Preparar una copia privada si existe una configuración anterior
   del slot 3. Transferir únicamente sus dos archivos mediante staging
   0600. Instalar sin sobreescribir un escritor en ejecución y sin tocar
   `rclone.conf` general, MQC2 ni los cuatro binds.
3. Activar tras acreditar arranque supervisado. Probar offline,
   recuperación, cuota y lectura de contenido propio. Mantener el
   montaje vivo mientras exista una sesión que utiliza sus recursos.
4. Si hay que revertir, liberar primero los consumidores y confirmar
   que se detuvo solo la unidad del slot 3. Restablecer únicamente
   sus archivos privados. Conservar configuración anterior, journals,
   tokens y claves hasta confirmar que los datos siguen recuperables.

Para incorporar los 5 TB, preparar una identidad nueva y un corte
explícito. Copiar mediante rutas lógicas crypt, verificar hashes y
capacidad real antes del cambio. Conservar el origen hasta validar el
destino. El cambio de drive ID queda fuera de una renovación ordinaria.

## Acceso CLIENT y reserva de interfaces

MASTER conserva OAuth y las claves de Gaming. MQC2 legacy/v2 sigue
limitado a multimedia. El diseño CLIENT usa identidad de dispositivo y
entrega autorizada de objetos de solo lectura mediante un servicio Cloud
que opere las credenciales y descifre cuando corresponda. El despliegue
del servicio y su API queda pendiente.

| Interfaz prevista | Contrato |
|---|---|
| Catálogo local | ID estable, generación y ruta lógica. Navegación sin I/O a OneDrive. |
| Manifiesto | Autenticidad, longitud y SHA-256 lógico por objeto y dependencia. ID de dataset ajeno a la capacidad. |
| Caché bajo demanda | Descarga a temporal, verificación y activación atómica de los objetos completos. |
| Pin de sesión | Retención de los objetos verificados por boot y sesión hasta RELEASE acreditado. |
| Verificador Cloud | Resolver IDs de v1 contra el manifiesto activo y acreditar disponibilidad. Hasta entonces, `CLOUD_RESOURCE_UNVERIFIED`. |

Evidencias locales en `/home/ubuntu/GitHub/cloud-lab/C05-C-C07-A/evidence`.
