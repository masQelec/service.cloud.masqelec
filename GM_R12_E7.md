# GM-R12-E7 — perfiles simples y configuración de construcción

El productor conserva el descriptor gaming-squashfs/2, dominio de firma,
identidad de imagen, DM-Verity y bloques de distribución 4 MiB. No cambia el
contrato de Cloud ni gestiona su caché. Los diagnósticos P1-P7/R08 siguen
disponibles en el apartado avanzado, no son requisito de perfiles simples.

- Global > port común > destino NG/NE. Reset elimina valores del ámbito.
  PRELOAD_FULL predeterminado conservador; referencia 100 Mbps, fondo 4 MiB/s,
  adaptativo activo, precarga configurable (512 MiB si se elige progresiva),
  anticipación 16 MiB, fragmento 4 MiB, 1 flujo. La referencia de red es local
  al productor: el descriptor actual no tiene ese campo. La prioridad absoluta
  de la lectura del juego pertenece a Cloud.
- Borrador simple: manifiesto de recursos y report.json del constructor; sin
  mapa físico ni trazas. Es unsigned y no acredita los bytes del bundle.
  La firma de perfil de una imagen existente exige descriptor y catálogo
  autenticados; no modifica imagen, árbol, metadata editorial o publicación.
  Las revisiones se coordinan por port e imagen en profiles-e7; incorporar
  cualquier revisión histórica externa antes de firmar. No se asigna un número
  global distribuido. La última revisión local conserva el otro destino.
- Configuración SquashFS: sin compresión, gzip, xz, lzo, lz4, zstd; nivel opcional
  gzip/zstd. Bloque de 4 KiB a 1 MiB, independiente de distribución o Verity.
  Nuevas construcciones usan la receta existente o la elegida. Recetas distintas
  exigen aprobación y archivos config NG/NE acreditados por el operador;
  la lectura del config no prueba presencia del módulo ni homologación física.
  Validación de extracción, hashes y árbol Verity sigue siendo obligatoria.
  El mapeador físico avanzado anterior puede rechazar imágenes comprimidas.
- CLI para **nuevos** recursos (no Galaxy): ejecutar desde repositorio con
  PYTHONPATH=tools:service.cloud.masqelec /usr/bin/python3
  tools/gaming_manager_squashfs_build.py --source RUTA --output NUEVA_RUTA
  --settings-state "$HOME/.local/state/masqelec/gaming-manager"
  --ng-kernel-config CONFIG_NG --ne-kernel-config CONFIG_NE --authorize-build.
  La imagen nueva requiere nuevo descriptor y publicación explícita por el
  flujo autorizado existente; este comando no firma, monta o sube nada.
- Galaxy E7: base y revisión experimental 2 ancladas por hashes independientes.
  Auditar superblock y verificar imagen+árbol existentes. Firma únicamente local
  con clave ya autorizada, conserva todos los demás campos/NE. Revisión nueva
  respecto al historial registrado, sin reemplazar el descriptor original.
  No se activa ni publica; la validación física permanece HOLD.
