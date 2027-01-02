# GM-R12-E7-FIX1 — ficha unificada Premium

La biblioteca es el único acceso a cada juego. Los ports presentan sus
acciones técnicas en la ficha existente, sin duplicar la edición editorial.
El resultado de una tarea de port abre la ficha correspondiente incluso
cuando el filtro anterior la ocultaba. Las ROM no muestran acciones de port.

Tarjetas NG y NE: preferencias locales heredadas o personalizadas,
estrategia con precarga aplicable, edición individual y valores comunes.
El descriptor histórico/actual autenticado y las revisiones locales firmadas
se consultan bajo demanda con el contexto acreditado existente; no se
infieren del nombre de archivo. El estado activo en el dispositivo no se
deduce de la firma ni del catálogo. Los borradores simples sin firma se
muestran en la sesión que los genera. Los diagnósticos y datos técnicos se
pliegan; las operaciones piloto continúan acotadas al piloto acreditado.

El editor utiliza filas y grupos Adwaita, selectores, rangos numéricos,
herencia explícita y precarga visible únicamente para modo progresivo.
La configuración SquashFS sigue siendo global, accesible desde Configuración
y desde la ficha del port, y no cambia imágenes existentes.

No se modifica el motor, la política de firma ni el catálogo.
