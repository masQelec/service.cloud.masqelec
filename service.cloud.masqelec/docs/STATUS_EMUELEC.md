# Estado de coordinación Cloud / EmuELEC

Actualizado: 2026-12-14.
Estado: DOCUMENTACIÓN INICIAL / IMPLEMENTACIÓN PENDIENTE.

- Base Cloud: rama 21, addon 2.3.36.
- Rama: feature/emuelec-coordination.
- Contrato canónico: [EMUELEC_COORDINATION.md](EMUELEC_COORDINATION.md).
- Commit inicial del contrato: 36610e17f014cb4854295989c1cde38d0e35aaab.
- Versión de protocolo: v0 BORRADOR. Sin API implementada ni fixtures publicados.
- Commit de implementación: pendiente.
- Capacidades acreditadas del nuevo contrato: ninguna.
- Tests LAB/FÍSICO del nuevo contrato: no ejecutados.
- Bloqueo: último DRAINING sin causa identificada; arranque sin Internet por confirmar.
- Próximo: C01 inventario y diagnóstico, C02 offline y C03 pausa selectiva acotada; luego extracción progresiva del daemon.
- Consumidor: https://github.com/masQelec/EmuELEC-Addon/blob/docs/continuity-2026-12-14/docs/CONTINUITY_2026-12-14.md
- No hay autorización implícita de despliegue o publicación de release.

Actualizar al cerrar cada fase: fecha, commit exacto del contrato y de implementación, versión compatible, estado de fixtures, pruebas y evidencia, bloqueos, rollback, próximo paso y requisitos del consumidor. No incluir secretos ni logs privados. Coordinar piloto físico exclusivo y registrar ambos SHA. Los avances de laboratorio no equivalen a integración física.
