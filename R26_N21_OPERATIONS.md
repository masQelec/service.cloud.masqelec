# R26-N21: masQelec Gaming Manager — operaciones controladas

Base Cloud N19 1222488f5529a8addcc76d05b2f6a153aad0963d.
Base Skyscraper N19 e132bbbf9bbac5b23b47bf6d11bcf304c2064abb.
El parche Cloud incluye N20 y N21; no aplicar encima de N20.

- La interfaz no inicia transferencias, scraping o firma automáticamente.
- Importación: plan exacto por SHA, confirmación del operador, montaje RO/cache off,
  recibo crypt del mismo backend, lease cooperativo; los otros escritores deben
  estar excluidos por el operador. Recuperación mediante el mismo plan aprobado.
- Importar no publica nada. Preparar catálogo incremental después de la importación.
- Edición de título, descripción, campos editoriales e imágenes; salida nueva
  con identidad, ruta y revisión del recurso intactas. Mantiene el catálogo anterior.
- Scraping únicamente para IDs nuevos respecto a la base firmada, sin imágenes
  ni campos editoriales, con estado NEW y cero intentos en SQLite. El worker
  y sus herramientas se verifican por SHA. Usa la base real existente solo
  con confirmación; la vista previa sigue utilizando una copia de SQLite.
  Si el proceso se interrumpe, revisar los recibos de worker-runs y cargar
  manualmente los lotes C13 válidos ya terminados si no figuran en el informe.
- Firma de catálogo: clave privada existente, directorio 0700, autenticación
  con la clave pública fijada; comprobar inventario directo antes y después.
  Genera un commit local sin mover rama ni publicar. El resultado almacena su SHA.
  No ejecutar GC de objetos Git sin conservar el commit candidato.
- Manifiestos download/1: selección de juegos en catálogo firmado, política
  de dependencias y clave existentes, preparación y firma local bajo autorización.
- No se cambia la decisión de jugabilidad de EmuELEC ni la rama de distribución.
- N22: publicación atómica con comprobación del HEAD remoto, despliegue consumer-only,
  validación física y recuperación. No incluidos en N21.

Verificación de Ubuntu: pruebas con datos sintéticos, lectura de catálogo existente,
sin escritura en GamingCloud, sin solicitudes de ScreenScraper, sin firma privada
real ni cambios de dispositivos. El arranque físico de esta versión debe comprobarse
en el escritorio del usuario. Mantener el montaje actual intacto durante validación.
