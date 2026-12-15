# Desarrollo de Cloud masQelec

- Agrupar tareas por dominio. Usar búsquedas dirigidas, git diff incremental
  y evidencias vigentes. Evaluar primero lo afectado por el cambio.
- Registrar revisión, dependencias, configuración y entorno de cada PASS.
  Reutilizar artefactos por hash y resultados equivalentes. Reservar la batería
  completa para consolidaciones, incertidumbre transversal y entregas.
- Resolver cuestiones rutinarias autorizadas y escalar únicamente cambios
  de alcance, riesgos críticos o autorizaciones faltantes. Razonamiento
  bajo para inventario/Git, medio para implementación ordinaria, alto para
  causas raíz, concurrencia, seguridad y transacciones. Usar el modelo
  de menor coste adecuado cuando esté disponible, sin agentes redundantes.
- Mantener evidencias detalladas depuradas en laboratorio y resúmenes
  compactos. Preservar seguridad, integridad, pruebas necesarias y WIP.
- Cloud mantiene STATUS_EMUELEC.md y el contrato fuente de verdad.
  EmuELEC consume especificaciones, esquemas y fixtures versionados.
  No duplicar pruebas/documentación ni ejecutar dos ventanas físicas
  simultáneas. Coordinar cambios y despliegues con una única autoridad.

## Sincronización con GitHub

- Después de cada hito validado, hacer commit y push a su rama de desarrollo
  Cloud. No acumular fases de desarrollo únicamente en local.
- Mantener sincronizados el código, la documentación, el contrato y
  STATUS_EMUELEC.md cuando el hito los afecte.
- Revisar los commits salientes para excluir credenciales, tokens y datos
  sensibles. Usar solo pushes por avance rápido, sin force-push. Después
  del push, verificar que el HEAD local coincide con la referencia remota.
- La autorización permanente cubre los avances acreditados en ramas de
  desarrollo Cloud. Las releases de producción y la integración en ramas
  estables requieren autorización explícita.

El contrato Cloud/EmuELEC se mantiene exclusivamente en la rama de
coordinación. Preservar WIP y no cambiar ni desplegar la rama 21, firmware,
Tvheadend ni EmuELEC desde esta integración. Las ventanas físicas requieren
autorización explícita.
