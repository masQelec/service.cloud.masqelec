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
- confirm_gaming revalida el mismo READY y pasa a GAMING. EmuELEC confirma
  antes de parar Kodi y mantiene sus propios gates de grabaciones, cgroup,
  reproducción, firmware e integridad. READY solo acredita el gate Cloud.
- cancel libera un prepare sin confirmar. release y reconcile de una
  sesión confirmada requieren prueba local de que Kodi volvió y de que
  las unidades aprobadas de supervisor/runtime están inactivas. Si esa
  prueba es incierta, se conserva la exclusión. Nunca expira una sesión
  confirmada. reconcile no inicia ni detiene servicios.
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
