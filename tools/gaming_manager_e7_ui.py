"""Small GTK4 dialogs for E7; no alternate frontend."""
from pathlib import Path
import sys

import gaming_manager_simple_profiles as sp

LABELS={"strategy":"Estrategia de descarga","preload_mib":"Precarga inicial (MiB)",
        "reference_mbps":"Red de referencia (Mbps)","background_mib_s":"Descarga en segundo plano (MiB/s)",
        "read_ahead_mib":"Lectura anticipada (MiB)","read_chunk_mib":"Bloque de lectura (MiB)",
        "read_streams":"Flujos de lectura","adaptive":"Control adaptativo"}
STRATEGIES={"PRELOAD_FULL":"Descarga completa","PRELOAD_PROGRESSIVE":"Precarga progresiva",
            "STREAM_CACHED":"Lectura bajo demanda con caché"}


def edit(manager,gid=None):
    ui=sys.modules[type(manager).__module__]
    Gtk,box,margin,label,entry,wait_response,scroll=(ui.Gtk,ui.box,ui.margin,ui.label,ui.entry,ui.wait_response,ui.scroll)
    state=manager.jobs.state
    doc=sp.load(state)
    scope="global"
    if gid:
        options={"Port · ambos destinos":"common","NG":"Amlogic-ng.arm","NE":"Amlogic-ne.aarch64"}
        selection=manager.ask("Perfil del port","Selecciona el ámbito de los cambios.",choices=list(options))
        if selection is None:return
        scope=options[selection]
    values=doc["global"] if not gid else doc["ports"].get(gid,{}).get(scope,{})
    inherited=dict(sp.DEFAULTS)
    if gid:
        inherited.update(doc["global"])
        if scope!="common":inherited.update(doc["ports"].get(gid,{}).get("common",{}))
    d=Gtk.Dialog(title="Editar perfil de descarga",transient_for=manager.root,modal=True)
    d.set_default_size(580,620)
    d.add_button("Cancelar",Gtk.ResponseType.CANCEL)
    d.add_button("Restablecer herencia",Gtk.ResponseType.REJECT)
    d.add_button("Guardar",Gtk.ResponseType.OK)
    b=margin(box(),18);d.get_content_area().append(scroll(b))
    b.append(label("Sin evidencias obligatorias. Los campos vacíos heredan valores."))
    widgets={}
    for k,name in LABELS.items():
        b.append(label(name+" · Heredado: "+str(inherited[k]),"dim-label"))
        if k=="strategy":
            choices=["Heredar",*STRATEGIES.values()]
            w=Gtk.DropDown.new_from_strings(choices)
            w.set_selected(1+list(STRATEGIES).index(values[k]) if k in values else 0)
        elif k=="adaptive":
            w=Gtk.DropDown.new_from_strings(["Heredar","Activado","Desactivado"])
            w.set_selected((1 if values[k] else 2) if k in values else 0)
        else:w=entry(str(values[k]) if k in values else "")
        widgets[k]=w;b.append(w)
    try:
        answer=wait_response(d)
        if answer==Gtk.ResponseType.CANCEL or answer==Gtk.ResponseType.DELETE_EVENT:return
        if answer not in (Gtk.ResponseType.REJECT,Gtk.ResponseType.OK):return
        result={}
        if answer==Gtk.ResponseType.OK:
            for k,w in widgets.items():
                if k in ("strategy","adaptive"):
                    n=w.get_selected()
                    if n:result[k]=list(STRATEGIES)[n-1] if k=="strategy" else n==1
                elif w.get_text().strip():result[k]=int(w.get_text())
        sp.save(state,gid=gid,scope=scope,values=result)
        manager.notify("Perfil guardado como preferencia local; sin firma ni publicación")
    finally:d.destroy()
    if gid:manager.port_details(gid)


def build_editor(manager):
    ui=sys.modules[type(manager).__module__]
    Gtk,box,margin,label,entry,wait_response=(ui.Gtk,ui.box,ui.margin,ui.label,ui.entry,ui.wait_response)
    cfg=sp.load(manager.jobs.state)["build"]
    d=Gtk.Dialog(title="Construcción SquashFS",transient_for=manager.root,modal=True)
    d.add_button("Cancelar",Gtk.ResponseType.CANCEL);d.add_button("Guardar",Gtk.ResponseType.OK)
    b=margin(box(),18);d.get_content_area().append(b)
    b.append(label("Afecta únicamente a nuevas construcciones locales. No reconstruye imágenes existentes."))
    algorithms=list(sp.ALGORITHMS)
    algo=Gtk.DropDown.new_from_strings(["Sin compresión",*algorithms[1:]])
    algo.set_selected(algorithms.index(cfg["compression"]))
    b.append(algo);b.append(label("Nivel (vacío = predeterminado; gzip/zstd)"))
    level=entry("" if cfg["level"] is None else str(cfg["level"]));b.append(level)
    b.append(label("Bloque SquashFS (KiB); distribución permanece en 4 MiB"))
    sizes=[2**i for i in range(2,11)]
    block=Gtk.DropDown.new_from_strings([str(v) for v in sizes]);block.set_selected(sizes.index(cfg["block_bytes"]//1024));b.append(block)
    b.append(label("Una receta distinta requiere configuraciones de kernel NG/NE y autorización explícita al construir."))
    try:
        if wait_response(d)!=Gtk.ResponseType.OK:return
        sp.save(manager.jobs.state,build=dict(compression=algorithms[algo.get_selected()],
                level=int(level.get_text()) if level.get_text().strip() else None,
                block_bytes=sizes[block.get_selected()]*1024))
        manager.notify("Configuración SquashFS guardada. Ninguna imagen modificada.")
    finally:d.destroy()


def describe(manager,gid):
    doc=sp.load(manager.jobs.state);p=doc["ports"].get(gid,{})
    lines=[]
    for target in (sp.NG,sp.NE):
        v=sp.effective(doc,gid,target)
        lines.append(f'{target} · {STRATEGIES[v["strategy"]]} · {v["preload_mib"]} MiB configurados · {v["background_mib_s"]} MiB/s · {v["reference_mbps"]} Mbps')
        lines.append(f'Lectura anticipada {v["read_ahead_mib"]} MiB · Fragmento {v["read_chunk_mib"]} MiB · Flujos {v["read_streams"]} · Adaptativo {"Sí" if v["adaptive"] else "No"}')
        overrides=p.get("common",{})|p.get(target,{})
        lines.append("Overrides: "+(", ".join(f"{LABELS[k]}: {overrides[k]}" for k in sorted(overrides)) or "ninguno"))
    # Names are a local history index, not proof of signature. Actual signing
    # authenticates every descriptor before allocating a revision.
    history=manager.jobs.state/"profiles-e7"/gid
    if history.is_dir():
        revisions=sorted({int(x.stem.split("-")[-1]) for x in history.glob("*/descriptor-*.json")
                          if x.stem.split("-")[-1].isdigit()})
        if revisions:lines.append("Revisiones locales registradas: "+", ".join(map(str,revisions)))
    return "\n".join(lines)
