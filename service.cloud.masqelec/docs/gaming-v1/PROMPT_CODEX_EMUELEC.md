# Prompt breve para Codex EmuELEC

Implementa el consumidor Cloud Gaming v1 a partir del contrato
2ebff0c03f72b4db86480283e52c54ee202aa9da y la implementación LAB
d8f9273039597c76dc73160ca0a3f8724056dd71. Lee EMUELEC_HANDOFF.md,
los esquemas y los fixtures del worktree Cloud autorizado por esos SHA.
Usa la CLI local de Cloud desde la unidad privilegiada verificada,
sin importar sus módulos, recrear sus locks ni acceder a sus credenciales.
Para LOCAL/USB sustituye solo el gate de dos FUSE, conserva PVR,
firmware, integridad, cgroups y recuperador independiente. Exige
READY y CONFIRMED de la misma sesión/boot. Persiste la intención antes
de CONFIRM, verifica nueva instancia de Kodi y ausencia de runtime
antes de RELEASE o RECONCILE. Si falla IPC, consulta estado sin repetir
STOP ni recrear la sesión. CLOUD_RESOURCE_UNVERIFIED sigue bloqueado.
Prueba con los fixtures, pérdida de respuesta tras CONFIRM, caída de
supervisor y juegos locales/USB sin montajes. No despliegues ni ejecutes
pruebas físicas sin autorización; no publiques cambios aún.
