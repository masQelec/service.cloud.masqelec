# Traspaso para EmuELEC · Cloud Gaming v1

Contrato **v1**, commit **2ebff0c03f72b4db86480283e52c54ee202aa9da**.
Implementación **d8f9273039597c76dc73160ca0a3f8724056dd71**.
Artefacto **2.3.36.2-lab C03-R**, identificado por el manifiesto del
laboratorio. Los commits están en el worktree Cloud local. Sin push.

Transporte local: desde el directorio del addon Cloud **verificado**,
ejecutar `/usr/bin/python3 -B -m lib.gaming`. Mandar un objeto JSON UTF-8
por stdin hasta EOF y leer exactamente un objeto por stdout. Aplicar plazo
al cliente. El controlador se ejecuta como UID 0 en el supervisor autorizado;
los datos de sesión viven bajo un directorio 0700 con archivos 0600. No hay
API de red. El UUID es identidad de sesión, no credencial ni sustituto de
la autorización local. No importar módulos Python de Cloud en EmuELEC.

- Operaciones: `capabilities`, `status`, `prepare_gaming`, `confirm_gaming`,
  `cancel`, `release`, `reconcile`.
- Modos: `NORMAL`, `DRAINING`, `GAMING`. Resultados de decisión:
  `READY`, `BLOCKED`, `DRAINING`, `CONFIRMED`, `CANCELLED`,
  `RELEASED`, `OK` y `ERROR`. Código de proceso 0 no implica READY.
- Tratar `ADMISSION_BUSY`, `FUSE_CHILD_STILL_ACTIVE` y `DRAIN_DEADLINE`
  como bloqueo. `SESSION_OWNED`, `SESSION_RETIRED`, `BOOT_MISMATCH`,
  `KODI_INSTANCE_UNVERIFIED`, `RECOVERY_UNVERIFIED` y
  `RETIREMENT_PENDING` requieren conservar la barrera y reconciliar
  cuando proceda. Una respuesta malformada, versión desconocida o
  pérdida de IPC exige abortar el avance. CLOUD devuelve
  `CLOUD_RESOURCE_UNVERIFIED` hasta disponer de verificador autorizado.

[Esquema de petición](request.schema.json) ·
[Esquema de respuesta](response.schema.json) ·
[Fixtures](fixtures/) · [Contrato](README.md).

Ejemplo del fixture LOCAL, con UUID de ejemplo para boot y sesión:

```json
{"version":1,"operation":"prepare_gaming","boot_id":"aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa","session_id":"bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb","source":"LOCAL","resources":[]}
```

```json
{"version":1,"boot_id":"aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa","session_id":"bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb","mode":"DRAINING","result":"READY","blockers":[]}
```

Leer el boot real y crear un UUID nuevo por sesión. Para LOCAL y USB
eliminar del gate **solo** el requisito de los dos FUSE. Mantener el
preflight PVR, reproducción, firmware, aislamiento y recuperación.
Para CLOUD exigir que Cloud valide los recursos del juego requerido.

1. PREPARE, verificar READY de la misma sesión/boot. Antes de confirmar,
   armar un recuperador externo y persistir la intención del supervisor.
2. CONFIRM, exigir CONFIRMED de la misma sesión/boot. STOP KODI solo si
   el resto de gates permanece en verde. Conservar la pausa durante GAMING.
3. RESTORE, serializar la salida del juego, cerrar sus cgroups y esperar
   una **nueva instancia de Kodi**. RELEASE; comprobar la confirmación
   antes de retirar el recuperador.
4. Si se aborta antes de CONFIRM, CANCEL. Si CONFIRM pudo quedar escrito
   aunque se perdiera la respuesta, consultar estado y usar la recuperación
   del supervisor, seguida de RECONCILE. La misma instancia de Kodi no
   acredita un retorno; si se abortó tras confirmar y antes de detener
   Kodi, mantener la barrera hasta que el recuperador pueda acreditar su
   vuelta mediante una nueva instancia autorizada. No manipular los flocks.

Reutilizar los diez fixtures, la evidencia LAB de contención y del hijo
FUSE simulado, y el ensayo de caída del controlador con estado persistido.
Probar en el consumidor errores de IPC/boot/UUID, respuesta perdida tras
CONFIRM, ausencia de nueva instancia tras RESTORE, integración con
recuperador y secuencia PVR, y LOCAL/USB con cero FUSE. El caso real NG
y el dispositivo NE siguen pendientes. El incidente físico R12 no se
atribuye a un trabajador concreto.
