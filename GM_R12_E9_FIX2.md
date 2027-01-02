# GM-R12-E9-FIX2 — preparar, configurar, revisar

Importar port: seleccionar recursos locales e identidad existente o spec técnico
del adaptador. Elegir compresión NONE/LZ4 normal y bloque 128/256/512 KiB en el
propio asistente. Validar ambos kernels antes de solicitar PREPARAR, fijar la
receta en el job y guardar la preferencia del port al encolar. Cancelar no
construye. No ofrecer ZSTD ni LZ4 HC sin compatibilidad común.

La autodetección reconoce build.CoreELEC-*/build/linux-*/.config además de
las rutas anteriores; ignora install_pkg. Conserva pins manuales y rechaza
configuraciones distintas ambiguas o cambios de hash sin nueva aprobación.

Tareas > port preparado > Ver resultado, o Biblioteca > port existente >
Configurar port preparado: revisar tamaño, imagen y DM-Verity; editar perfiles
declarados NG/NE independientemente mediante el editor existente. Se guarda
prepared-review.json asociado al recibo original, sin alterar imagen, árbol,
inventario o el recibo de construcción. Revisión de borrador independiente,
solo aumenta al cambiar el perfil. Para un port existente se conserva el
editor editorial de Biblioteca. Los ports nuevos que aún no son parte del
catálogo pueden rellenar título, descripción y medios manuales desde el
resultado; se guardan en review-media y prepared-review.json del mismo job.

La edición técnica de motor/variante requiere la especificación de adaptación
correcta; no se transforma una identidad de juego después de construir. El
nuevo borrador no se incorpora automáticamente al catálogo activo. Scraping
y publicación de un port nuevo siguen sujetos a la integración genérica native/2.
No firma, ni subida, ni cambios de runtime. La revisión de perfil sigue siendo
de laboratorio, no homologación física.
