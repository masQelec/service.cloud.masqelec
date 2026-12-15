# C15-B1 — Puente candidato de preparación remota

Base d6493fb27e4b1f7057e3b9c76f68e8cfe53a0bdc, 37 pruebas PASS
comunicadas en Ubuntu. C15-A (consumo real GitHub) se valida por separado.

Se amplía el adaptador de rangos del dueño C05-B con prepare_v1.
No se modifica el transporte publicado Gaming v1. El método es interno,
sin CLI, listener ni activación automática. Reutiliza el catálogo firmado,
el verificador de rangos C08/C09 y la validación de solicitudes v1.

- El solicitante declara boot y sesión UUID, generación exacta, sistema,
  juego y lista v1 de recursos (1..16 identificadores).
- RangeSessions obtiene la selección del catálogo autenticado, rechaza
  discrepancias de generación y compara el cierre exacto de dependencias
  antes de abrir archivos. La lista no sustituye al catálogo.
- Reutiliza el pin de descriptores y la validación CUE/GDI. Comprueba un
  bloque inicial de cada recurso restante, sin materialización completa.
  La verificación de todos los bloques consumidos permanece obligatoria.
- La preparación toma un lease de admisión nuevo. Si cambia a DRAINING
  durante la preparación, se descarta la preparación no consumida.
- Un fallo de contenido, reserva o apertura no deja una sesión de rangos
  válida. El método no ejecuta videojuegos ni concede READY.

El camino de rangos actual no admite ports ni recursos de estrategia
local. Se conservará su preparación separada, con el contrato Ports
vigente y sin imponer descarga completa del contenido remoto.
No se anuncia CLOUD en capabilities: siguen pendientes el supervisor
de I/O acotada fuera del bucle de control, el handoff transaccional
entre procesos, el vínculo de boot/sesión/generación con la proyección
viva, la revalidación en confirm y la recuperación/release acreditados.
Una muestra inicial tampoco demuestra disponibilidad de todos los
bloques futuros. La prueba física y el lector OneDrive siguen pendientes.

Pruebas dirigidas: los tres casos nuevos test_v1_bridge_* en
tests/test_gaming_range.py. No se repiten benchmarks ni compilaciones.

## C15-B2 — Reserva transaccional de sesión (LAB)

El método interno reserve_v1 usa el mismo lock admission y el documento
session-v1 existente. Solo se admite en raíces aisladas, con el propietario
C05-B vivo y la preparación en memoria de B1. Revalida el ID de sesión,
boot, generación activa y descriptores fijados; exige trabajo drenado,
ausencia de tareas Kodi pendientes y prueba del servicio Kodi vivo.
No espera por un lock de rangos mientras tiene admission ni consulta FUSE
dentro de la transacción. Si el catálogo está cambiando, se rechaza la
reserva y el llamante debe volver a preparar tras liberar la anterior.
El rollback manual de catálogo queda fuera de esta interfaz experimental.

La reserva cierra admisión en DRAINING, no concede READY. La ruta pública
Gaming v1 sigue anunciando LOCAL y USB; status y confirm de una reserva
CLOUD devuelven CLOUD_RESOURCE_UNVERIFIED. Una reserva superviviente
a la salida del dueño tampoco concede autorización. Se conserva cancel
del controlador real y se exige su marcador durable antes de liberar
el pin reservado, junto a la confirmación de consumidor ausente.
El acceso experimental a los rangos reservados revalida el estado v1
antes y después de leer; después de cancelar no se entrega contenido.
No se modifica el transporte ni el esquema v1.

El supervisor de proyección todavía debe acreditar su proceso vivo y
cierre real del consumidor, limitar operaciones FUSE bloqueadas y conectar
el handoff entre procesos. La reserva de B2 no se registra en el daemon
operativo ni en el CLI. No se autoriza CLOUD ni se inicia Kodi/EmuELEC.
Los tres casos nuevos test_v1_reservation_* usan el gate v1 real sobre
un laboratorio aislado. No sustituyen la prueba física.
