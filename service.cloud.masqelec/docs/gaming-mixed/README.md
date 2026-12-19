# Extensión candidata gaming-mixed/1

Cloud ofrece una extensión optativa al supervisor privilegiado de EmuELEC.
La propuesta de integración se coordina en #8. Los mensajes, el esquema y
la negociación de fuentes de Gaming v1 conservan su formato.

## Arranque y catálogo

1. Consultar `capabilities` en la CLI separada de Cloud
   `/usr/bin/python3 -B -m lib.gaming_mixed` desde el addon validado.
   Solo usar la extensión si anuncia `gaming-mixed/1`. Requiere NG,
   perfil Cloud privado, clave R47 fijada y marcador privado
   `mixed-enable.json` con `{"boot":"UUID","version":"gaming-mixed/1"}`.
   Las dependencias C12 deben estar disponibles en el entorno limpio.
2. Usar Gaming v1 para la interfaz, inclusive con USB offline. Preparar
   con `source=USB` o `LOCAL`, según la política del supervisor. Traducir
   los resultados reales de `prepare_gaming` y `status` a la pantalla de
   carga. Por ejemplo, `DRAINING/ACTIVE_LEASE` es espera,
   `BLOCKED/CRITICAL_WORK` es una operación protegida y
   `BLOCKED/DRAIN_DEADLINE` exige recuperación o cancelación. Solo
   `READY` permite intentar `confirm_gaming`. Mantener las comprobaciones
   de Kodi, grabaciones, recuperación y cgroups en el supervisor.
3. Tras `CONFIRMED`, antes de abrir EmulationStation, llamar a `open`
   con boot y sesión de esta interfaz. La respuesta aporta biblioteca,
   generación, vigencia (reloj monotónico del boot, segundos), digest
   SHA256 y plataformas. El digest cubre el JSON canónico C12
   `{library,generation,platforms}`. El supervisor entrega la vista
   al frontend como datos de solo lectura y combina USB y Cloud por
   plataforma. La clave personal de Cloud usa biblioteca, plataforma e
   ID estable, separados de los IDs USB. El frontend no recibe rutas ROM,
   token OAuth ni el controlador privilegiado.
4. `view` repite la vista fijada. MASTER sincroniza la rama de
   laboratorio en el mantenimiento periódico existente, usando el
   lector C12 y el mismo catálogo local. La sincronización se
   aplaza durante el drenaje, Gaming u offline. Una activación firmada
   posterior se ofrece al abrir otra interfaz. El catálogo no se consulta por red
   mientras se navega. Cada imagen se recupera mediante `image`, con
   plataforma, ID y SHA256 de esa vista. Cloud comprueba tipo estático,
   longitud y SHA256 en su caché C12 y devuelve los bytes en base64.
   EmuELEC puede materializar la vista de sesión como archivos RO
   efímeros para el frontend.
5. La vista separa el estado general de almacenamiento
   (`OFFLINE`, `MOUNT_UNAVAILABLE`, `UNVERIFIED`) del estado de cada
   descriptor. `UNVERIFIED` significa que existe una estrategia candidata
   y aún no hay prueba de lectura. Solo `PREPARED` confirma disponibilidad
   del juego para la reserva actual. Offline se conserva la navegación,
   y un objeto íntegro ya presente en caché puede prepararse.

## Reserva del juego

El supervisor genera otro UUID para cada selección. `prepare` recibe
biblioteca, generación, plataforma e ID estable junto con boot, sesión
y reserva. Cloud resuelve el cierre firmado. Un catálogo actualizado
puede cambiar metadatos durante la sesión, pero retirar el juego o
cambiar su cierre invalida la autorización de la vista anterior.

- `PREPARING` se consulta con `status` mientras corre `prepare`.
  La preparación espera al verificador existente, con un único turno y
  un presupuesto de 64 MiB. `PREPARED` identifica la reserva íntegra y
  caduca a los 120 s. `EXPIRED` y `CANCELLED` son estados distintos.
  El supervisor cancela automáticamente al abandonar antes de la
  entrega. Si el proceso preparador aún posee el lock, Cloud registra
  la solicitud y devuelve `CANCELLING` hasta que salga. Un acceso FUSE
  atascado conserva el lock y la protección. Una reserva preparada caducada también se
  retira al preparar el siguiente juego.
- `handoff` entrega la ruta del objeto regular privado tras revalidar
  selección, identidad y vigencia. Devuelve `OFFERED` una sola vez. El
  supervisor debe construir un bind RO estrictamente para ese archivo,
  revalidar montaje, tamaño y SHA256 en el consumidor, y asociar la unidad
  dedicada `masqelec-retro-game.service` a la reserva mediante `attach`.
  `attach` acredita un nuevo InvocationID activo y devuelve
  `RUNNING`. El supervisor serializa oferta, arranque y cierre de la
  unidad, y deshabilita nuevas órdenes de arranque antes de liberar.
- `release` exige que la unidad y su cgroup hayan cerrado, y devuelve
  `RELEASED`. Cancelación previa y liberación son idempotentes. Si hay
  incertidumbre tras la oferta, el recuperador externo usa
  `reconcile` cuando ya constató una nueva instancia de Kodi, ausencia
  de los cgroups de interfaz y juego y fin de la unidad. La reserva se
  conserva hasta obtener esa prueba.
- Después de liberar un juego se conserva la interfaz en `GAMING`.
  Puede elegir USB o pedir otra reserva Cloud. El cierre global se
  ejecuta con el Gaming v1 existente, después de retirar la reserva
  individual, con Kodi recuperado y los cgroups cerrados.

Este primer consumidor autoriza ROMs de un archivo con estrategia
firmada `LOCAL_PREPARATION`. La estrategia firmada `REMOTE_READ`
permanece visible para recursos grandes. Se devuelve
`PROJECTION_UNAVAILABLE` hasta integrar una entrega de rangos
autenticados que el emulador pueda consumir. Otros cierres locales
requieren acordar el montaje mínimo de ROM, BIOS y discos. Ports queda
fuera de esta vista.

## Ausencia y fallo

Con Gaming v1 operativo, USB continúa aunque el catálogo o la extensión
estén ausentes, fuera de vigencia, dañados u offline. Una instalación
Cloud existente con controlador ausente, silencioso o inválido da
`CONTROLLER_UNVERIFIED` y conserva un posible cierre pendiente. El
fallback sin instalación Cloud exige al supervisor acreditar por una
vía independiente la ausencia del addon y de sus servicios efectivos,
sin reserva, pausa ni operación Cloud activa. Un error de la CLI solo
no acredita esa ausencia. Se entregan casos de ambos estados para
integrar en el preflight de EmuELEC.

[Fixtures de coordinación](fixtures.json)
