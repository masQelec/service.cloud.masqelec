# R30 — Cierre funcional MASTER NG y continuación editorial (2026-12-29)

Este documento actualiza el handoff del mismo día. No concede autorización
para producción, CLIENTES, NE o publicación editorial nueva.

## Candidato congelado

| Componente | Referencia |
|---|---|
| Cloud 2.3.43 RC19 FIX1 | `60506b5a65f77398626e064c70a1f155e97d8b9e` |
| Rama de desarrollo Cloud | `rc10-editorial-transaction` |
| ZIP acreditado | `service.cloud.masqelec-2.3.43.zip` |
| SHA-256 ZIP | `0a264549cefbc78dd93badf5a53333e5a74ec16f611eb26f4d3d2b41e4b5d6ee` |
| EmuELEC probado | `1.0.40`, `10375ba63f2568031e561dc758c8403e74aa1122` |

La evidencia del operador R30-D2-FIX+D3 confirma 342 ficheros iguales al
ZIP, 0 diferentes/ausentes, integridad PASS. No sustituir el ZIP por un
paquete de HEAD documental. Regresión histórica del candidato: 529 casos,
526 PASS, 3 omitidos, 0 errores. No es una nueva ejecución completa.

## Evidencia del MASTER NG

CoreELEC 21.3.5 Omega devel, Amlogic-ng.arm, kernel 4.9.269 aarch64;
rclone 1.76.1-NG cualificado, slot3 disponible, rol MASTER.

R30-D7-FIX2: tres manifiestos preparados con firma verificada y clave
pública fijada en el consumidor, sin transferencias en preparación:

| Sistema | ID | Bytes | Digest de manifiesto |
|---|---|---:|---|
| NES | gc-0095a80f4a451b5c26ec5601628a7b77 | 262160 | c5dd41b32a12be7497e6edd190d7bdda7d686b0bf37f06f89331608e33541214 |
| GBA | gc-604577fb22593d0becf180ebfa35fb35 | 8388608 | 1efc12440918c894559aeabc47b8f9d614b46d8bd81027d993a1f500494b6aa0 |
| N64 | gc-dae79141449a4854efd240d12a9df069 | 33554432 | fbab2b2c2971d08434b24522b2e9c1c4c6c15481c19f2d34294476e43ff6dd6d |

Los bloqueos transitorios de admisión se resolvieron con reintento
acotado, sin forzar sesiones. No sustituirlos por eliminación de locks.

R30-D8-FIX2: ambos marcadores privados presentes; negociación real
`gaming-download/1` con las 14 operaciones, extensión
`navigation-admission/1`, rol MASTER, consumidor PASS; production=false;
bloque 1 MiB, máximo 32 recursos, una transferencia y una lectura
concurrente. El destino y progreso pertenecen a EmuELEC.

Backend persistente activo PID 23095, NRestarts=0, sin warnings
recientes. EmulationStation y supervisor activos en sesión GAMING USB,
Kodi detenido como parte del modo gaming. Tvheadend PID 3886 presente;
no atribuir estados anteriores ajenos al piloto. Montajes observados
en RO: IDs 60, 66, 72, 112, 187, 193, 51, 182. Son las mismas ocho
identidades de montaje registradas antes de la activación; no asumir
identidad de todos los procesos FUSE a partir de este dato. No equivale
a prueba prolongada con grabación/reproducción concurrentes.

### Aceptación del operador

Carlos confirma en uso físico: descarga real, cancelación, pausa
manual y reanudación, ejecución correcta desde USB; al iniciar otro
juego durante una descarga ésta se pausa automáticamente y al salir
continúa. Aceptación funcional expresa el 29/12/2026, observación en
uso continuado. No se asigna un PASS individual a NES/GBA/N64 sin
trazas de cada caso.

```text
R30_MASTER_NG_FUNCTIONAL=PASS_OPERATOR
PILOT_MASTER_NG=ENABLED_FOR_OBSERVATION
PRODUCTION_AUTHORIZED=NO
CLIENT_DEPLOYMENT=NO
NE_PHYSICAL_VALIDATION=PENDING
```

No acreditados de forma separada: SHA de instalación/journal
independiente para cada descarga, recuperación tras corte brusco,
ejecución sin Internet, estrés bajo carga multimedia simultánea,
métricas sostenidas y NE. La persistencia de últimos juegos y partidas,
cola, prioridad USB sobre Cloud, actualización individual de biblioteca,
deduplicación y UX son de EmuELEC. No cambiarlas desde Cloud.

### Operación y retirada

Mantener marcadores existentes exclusivamente en MASTER NG:
- Cloud: `/storage/.kodi/userdata/addon_data/service.cloud.masqelec/gaming-download-v1/pilot-enable`, contenido `R30-C-MASTER\n`.
- EmuELEC: `/storage/.kodi/userdata/addon_data/script.emuelec.masqelec/runtime/r29-master-pilot`, contenido `R29-MASTER-PILOT/1\n`.
- Ambos root, fichero regular privado 0600. No distribuir ni crear por defecto.

Herramienta administrativa previamente entregada al dispositivo:
`/storage/.config/masqelec/r30_master_pilot.py`, SHA256 observado
`cc5475cbf4f57a4ad67b8a60b5681897c384a4237b255cd511a2588a813e9161`.
Antes de usar verificar hash y consultar su CLI. Su presencia no
acredita una reversión física; no afirmar que se ejecutó esa operación.

Para reversión coordinada, primero pausar/cancelar mediante consumidor,
comprobar checkpoint/quiescencia y cerrar EmulationStation por flujo
normal. Exigir backend NORMAL, ausencia de mixed-game y de transferencia
activa; verificar estado de los servicios y montajes. Retirar ambos
marcadores mediante la herramienta administrativa aprobada, recargar
únicamente el proveedor Cloud y verificar por IPC que ya no se anuncia
`gaming-download/1` ni su extensión, y que siguen disponibles los
protocolos ordinarios. No borrar ledger, manifiestos, descargas
parciales, partidas ni estados de sesión. No reiniciar medios/rclone/TVH
ni forzar finalización de sesión. Si alguna verificación falla, detener
y conservar evidencias. No manipular manualmente la sesión viva.

## R26-N14-A2 — importación de ocho lotes, laboratorio Ubuntu

La preparación del exportador real había pasado 8/8; aún falta ejecutar
el importador sobre los datos privados reales. No hay necesidad de
volver a scrapear. Referencias y receta original en
[HANDOFF_2026-12-29.md](HANDOFF_2026-12-29.md).

La herramienta `tools/r26n14a2_import_lab.py` fija el hash del resumen
original, la generación, todos los hashes y números de juegos de los
ocho lotes y valida IDs de mapeo, recurso/revisión, merge real del
importador C13/2, lectura de imagen verificada, deduplicación, ACK,
replay idempotente y totales. Usa sólo una base sintética reconstruida
del mapeo y un transporte local que descarta payloads. No publica
manifiestos, no modifica los lotes originales ni los ROMs ni toca MASTER.

Pruebas efectuadas en este cierre sobre módulos y fixtures descargados
del HEAD documental previo (SHA de blob comparado con el árbol Git):
- `test_gaming_editorial_contract.py`: 2 PASS.
- `test_gaming_c13.py`: 1 PASS, 2 omitidas (C13/1 retirado).
- `test_gaming_navigation.py`: 12 PASS (incluye seis C13/2).
- `test_r26n14a2_import_lab.py`: 5 PASS (merge, ACK, replay,
  deduplicación, imagen corrupta, revisión obsoleta, juego duplicado,
  ID de mapeo incorrecto).
Total dirigido: 22 casos, 20 PASS, 2 omitidos, cero errores.
Los tests de la nueva herramienta usan datos sintéticos, no los 3435
juegos ni sus imágenes. No repetir todo el scraper ni confundir esta
regresión con una importación real.

En Ubuntu, desde un worktree de esta rama que incluya esta herramienta:

```bash
export PYTHONPATH="$PWD/service.cloud.masqelec:$PWD"
for pattern in test_gaming_editorial_contract.py test_gaming_c13.py \
    test_gaming_navigation.py test_r26n14a2_import_lab.py; do
    python3 -B -m unittest discover -s tests -p "$pattern" -v || exit 1
done
python3 -B tools/r26n14a2_import_lab.py \
    --base "$HOME/GitHub/gamingcloud-scraper/skyscraper"
```

Con datos trasladados, aportar `--batches-dir` señalando los mismos
ocho lotes originales; el resumen y hashes siguen fijados. Esperar
3489 juegos en el mapeo, 3435 entregas, cero STALE/INVALID, 3435
UNCHANGED en replay, 9722 objetos, 449373203 bytes únicos, 10271
referencias (3404 cover, 3432 logo, 3435 screenshot). Conservar el log.

Gate siguiente: acreditación de datos reales, backup privado verificado
y restauración, contraste de inventario actual autenticado en MASTER,
autorización verificable de redistribución, prueba de un lote con ACK
y consumo; luego lotes restantes uno por uno. La publicación no forma
parte de esta etapa y no activar `editorial-v2.json` ni modificar rama
21 por inferencia. Mantener el backend persistente, servicios multimedia
y montajes. No generar nuevo ZIP por este cambio de documentación/lab.
