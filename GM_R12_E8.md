# GM-R12-E8 — incorporación local de ports adaptados

Baseline FIX2: f99f6dfc5dce8fca876a97ff048a0c1b63579016.

Importar > Importar port usa la cola persistente existente. Elegir carpeta
local con los dos directorios de recursos gamedata/ y embedded/. No se
incluyen ejecutables, partidas, configuraciones privadas ni claves. Para un
port existente se autentica la identidad técnica del catálogo y se conserva
la ficha editorial; en ese modo se exige el inventario original exacto.
Para uno nuevo o una revisión técnica explícita se selecciona port-spec.json
de masQelec-Ports (fuera de la carpeta de recursos), con los siguientes campos:

```json
{"port_id":"example-port","title":"Example","variant":"release-1",
 "remote_slug":"example","engine":{"name":"example.aarch64","abi":"aarch64",
 "adapter":"example-1","sha256":"<SHA-256 del motor adaptado>"},
 "runtime_targets":["Amlogic-ng.arm","Amlogic-ne.aarch64"]}
```

El identificador depende de biblioteca, port_id y variante, no de la imagen.
No cambiar la variante para actualizar recursos. Los nuevos ports permiten
añadir descripción y medios editoriales locales, separados de SquashFS.
La declaración de motor/destinos no es una acreditación de ejecutabilidad.

Se fijan configuración de ambos kernels, receta, perfiles y workspace en la
solicitud. Se comprueba espacio (cuatro veces datos + reserva 2 GiB), se
inventaría, construye con el constructor E7 y verifica extracción, SHA-256,
bloques de 4 MiB y DM-Verity. Se conservan fuentes e imagen anterior. La
operación muestra fases, no estimación ficticia de porcentaje de bytes.
Cancelar usa el grupo de procesos de la cola. Reanudar conserva inventario
y bundle completo; verifica de nuevo y repite solo una construcción no
terminada. Limpieza acotada a temporales del job. No se monta ni elimina
contenido remoto.

Resultado: report.json, port.json, descriptor-lab-unsigned.json, imagen,
árbol, inventario, medios nuevos locales y propuesta de destino inmutable.
No es un candidato publicable. La autoridad de perfiles de producción
sigue siendo Cloud: la nueva velocidad null se mantiene experimental.
El catálogo native/1 todavía autentica únicamente Galaxy; no admite nuevos
ports ni revisiones técnicas genéricas. Por eso firma, alta/activación real
y transferencia permanecen HOLD. No se amplía el runtime ni su registro.
El piloto Galaxy conserva su destino NG acreditado; LZ4 compatible a nivel
kernel NE no acredita el motor NE. Los borradores de ports declarados en
ambos destinos generan perfiles independientes.

La copia opcional del piloto usa rsync desde el montaje existente, sin
escrituras en él, verifica el inventario contra el pin acreditado antes de
usar la GUI y no reconstruye automáticamente. No se modifica la ficha.
