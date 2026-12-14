# Cloud Gaming v1 — contrato local experimental

Cloud es propietario de admisión, almacenamiento remoto y OAuth.
EmuELEC conserva el supervisor, el preflight de Kodi y PVR, y la
recuperación independiente. El transporte v1 es un comando local Cloud
con JSON por stdin/stdout, ejecutado por el controlador root ya autorizado.
La frontera de autenticación es UID 0 y directorio privado 0700 con archivos
0600. No hay listener de red, credenciales en argumentos ni autorización
de usuarios ordinarios. Un proceso root malicioso está fuera de esta frontera.

- Entrada y salida versionadas según los dos esquemas. UUID canónico de
  sesión y boot ID, sin reutilizar IDs. Una sesión por dispositivo.
- capabilities enumera la versión y los tipos aceptados. status toma
  una instantánea del modo y del resultado de sesión.
- prepare_gaming registra la sesión y cierra admisión atómicamente.
  LOCAL y USB no dependen de Internet, OAuth o FUSE. CLOUD exige declarar
  recursos; mientras no exista un verificador autorizado se responde
  CLOUD_RESOURCE_UNVERIFIED por los recursos requeridos y no se abre sesión.
- confirm_gaming revalida el mismo READY, captura la instancia viva de
  Kodi y pasa a GAMING. EmuELEC confirma antes de parar Kodi y mantiene
  sus gates de grabaciones, cgroup, reproducción, firmware e integridad.
  READY solo acredita el gate Cloud. KODI_INSTANCE_UNVERIFIED obliga a
  permanecer en Kodi.
- cancel libera un prepare sin confirmar. Después de confirmar, release
  y reconcile requieren que systemd muestre una instancia nueva de Kodi
  con MainPID estable, proceso kodi.bin dentro de su cgroup, y las dos
  unidades de juego soportadas sin procesos ni trabajos en curso. Son
  kodi.service, masqelec-retro-supervisor.service y
  masqelec-retro-frontend.service bajo system.slice. RECOVERY_UNVERIFIED
  conserva la exclusión si Kodi es la misma instancia, hay actividad,
  no se puede probar su vuelta o una sesión histórica carece de identidad.
  No expira una sesión confirmada. reconcile verifica estado; no inicia
  ni detiene servicios. El supervisor serializa el arranque y el retorno.
  [Identidad de ejecución systemd](https://www.freedesktop.org/software/systemd/man/latest/systemd.exec.html).
- NORMAL/DRAINING/GAMING son modos; DRAINING/READY/BLOCKED son respuestas
  a una sesión. El objetivo de 15 s se mide desde prepare. Al superarlo
  con trabajo pendiente se devuelve BLOCKED; una inspección posterior
  solo devuelve READY si el trabajo terminó de verdad.
- La solicitud vive en un único documento atómico privado en /run, junto a
  los flocks que usa Cloud. Sobrevive a salir/reiniciar Kodi; tras un boot
  nuevo se rechazan solicitudes del anterior. El controlador y la
  recuperación pueden funcionar con Kodi parado. El piloto v0 sigue
  siendo un protocolo distinto y no puede operar sobre una sesión v1.
- Montajes gestionados por PID 1, Tvheadend, SSH y BlueZ se conservan.
  El gate aplaza los callbacks de mutación, transferencia y mantenimiento
  de Cloud y contabiliza leases existentes, hijos y operaciones críticas
  observadas. Lecturas locales ligeras del controlador quedan disponibles.
- El consumidor actual exige dos FUSE. Debe aplicar ese requisito solo
  donde corresponda a recursos remotos y exigir READY de su sesión.
  No debe importar módulos Python privados Cloud. Compatibilidad física
  NG/NE y prueba mutua siguen pendientes.

Integración propuesta: ejecutar desde el directorio del addon
`python3 -B -m lib.gaming`, con un documento conforme al esquema
por stdin. Un error de proceso, respuesta inválida, versión desconocida
o falta de estado verificable requiere fallo seguro.

Status puede incluir una observación opcional del almacenamiento. Enlace
físico, ruta IP, Internet al origen de configuración, DNS, HTTPS de
configuración, OneDrive, OAuth, presencia y salud son dimensiones distintas.
La ausencia o caducidad de observaciones devuelve UNKNOWN donde proceda.
PRESENT solo acredita topología en mountinfo y conserva salud UNVERIFIED.
Una observación aislada de OAuth nunca autoriza la fuente CLOUD.

La admisión de una sonda FUSE de observación requiere ruta y ausencia
de señal explícita de enlace físico caído. Esto no prueba salud remota.
Un descendiente ya admitido conserva el flock hasta salir. Tras 15 s,
si el hijo sigue bloqueado, BLOCKED con FUSE_CHILD_STILL_ACTIVE conserva
la sesión y muestra su PID y estado de cancelación. Cancelar permite
desistir mientras Kodi sigue activo, sin abrir la puerta a otro juego
que todavía encuentre el mismo lease.

La revisión C03-R conserva el formato y las operaciones v1. Añade
rechazo de claves JSON duplicadas, las razones KODI_INSTANCE_UNVERIFIED
y RETIREMENT_PENDING, y endurece la prueba de recuperación. Si el
controlador muere a mitad de retirar una sesión, solo cancel/release/
reconcile apropiados pueden completar esa retirada. Los clientes
deben tratar razones desconocidas o ausencia de una respuesta válida
como fallo seguro.
