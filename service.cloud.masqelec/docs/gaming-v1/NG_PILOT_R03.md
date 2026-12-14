# Piloto NG C03-R · procedimiento pendiente de autorización

No ejecutar durante C03-R. Preparación de una única ventana futura con
Carlos, responsable del TVH y operador presente. ZIP local
2.3.36.2-lab C03-R y SHA-256 en el manifiesto del laboratorio. El
consumidor v1 integrado y verificado es requisito para abrir la ventana.

## Preflight y reversión

1. Confirmar destino SSH por su clave conocida. Registrar boot ID, build,
   versión de systemd, arquitectura y copias efectivas de Cloud/EmuELEC.
   Verificar unidades/cgroups, controlador UID 0 y espacio. Mantener
   acceso local y temporizador de contingencia. Si el overlay no puede
   instalarse por una vía soportada, abortar.
2. Verificar SHA-256 del candidato y del paquete de rollback. Identificar
   qué copia ejecuta Kodi antes de intervenir. Respaldar únicamente esa
   copia de addon y estado imprescindible de su actualización. Mantener
   perfiles, OAuth, cachés y montajes; no restaurar credenciales antiguas
   indiscriminadamente. Si el addon de fábrica es inmutable, el rollback
   retira por la vía autorizada el overlay creado para la prueba.
3. Anotar estado de Kodi, BlueZ, SSH, Tvheadend, suscripciones, grabaciones
   en curso/próximas, montajes y Cloud. Una grabación incompatible,
   actividad administrativa, incertidumbre de cgroups/servicios o sesión
   anterior sin reconciliar impide avanzar. Acreditar el recuperador
   externo antes de instalar. No usar deshabilitación forzada de Cloud,
   editar manifiesto de firmware, matar rclone ni desmontar almacenamiento.
4. Instalar el ZIP reversible desde la vía soportada. Verificar versión
   efectiva y SHA del código desplegado sin abrir el juego. Ejecutar
   capacidades y el preflight del supervisor del consumidor. Validar
   identidad, dispositivos y aislamiento usando las evidencias existentes
   mientras sigan aplicables.

## Una ventana, con dos estados de conectividad

- **Offline y cero FUSE.** Usar una arranque o entorno NG de laboratorio
  donde los montajes estén ausentes de manera natural, antes de la ventana.
  Si existen montajes persistentes, no desmontarlos para fabricar el caso:
  posponer esa subprueba. Cortar solo salida a Internet del piloto en una
  red controlada, conservando LAN/SSH y TVH. Registrar vía mountinfo cero
  FUSE rclone, ruta y estado remoto sin leer directorios de OneDrive.
- Preparar LOCAL con una ROM autorizada y cero recursos. Exigir READY
  de la sesión y boot correctos; comprobar que no arrancaron sondas
  evitables. Armar recuperador independiente, registrar intención,
  confirmar, cerrar Kodi limpiamente y ejecutar el juego. Si el mando,
  PVR o el cierre fallan, abortar; priorizar Kodi. En caso de FUSE bloqueado
  registrar respuesta, PID, edad y estado; no forzar exit ni reapertura.
- Probar que Tvheadend sigue operativo y que no cambió su proceso durante
  la sesión. La continuidad de una grabación solo se acredita si existe
  una grabación de prueba autorizada y compatible con el preflight.
  Conservar grabaciones en curso y verificar que no queden huérfanos.
- Volver a Kodi, exigir nueva InvocationID y cgroups de juego vacíos,
  liberar sesión, y comprobar que el recuperador queda desarmado.
- **Reconexión** en la misma ventana tras volver a Kodi. Restablecer
  únicamente la salida del piloto y observar reconciliación automática
  sin reiniciar Kodi ni duplicar escrituras/sondas. Registrar latencia,
  errores, monturas observadas y hash/IDs de procesos, sin tokens o URLs
  privadas. Una topología presente no prueba salud remota de FUSE.

## Recuperador y rollback

El supervisor debe persistir boot/sesión antes de CONFIRM. Un
recuperador de otra unidad conserva la exclusión si el controlador
muere, reestablece Kodi y llama RECONCILE solo con juego detenido.
Si quedó GAMING con la instancia de Kodi previa, el caso exige
recuperación autorizada que produzca una nueva instancia y conserve
PVR. No borrar la sesión o flocks. Si no puede acreditarse recuperación,
mantener gates cerrados y conservar evidencia.

Rollback de código únicamente con Kodi restaurado, sesión Cloud
liberada, sin operaciones de actualización y con TVH seguro. Restaurar
la copia de addon respaldada o retirar el overlay propio para volver a
la copia efectiva previa. Validar versión, manifest, Cloud, Tvheadend,
BlueZ, SSH, montajes y boot ID. Si la actualización dejó una transacción
de datos activa, parar el procedimiento y reconciliarla conforme a su
journal antes de cambiar de versión. Las comprobaciones de una ventana
fallida no autorizan reintentos automáticos.
