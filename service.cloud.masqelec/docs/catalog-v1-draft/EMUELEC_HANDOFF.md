# C07-B2 · Entrega para revisión con EmuELEC

El borrador está fijado en Cloud
`5320f1909903e0f7583dabe3250d2a130ec60e26`,
directorio `service.cloud.masqelec/docs/catalog-v1-draft/`.
Los archivos originales del borrador y sus fixtures permanecen iguales.
El contrato de sesión `gaming-v1` sigue en
`2ebff0c03f72b4db86480283e52c54ee202aa9da`.

| Entregable | Ruta dentro del directorio fijado |
|---|---|
| Diseño y reglas de consumo | [README.md](README.md) |
| Manifiesto global | [manifest.schema.json](manifest.schema.json) |
| Paquete de plataforma | [catalog.schema.json](catalog.schema.json) |
| Firma separada | [signature.schema.json](signature.schema.json) |
| Generaciones de ejemplo | [r001](fixtures/generations/r001/manifest.json), [r002](fixtures/generations/r002/manifest.json) |
| Firmas y clave pública sintética | [firmas](fixtures/catalogs/signatures), [clave pública](fixtures/synthetic-publisher.pub.pem) |
| ZIP y objeto gráfico sintético | [ZIP](fixtures/catalogs), [media](fixtures/media/sha256) |

Las generaciones permiten comprobar que solo cambia NES, con alta,
modificación y baja explícita, mientras PSX reutiliza el ZIP con dos
discos y una BIOS referenciada. El objeto gráfico se identifica por
SHA-256 y se reutiliza por contenido. Los fixtures no distribuyen
ROMs, discos ni BIOS.

MASTER conserva la identidad editorial de biblioteca y juego y realiza
scraping con EmuELEC. Cloud construye y publica paquetes inmutables,
verifica autenticidad e integridad y coordina la descarga. CLIENTE
reutiliza plataformas y objetos locales por revisión y hash. EmuELEC
consume el catálogo local y conserva atribución de fuente, favoritos,
partidas y datos personales. La activación es de una generación CLOUD
completa tras verificar staging. El rollback local conserva el máximo
firmado. LOCAL y USB siguen separados. La navegación normal debe
comprobarse con cero accesos a OneDrive del consumidor.

## Prompt para Codex EmuELEC

> Revisa el borrador C07-B1 del repositorio Cloud en el SHA
> `5320f1909903e0f7583dabe3250d2a130ec60e26` y la ruta
> `service.cloud.masqelec/docs/catalog-v1-draft/`. Usa los esquemas
> `manifest.schema.json`, `catalog.schema.json` y `signature.schema.json`
> y los fixtures firmados r001/r002 de ese mismo SHA. Devuelve propuestas
> concretas para identidad estable y fuentes, JSON → gamelist, bajas
> al saltar generaciones, multidisco/BIOS, invalidación de media por
> hash, recarga transaccional, rollback y preservación de partidas.
> Define cómo acreditar navegación sin accesos a OneDrive y compatibilidad
> NG/NE. Cloud gestiona publicación, transporte, validación e integridad.
> EmuELEC gestiona scraping MASTER, presentación y consumidor local.
> Conserva gaming-v1 y CLOUD_RESOURCE_UNVERIFIED. Entrega observaciones
> para revisión conjunta antes de congelar el formato o mutar el código.
