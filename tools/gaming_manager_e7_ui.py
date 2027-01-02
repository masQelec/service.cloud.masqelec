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


def inherited_values(doc,gid,scope):
    values=dict(sp.DEFAULTS)
    if gid:
        values.update(doc["global"])
        if scope!="common":values.update(doc["ports"].get(gid,{}).get("common",{}))
    return values


def strategy_summary(values,image_bytes=None):
    strategy=values["strategy"]
    if strategy=="PRELOAD_FULL":
        return "Toda la imagen" if image_bytes is None else f"Toda la imagen · {image_bytes/1024**2:g} MiB"
    if strategy=="STREAM_CACHED":return "Sin precarga inicial"
    if image_bytes is not None:
        return f'{min(values["preload_mib"],image_bytes/1024**2):g} MiB'
    return f'{values["preload_mib"]} MiB previstos'


def edit(manager,gid=None,scope=None):
    ui=sys.modules[type(manager).__module__]
    Gtk,Adw=ui.Gtk,ui.Adw
    state=manager.jobs.state;doc=sp.load(state)
    scope=scope or ("common" if gid else "global")
    if scope not in ("global","common",sp.NG,sp.NE) or (gid is None)!=(scope=="global"):
        raise ValueError("Ámbito incorrecto")
    values=doc["global"] if not gid else doc["ports"].get(gid,{}).get(scope,{})
    inherited=inherited_values(doc,gid,scope)
    title={"global":"Valores globales","common":"Valores comunes del port",sp.NG:"Perfil NG",sp.NE:"Perfil NE"}[scope]
    d=Gtk.Dialog(title=title,transient_for=manager.root,modal=True)
    d.set_default_size(620,620)
    d.add_button("Cancelar",Gtk.ResponseType.CANCEL)
    d.add_button("Restablecer",Gtk.ResponseType.REJECT)
    save=d.add_button("Guardar",Gtk.ResponseType.OK);save.add_css_class("suggested-action")
    d.set_default_response(Gtk.ResponseType.OK)
    b=ui.margin(ui.box(spacing=16),18);d.get_content_area().append(ui.scroll(b))
    groups=[Adw.PreferencesGroup(title="Descarga",description="Hereda los valores del ámbito superior o personaliza este perfil."),
            Adw.PreferencesGroup(title="Rendimiento",description="Ajustes locales. Guardar no firma ni publica el perfil.")]
    for group in groups:b.append(group)
    widgets={}
    for k,name in LABELS.items():
        default=inherited[k]
        current=values.get(k,default)
        inherited_text=STRATEGIES[default] if k=="strategy" else ("Sí" if default else "No") if k=="adaptive" else str(default)
        row=Adw.ActionRow(title=name,subtitle="Heredado: "+inherited_text,use_markup=False)
        if k=="strategy":
            w=Gtk.DropDown.new_from_strings(list(STRATEGIES.values()));w.set_selected(list(STRATEGIES).index(current))
        elif k=="adaptive":
            w=Gtk.Switch(active=current)
        else:
            lo,hi=sp.LIMITS[k]
            w=Gtk.SpinButton.new_with_range(lo,hi,1);w.set_value(current);w.set_numeric(True)
        w.set_valign(Gtk.Align.CENTER)
        inherit=Gtk.CheckButton(label="Heredar",active=k not in values)
        inherit.set_valign(Gtk.Align.CENTER);row.add_suffix(inherit);row.add_suffix(w)
        w.set_sensitive(k in values)
        inherit.connect("toggled",lambda c,control=w:control.set_sensitive(not c.get_active()))
        widgets[k]=(w,inherit,row)
        groups[0 if k in ("strategy","preload_mib","reference_mbps","background_mib_s") else 1].add(row)
    def sync(*_):
        w,inherit,_row=widgets["strategy"]
        selected=inherited["strategy"] if inherit.get_active() else list(STRATEGIES)[w.get_selected()]
        widgets["preload_mib"][2].set_visible(selected=="PRELOAD_PROGRESSIVE")
    widgets["strategy"][0].connect("notify::selected",sync);widgets["strategy"][1].connect("toggled",sync);sync()
    try:
        answer=ui.wait_response(d)
        if answer not in (Gtk.ResponseType.REJECT,Gtk.ResponseType.OK):return
        result={}
        if answer==Gtk.ResponseType.OK:
            for k,(w,inherit,_row) in widgets.items():
                if inherit.get_active():continue
                if k=="strategy":result[k]=list(STRATEGIES)[w.get_selected()]
                elif k=="adaptive":result[k]=w.get_active()
                else:w.update();result[k]=w.get_value_as_int()
        sp.save(state,gid=gid,scope=scope,values=result)
        manager.notify("Preferencias guardadas · sin firma ni publicación")
    finally:d.destroy()
    if gid:manager.port_details(gid)


def build_editor(manager):
    ui=sys.modules[type(manager).__module__]
    Gtk,Adw=ui.Gtk,ui.Adw
    cfg=sp.load(manager.jobs.state)["build"]
    d=Gtk.Dialog(title="Construcción SquashFS",transient_for=manager.root,modal=True)
    d.set_default_size(560,400)
    d.add_button("Cancelar",Gtk.ResponseType.CANCEL)
    d.add_button("Guardar",Gtk.ResponseType.OK).add_css_class("suggested-action")
    b=ui.margin(ui.box(),18);d.get_content_area().append(ui.scroll(b))
    group=Adw.PreferencesGroup(title="Receta global de construcción",description="Solo afecta a futuras imágenes locales. No reconstruye imágenes existentes.")
    b.append(group)
    algorithms=list(sp.ALGORITHMS)
    algo=Gtk.DropDown.new_from_strings(["Sin compresión",*algorithms[1:]])
    algo.set_selected(algorithms.index(cfg["compression"]))
    def field(title,subtitle,w):
        row=Adw.ActionRow(title=title,subtitle=subtitle,use_markup=False)
        w.set_valign(Gtk.Align.CENTER);row.add_suffix(w);group.add(row);return row
    field("Compresión","Algoritmo SquashFS",algo)
    level=Gtk.SpinButton.new_with_range(0,22,1);level.set_numeric(True);level.set_value(cfg["level"] or 0)
    lr=field("Nivel","0 = predeterminado",level)
    def limits(*_):
        span=sp.LEVELS.get(algorithms[algo.get_selected()])
        lr.set_visible(span is not None)
        level.set_range(0,span[1] if span else 0)
    algo.connect("notify::selected",limits);limits()
    sizes=[2**i for i in range(2,11)]
    block=Gtk.DropDown.new_from_strings([str(v)+" KiB" for v in sizes]);block.set_selected(sizes.index(cfg["block_bytes"]//1024))
    field("Tamaño de bloque","Distribución: 4 MiB · DM-Verity: 4 KiB",block)
    b.append(ui.label("Una receta distinta requiere configuraciones de kernel NG/NE y autorización explícita al construir.","dim-label"))
    try:
        if ui.wait_response(d)!=Gtk.ResponseType.OK:return
        comp=algorithms[algo.get_selected()]
        level.update()
        sp.save(manager.jobs.state,build=dict(compression=comp,
                level=level.get_value_as_int() or None if comp in sp.LEVELS else None,
                block_bytes=sizes[block.get_selected()]*1024))
        manager.notify("Configuración global guardada. Ninguna imagen modificada.")
    finally:d.destroy()


def describe(manager,gid):
    doc=sp.load(manager.jobs.state);p=doc["ports"].get(gid,{})
    lines=[]
    for target in (sp.NG,sp.NE):
        v=sp.effective(doc,gid,target)
        lines.append(f'{target} · {STRATEGIES[v["strategy"]]} · {strategy_summary(v)} · {v["background_mib_s"]} MiB/s · {v["reference_mbps"]} Mbps')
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


def store_draft_view(manager,gid,body):
    manager.port_views.setdefault(gid,{})["draft"]=body


def store_verified_view(manager,gid,base,ctx,local=None):
    view=manager.port_views.setdefault(gid,{})
    view.update(base=base,context=ctx,local=local)


def local_history(folder,port,base,public):
    """Only authenticate the exact image namespace; filenames are not proof."""
    from lib import gaming_squashfs_manifest as sq, native_port_manifest as native
    from lib import gaming_runtime_evidence_export as ex
    if not folder.exists() and not folder.is_symlink():return None
    sp.private_dir(folder)
    seen={base["profile_revision"]:base}
    for path in sorted(folder.glob("descriptor-*.json")):
        body=sq.authenticate(ex.private_read(path,native.LIMIT),port,public)
        n=body["profile_revision"]
        if (body["image"]!=base["image"] or body.get("verity")!=base.get("verity")
                or (n in seen and seen[n]!=body)):
            raise ValueError("PROFILE_HISTORY_CONFLICT")
        seen[n]=body
    newest=max(seen)
    return seen[newest] if newest>base["profile_revision"] else None


def inspect_profiles(manager,gid):
    from lib import native_port_manifest as native
    from lib import gaming_runtime_evidence_export as ex
    from gaming_manager_port_tasks import base_inputs
    from gaming_manager_preferences import pinned_public,port_matches
    path=manager.choose_path(title="Configuración autenticada del descriptor")
    if not path:return
    req=ex.decode(ex.private_read(Path(path),16384),16384)
    req["context_sha256"]=native.sha(ex.private_read(Path(req["context"]),8192))
    port,base,ctx=base_inputs(req)
    if ctx["game_id"]!=gid or manager.selected!=gid:raise ValueError("PORT_SELECTION_MISMATCH")
    port_matches(manager.library,gid,port)
    public=pinned_public(req["public_key"])
    if public!=pinned_public(manager.workspace["public-key"]):raise ValueError("PORT_PUBLIC_KEY")
    folder=manager.jobs.state/"profiles-e7"/gid/base["image"]["sha256"]
    local=local_history(folder,port,base,public)
    store_verified_view(manager,gid,base,ctx,local)
    manager.port_details(gid)


def signed_summary(body,target):
    if not body or target not in body["profiles"]:return "No comprobado"
    cfg=body["profiles"][target]
    from lib import gaming_squashfs_manifest as sq
    return (f'{STRATEGIES[cfg["strategy"]]} · {cfg["preload_bytes"]/sq.MIB:g} MiB'
            f' · revisión {body["profile_revision"]}')


def port_section(manager,gid,panel):
    ui=sys.modules[type(manager).__module__]
    Gtk,Adw=ui.Gtk,ui.Adw
    from gaming_manager_port_tasks import GALAXY_ID
    doc=sp.load(manager.jobs.state);view=manager.port_views.get(gid,{})
    base=view.get("base");ctx=view.get("context",{}); local=view.get("local")
    draft=view.get("draft")
    panel.append(ui.label("Gestión del port","title-3"))
    panel.append(ui.label("Perfiles de ejecución","heading"))
    cards=Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE,min_children_per_line=1,max_children_per_line=2,
                      column_spacing=8,row_spacing=8,homogeneous=True)
    cards.set_activate_on_single_click(False);panel.append(cards)
    for target,short in ((sp.NG,"NG"),(sp.NE,"NE")):
        values=sp.effective(doc,gid,target)
        card=ui.margin(ui.box(spacing=6),10);card.add_css_class("card");card.set_size_request(228,-1)
        title=ui.box(False,6);title.append(ui.label(short,"title-3"))
        e=Gtk.Button(tooltip_text="Editar perfil "+short);e.set_child(ui.themed_image("document-edit-symbolic"));e.add_css_class("flat")
        title.append(e);e.connect("clicked",lambda _b,t=target:manager.guarded(lambda:edit(manager,gid,t)))
        card.append(title)
        card.append(ui.label("Preferencia local · "+STRATEGIES[values["strategy"]],"heading"))
        card.append(ui.label(strategy_summary(values,base["image"]["bytes"] if base else None),"title-3"))
        card.append(ui.label(f'{values["background_mib_s"]} MiB/s de fondo · {values["reference_mbps"]} Mbps de referencia\nAdaptativo: '+("Sí" if values["adaptive"] else "No"),"dim-label"))
        card.append(ui.label("Base autenticada" if ctx.get("catalog_parent")==manager.workspace["ref"] else "Base autenticada histórica" if base else "Base / activo en dispositivo no comprobado","dim-label"))
        if base:card.append(ui.label(signed_summary(base,target)+" · comprobado en esta sesión"))
        if local:card.append(ui.label("Firma local experimental · publicación no comprobada\n"+signed_summary(local,target),"dim-label"))
        if draft:card.append(ui.label("Borrador sin firma"+(" · otra imagen" if base and draft["image"]!=base["image"] else "")+"\n"+signed_summary(draft,target),"dim-label"))
        cards.append(card)
    def group(title):
        g=Adw.PreferencesGroup(title=title);panel.append(g);return g
    def action(parent,title,sub,icon,callback):
        row=Adw.ActionRow(title=title,subtitle=sub,use_markup=False,activatable=True)
        row.add_prefix(ui.themed_image(icon));row.add_suffix(ui.themed_image("go-next-symbolic"))
        row.connect("activated",lambda *_:manager.guarded(callback));(parent.add_row(row) if isinstance(parent,Adw.ExpanderRow) else parent.add(row));return row
    g=group("Configuración y perfiles")
    action(g,"Valores comunes NG / NE","Herencia y ajustes compartidos","preferences-system-symbolic",lambda:edit(manager,gid,"common"))
    action(g,"Consultar perfiles firmados","Verifica el descriptor y su historial local; no consulta el dispositivo","document-properties-symbolic",lambda:inspect_profiles(manager,gid))
    action(g,"Generar borrador simple","Sin reconstruir la imagen ni firmar","document-new-symbolic",lambda:manager.simple_port_draft(gid))
    action(g,"Preparar y firmar perfil local","Revisión independiente; no publica","document-save-symbolic",lambda:manager.sign_simple_profile(gid))
    resources=group("Recursos e integridad")
    cfg=doc["build"]
    action(resources,"Configuración SquashFS",f'Receta global · {cfg["compression"]} · {cfg["block_bytes"]//1024} KiB',"package-x-generic-symbolic",lambda:build_editor(manager))
    if gid==GALAXY_ID:
        action(resources,"Verificar imagen existente","Integridad y DM-Verity del piloto","emblem-ok-symbolic",lambda:manager.port_config("port-galaxy-check"))
        manifest=Adw.ExpanderRow(title="Manifiesto piloto",subtitle="Preparación y firma local",use_markup=False)
        resources.add(manifest)
        action(manifest,"Preparar manifiesto local","","document-new-symbolic",lambda:manager.native_action("native-draft"))
        action(manifest,"Firma nativa local","","document-save-symbolic",lambda:manager.native_action("native-release"))
    advanced=Adw.ExpanderRow(title="Diagnóstico y optimización",subtitle="Opcional · análisis y evidencias",use_markup=False)
    resources.add(advanced)
    action(advanced,"Analizar bloques y generar perfil","","system-run-symbolic",manager.port_profile)
    action(advanced,"Importar evidencias y optimizar","","document-open-symbolic",lambda:manager.port_config("port-evidence-cycle"))
    tech=Adw.ExpanderRow(title="Información técnica",subtitle="Identidad y parámetros efectivos",use_markup=False)
    resources.add(tech)
    row=manager.library.games[gid]
    for title,value in (("Identificador",gid),("Revisión de recursos",row["resource_revision"]),("Configuración local",describe(manager,gid))):
        info=Adw.ActionRow(title=title,subtitle=str(value),use_markup=False);tech.add_row(info)
    panel.append(ui.label("Homologación física pendiente · El estado de ejecución del dispositivo no se deduce de una firma local.","dim-label"))
