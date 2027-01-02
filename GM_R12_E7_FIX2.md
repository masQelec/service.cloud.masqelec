# GM-R12-E7-FIX2 — preferencias simples y contrato de velocidad de laboratorio

FIX1 auditado: 29935510ea09e3a92fa7cef6c2d6a326e4878e27.
El validador compartido en ese commit admite exclusivamente velocidades enteras,
incluido 0 con significado histórico. No admite speed_policy ni null.
El ACK Cloud autoriza preparar el formato de laboratorio, no activar su consumo.

- Ficha: Port nativo y estado editorial independientes; no se confunde una
  firma autenticada con ejecución activa ni con publicación.
- Valores efectivos sin casillas de herencia. Guardar guarda solo cambios;
  restablecer elimina preferencias de ese ámbito. Precarga 25/50/75/100 por
  bytes de imagen, 100 equivale a PRELOAD_FULL; las preferencias antiguas MiB
  se conservan hasta que se elija explícitamente un porcentaje.
- Nuevo borrador sin firma: speed_policy=ADAPTIVE_MAX_AVAILABLE_V1,
  background_bytes_s=null, adaptive=true, validated=false. Se conserva la
  firma y semántica legacy; el otro destino queda idéntico al revisar desde
  un descriptor autenticado. La revisión de borrador es provisional.
  El adaptador de laboratorio reutiliza el validador histórico sobre una
  proyección, nunca emite esa proyección ni firma el formato nuevo.
  Firma legacy separada en diagnóstico, con aviso explícito. No se toca
  el validador ni el motor Cloud; validación bilateral pendiente.
- Configuración compartida: LZ4 normal, 128 KiB para instalaciones nuevas;
  NONE/LZ4 y 128/256/512 KiB, global y override por game_id. Recetas
  guardadas previas intactas. El constructor con --settings-state y
  --game-id utiliza receta efectiva; requiere aprobación y configs
  NG/NE según receta. Sin -Xhc. La llamada histórica sin preferencias
  sigue usando NONE. Distribución 4 MiB y DM-Verity 4 KiB inalteradas.
- Inspección local explícita autentica SHA-256 y tamaño contra el descriptor
  o pin Galaxy, presenta compresión/flags/bloques y diferencia de receta.
  No implica homologación física, ni prueba del modo LZ4 HC de una imagen
  ya construida. Sin imagen autenticada, reconstrucción indeterminada.
- No se reconstruye Galaxy, no se firma ni publica durante integración,
  no se sube OneDrive. NE física y compatibilidad nueva velocidad pendientes.
