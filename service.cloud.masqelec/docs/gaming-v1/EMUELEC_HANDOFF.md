# Traspaso para Codex EmuELEC

Cloud Gaming v1. Commit de contrato e9b1a1c7e90c56c1dfdd2dcf87c9eb96ec62664e;
implementación 2f1878af323565b6576bf98af3c3f1993fe39ddf. Disponibles en el
worktree Cloud local; sin push.

- CLI autenticada local en Cloud con JSON por stdin/stdout.
  Campos de petición: version, operation, boot_id y session_id salvo
  capabilities; prepare añade source LOCAL/USB/CLOUD y resources.
  Respuesta: mode, result, boot_id, session_id y motivo/bloqueadores
  cuando corresponda. status incluye observaciones de almacenamiento.
- Operaciones: capabilities, status, prepare_gaming, confirm_gaming,
  cancel, release y reconcile. Tras READY para la misma sesión/boot,
  confirmar antes de parar Kodi y mantener la exclusión hasta restaurarlo.
  No interpretar un timeout como READY.
- La puerta actual de dos FUSE debe distinguir LOCAL/USB de CLOUD.
  Para LOCAL/USB, cero montajes queda permitido por Cloud cuando no
  hay trabajo incompatible. Mantener verificación de PVR, firmware,
  aislamiento, identidad, cgroups, recuperador y actividad Kodi.
- Para CLOUD se recibe CLOUD_RESOURCE_UNVERIFIED con recursos requeridos
  hasta contar con proveedor autorizado. El v0 del piloto no es
  interoperable con las sesiones v1. No importar módulos Python de Cloud
  en el consumidor.
- Usar los dos esquemas y los fixtures del directorio gaming-v1.
  Reutilizar fixtures para probar READY, bloqueo por recurso, confirmación
  y reconciliación. Admisión concurrente, timeout FUSE, reinicio de Kodi
  simulado y autenticación ya tienen controles de laboratorio Cloud.
  Falta validación coordinada con el supervisor real y el firmware NG/NE.
