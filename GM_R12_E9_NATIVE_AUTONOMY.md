# GM-R12-E9 — productor autónomo (propuesta wire native/2)

Manager no debe solicitar un ACK por juego. El operador autoriza cada
publicación; el consumidor autentica el catálogo y comprueba la capacidad
real de su motor, ABI, adaptador y destino antes de ejecutar. Una ficha
válida no es un permiso de ejecución.

## Contrato propuesto para integración común
- `gaming/native/v2/manifest.json`: sobre Ed25519 del registro. Dominio
  `masqelec-native-catalog-v2\0` seguido del SHA256 hexadecimal del JSON
  canónico del cuerpo. Cuerpo: schema gaming-native-catalog/2, navigation
  (manifest completo), serial monotónico independiente, ports (mapa gid a
  port_sha256, descriptor_sha256, resource_revision, profile_revision).
- Objetos inmutables `gaming/native/v2/{port,descriptor,registry}-<sha256>.json`.
  El port es JSON canónico con el contrato estructural existente; el
  descriptor conserva su propio sobre y dominio gaming-squashfs/2.
  El registro firmado contiene ambos hashes; no existe lista de títulos.
- El puntero y navegación se leen desde el mismo commit Git autenticado,
  no varios HEAD mutables. Comparar serial y hash contra el último pin
  persistente; mismo serial solo permite el mismo registro. Incrementar
  serial aun si solo cambia perfil y el índice no cambia. Mantener
  resolución ROM sin rutas ficticias. Rechazar objetos ausentes,
  colisiones, firmas alteradas, discrepancias de identidad y retrocesos.
- Identidad = biblioteca + port_id + variante; revision = hash de
  inventario; image = hash de imagen; profile_revision independiente.
  Una variante puede compartir slug con el mismo port, no con otro port.
  El perfil de cada destino se conserva de manera independiente.
- Validación de laboratorio del wire de velocidad null + adaptive true;
  cero numérico legacy sigue siendo cero. El validador no implementa
  planificación/ejecución. No se convierte la velocidad para distribución.
- E8 genera native-registry-unsigned.json por cada port preparado.
  compose() prepara una transacción local firmada desde una selección
  previamente autenticada y autorización explícita, sin subir archivos,
  y verifica íntegramente el candidato. Los ports fuera de la selección
  aprobada se preservan. Firmar solo en Ubuntu con clave existente.
- Migración inicial: mantener native/1 intacto; importar Galaxy a v2
  desde su cuerpo y descriptor firmado acreditados, comprobar rutas y
  hashes originales. La ruta histórica documentada ports/.masqelec-squashfs-lab/smg/ se
  conserva si el descriptor autenticado anterior tiene exactamente la
  misma imagen y Verity; las imágenes nuevas usan la ruta convencional.
  No copiar/reconstruir por defecto. Mantener perfiles existentes y compatibilidad v1.
- Pendiente Cloud: incorporar lectura de v2 y sus rutas al transporte,
  snapshot atómico, pin persistido, consumidores NG/NE y compatibilidad
  de speed policy; validar bilateralmente. No desplegar ni publicar
  v2 todavía. Pendiente Manager: integración del sellado y del push Git
  y OneDrive con CAS y prueba real de extremo a extremo después del
  contrato común. Eliminar ACK individual solo al activar ese contrato,
  no desactivar el bloqueo de la ruta legacy sin reemplazo seguro.
