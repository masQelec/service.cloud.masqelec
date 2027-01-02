"""Small GTK4 dialogs for E7; no alternate frontend."""
from pathlib import Path
import sys

import gaming_manager_simple_profiles as sp

LABELS={"strategy":"Estrategia de descarga","preload_percent":"Precarga inicial",
        "read_ahead_mib":"Lectura anticipada (MiB)","read_chunk_mib":"Bloque de lectura (MiB)",
        "read_streams":"Flujos de lectura"}
STRATEGIES={"PRELOAD_FULL":"Descarga completa","PRELOAD_PROGRESSIVE":"Precarga progresiva",
            "STREAM_CACHED":"Lectura bajo demanda con caché"}


def inherited_values(doc,gid,scope):
    if not gid:return dict(sp.DEFAULTS)
    return sp.layered_values(doc["global"],doc["ports"].get(gid,{}).get("common",{}) if scope!="common" else {})


def strategy_summary(values,image_bytes=None):
    strategy=values["strategy"]
    if strategy=="PRELOAD_FULL":
        return "Toda la imagen" if image_bytes is None else f"Toda la imagen · {image_bytes/1024**2:g} MiB"
    if strategy=="STREAM_CACHED":return "Sin precarga inicial"
    if "preload_percent" in values:
        pct=values["preload_percent"]
        if pct==100:return "Toda la imagen · 100%"
        return f"{pct}%" if image_bytes is None else f"{pct}% · {sp.preload_selection(values,image_bytes)[1]/1024**2:.1f} MiB"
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
    current=sp.layered_values(inherited,values)
    group=Adw.PreferencesGroup(title="Descarga",description="Máxima velocidad disponible · control adaptativo automático (laboratorio).")
    b.append(group)
    strategy=Gtk.DropDown.new_from_strings(list(STRATEGIES.values()))
    strategy.set_selected(list(STRATEGIES).index(current["strategy"]))
    def field(parent,title,widget,subtitle=""):
        row=Adw.ActionRow(title=title,subtitle=subtitle,use_markup=False)
        widget.set_valign(Gtk.Align.CENTER);row.add_suffix(widget)
        if isinstance(parent,Adw.ExpanderRow):parent.add_row(row)
        else:parent.add(row)
        return row
    field(group,"Estrategia",strategy)
    scale=Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL,0,100,25)
    scale.set_size_request(240,-1);scale.set_draw_value(False)
    scale.add_mark(0,Gtk.PositionType.BOTTOM,"Actual")
    for pct in sp.PERCENTAGES:scale.add_mark(pct,Gtk.PositionType.BOTTOM,str(pct)+"%")
    # 0 is a non-setting sentinel representing the existing exact MiB preference.
    scale.set_value(current.get("preload_percent",0))
    scale.set_has_origin(False)
    row=field(group,"Precarga inicial",scale)
    def sync(*_):
        chosen=list(STRATEGIES)[strategy.get_selected()]
        row.set_visible(chosen=="PRELOAD_PROGRESSIVE")
        pct=int(scale.get_value())
        row.set_subtitle("Actual: "+str(current["preload_mib"])+" MiB" if not pct else ("Descarga completa" if pct==100 else str(pct)+"% de la imagen"))
    strategy.connect("notify::selected",sync);scale.connect("value-changed",sync);sync()
    def choose_strategy(*_):
        if list(STRATEGIES)[strategy.get_selected()]=="PRELOAD_PROGRESSIVE" and not scale.get_value() and current["strategy"]!="PRELOAD_PROGRESSIVE":
            scale.set_value(25)
    strategy.connect("notify::selected",choose_strategy)
    extra=Adw.ExpanderRow(title="Lectura avanzada",subtitle="Opcional",use_markup=False);group.add(extra)
    widgets={}
    for k in ("read_ahead_mib","read_chunk_mib","read_streams"):
        lo,hi=sp.LIMITS[k]
        w=Gtk.SpinButton.new_with_range(lo,hi,1);w.set_value(current[k]);w.set_numeric(True)
        field(extra,LABELS[k],w);widgets[k]=w
    try:
        answer=ui.wait_response(d)
        if answer not in (Gtk.ResponseType.REJECT,Gtk.ResponseType.OK):return
        result={}
        if answer==Gtk.ResponseType.OK:
            result=dict(values)
            chosen=list(STRATEGIES)[strategy.get_selected()]
            pct=int(scale.get_value())
            if chosen=="PRELOAD_PROGRESSIVE" and pct==100:chosen="PRELOAD_FULL"
            if chosen!=current["strategy"]:result["strategy"]=chosen
            if pct and pct!=current.get("preload_percent") and list(STRATEGIES)[strategy.get_selected()]=="PRELOAD_PROGRESSIVE":
                result["preload_percent"]=pct;result.pop("preload_mib",None)
            for k,w in widgets.items():
                w.update()
                if w.get_value_as_int()!=current[k]:result[k]=w.get_value_as_int()
        sp.save(state,gid=gid,scope=scope,values=result)
        manager.notify("Preferencias guardadas · sin firma ni publicación")
    finally:d.destroy()
    if gid:manager.port_details(gid)
    return True


def choose_build(manager,cfg,*,importing=False,gid=None):
    """One explicit recipe selection; cancellation never changes preferences."""
    ui=sys.modules[type(manager).__module__]
    Gtk,Adw=ui.Gtk,ui.Adw
    d=Gtk.Dialog(title="Preparar imagen SquashFS" if importing else "Construcción SquashFS",
                 transient_for=manager.root,modal=True)
    d.set_default_size(580,420)
    d.add_button("Cancelar",Gtk.ResponseType.CANCEL)
    reset=d.add_button("Restablecer",Gtk.ResponseType.REJECT)
    d.add_button("Continuar" if importing else "Guardar",Gtk.ResponseType.OK).add_css_class("suggested-action")
    b=ui.margin(ui.box(),18);d.get_content_area().append(ui.scroll(b))
    group=Adw.PreferencesGroup(title="Imagen común NG / NE",
        description="LZ4 normal y 128 KiB recomendados. La imagen anterior se conserva.")
    b.append(group)
    algorithms=["none","lz4"];sizes=list(sp.COMMON_BLOCKS)
    algo=Gtk.DropDown.new_from_strings(["Sin compresión","LZ4 normal"])
    block=Gtk.DropDown.new_from_strings([str(v//1024)+" KiB" for v in sizes])
    # Never silently reinterpret unsupported legacy settings.
    valid=cfg["compression"] in algorithms and cfg["block_bytes"] in sizes and cfg["level"] is None
    algo.set_selected(algorithms.index(cfg["compression"]) if valid else Gtk.INVALID_LIST_POSITION)
    block.set_selected(sizes.index(cfg["block_bytes"]) if valid else Gtk.INVALID_LIST_POSITION)
    def field(title,subtitle,w):
        row=Adw.ActionRow(title=title,subtitle=subtitle,use_markup=False)
        w.set_valign(Gtk.Align.CENTER);row.add_suffix(w);group.add(row)
    field("Compresión","Compatibilidad común · ZSTD y LZ4 HC no homologados",algo)
    field("Tamaño de bloque","Distribución: 4 MiB · DM-Verity: 4 KiB",block)
    b.append(ui.label("Se verificará la configuración real de los dos kernels antes de construir. La compatibilidad del motor se comprueba por separado.","dim-label"))
    if importing:b.append(ui.label("Después podrás ajustar los perfiles NG/NE y completar la ficha sin reconstruir la imagen.","dim-label"))
    if not valid:b.append(ui.label("La receta anterior no pertenece a las opciones comunes. Elige explícitamente una nueva.","warning"))
    try:
        while True:
            reply=ui.wait_response(d)
            if reply==Gtk.ResponseType.REJECT:
                if not importing:return ("reset",None)
                algo.set_selected(algorithms.index(sp.COMMON_BUILD_DEFAULTS["compression"]))
                block.set_selected(sizes.index(sp.COMMON_BUILD_DEFAULTS["block_bytes"]))
                continue
            if reply!=Gtk.ResponseType.OK:return None
            if algo.get_selected()>=len(algorithms) or block.get_selected()>=len(sizes):continue
            return ("select",sp.common_build_settings(dict(compression=algorithms[algo.get_selected()],
                          level=None,block_bytes=sizes[block.get_selected()])))
    finally:d.destroy()


def build_editor(manager,gid=None):
    cfg=sp.effective_build(sp.load(manager.jobs.state),gid)
    selection=choose_build(manager,cfg,gid=gid)
    if selection is None:return
    action,recipe=selection
    if action=="reset":sp.save(manager.jobs.state,gid=gid,reset_build=True)
    elif recipe!=cfg:sp.save(manager.jobs.state,gid=gid,build=recipe)
    else:return
    manager.notify("Configuración guardada. Ninguna imagen modificada.")
    if gid:manager.port_details(gid)


def describe(manager,gid):
    doc=sp.load(manager.jobs.state);p=doc["ports"].get(gid,{})
    lines=[]
    for target in (sp.NG,sp.NE):
        v=sp.effective(doc,gid,target)
        lines.append(f'{target} · {STRATEGIES[v["strategy"]]} · {strategy_summary(v)} · Velocidad adaptativa automática (laboratorio)')
        lines.append(f'Lectura anticipada {v["read_ahead_mib"]} MiB · Fragmento {v["read_chunk_mib"]} MiB · Flujos {v["read_streams"]}')
        overrides=p.get("common",{})|p.get(target,{})
        lines.append("Ajustes propios: "+(", ".join(f"{LABELS[k]}: {overrides[k]}" for k in sorted(overrides) if k in LABELS) or "ninguno"))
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
        card.append(ui.label("Velocidad adaptativa máxima · laboratorio","dim-label"))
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
    action(g,"Valores comunes NG / NE","Ajustes compartidos NG/NE","preferences-system-symbolic",lambda:edit(manager,gid,"common"))
    action(g,"Consultar perfiles firmados","Verifica el descriptor y su historial local; no consulta el dispositivo","document-properties-symbolic",lambda:inspect_profiles(manager,gid))
    action(g,"Generar borrador simple","Sin reconstruir la imagen ni firmar","document-new-symbolic",lambda:manager.simple_port_draft(gid))
    action(g,"Preparar revisión experimental","Sin firma · compatibilidad Cloud pendiente","document-save-symbolic",lambda:manager.sign_simple_profile(gid))
    resources=group("Recursos e integridad")
    cfg=sp.effective_build(doc,gid)
    audit=view.get("image_audit")
    if audit and base and audit["sha256"]!=base["image"]["sha256"]:audit=None
    status=sp.rebuild_required(audit,cfg)
    actual=("Imagen: "+("sin compresión" if audit["uncompressed_inodes"] and audit["uncompressed_data"] else audit["compressor"])+f' · {audit["block_bytes"]//1024} KiB') if audit else "Imagen: pendiente de inspección"
    subtitle=f'Receta configurada: {cfg["compression"]} · {cfg["block_bytes"]//1024} KiB\n{actual}\n'+("Reconstrucción requerida para aplicar receta" if status is True else "Compresión y bloques coinciden" if status is False else "Reconstrucción: sin determinar")
    action(resources,"Configuración SquashFS",subtitle,"package-x-generic-symbolic",lambda:build_editor(manager,gid))
    action(resources,"Inspeccionar imagen SquashFS","Comprueba SHA-256 y superblock local, sin reconstrucción","document-properties-symbolic",lambda:inspect_image(manager,gid))
    if gid==GALAXY_ID:
        action(resources,"Verificar imagen existente","Integridad y DM-Verity del piloto","emblem-ok-symbolic",lambda:manager.port_config("port-galaxy-check"))
        manifest=Adw.ExpanderRow(title="Manifiesto piloto",subtitle="Preparación y firma local",use_markup=False)
        resources.add(manifest)
        action(manifest,"Preparar manifiesto local","","document-new-symbolic",lambda:manager.native_action("native-draft"))
        action(manifest,"Firma nativa local","","document-save-symbolic",lambda:manager.native_action("native-release"))
    advanced=Adw.ExpanderRow(title="Diagnóstico y optimización",subtitle="Opcional · análisis y evidencias",use_markup=False)
    resources.add(advanced)
    action(advanced,"Firma local compatible anterior","Solo contrato legado; no activa la velocidad máxima nueva","document-save-symbolic",lambda:manager.sign_legacy_profile(gid))
    action(advanced,"Analizar bloques y generar perfil","","system-run-symbolic",manager.port_profile)
    action(advanced,"Importar evidencias y optimizar","","document-open-symbolic",lambda:manager.port_config("port-evidence-cycle"))
    tech=Adw.ExpanderRow(title="Información técnica",subtitle="Identidad y parámetros efectivos",use_markup=False)
    resources.add(tech)
    row=manager.library.games[gid]
    for title,value in (("Identificador",gid),("Revisión de recursos",row["resource_revision"]),("Configuración local",describe(manager,gid))):
        info=Adw.ActionRow(title=title,subtitle=str(value),use_markup=False);tech.add_row(info)
    panel.append(ui.label("Homologación física pendiente · El estado de ejecución del dispositivo no se deduce de una firma local.","dim-label"))


def inspect_image(manager,gid):
    from gaming_manager_port_tasks import GALAXY_ID,GALAXY_SHA,GALAXY_BYTES
    ui=sys.modules[type(manager).__module__]
    base=manager.port_views.get(gid,{}).get("base")
    identity=base["image"] if base else {"sha256":GALAXY_SHA,"bytes":GALAXY_BYTES} if gid==GALAXY_ID else None
    if identity is None:raise ValueError("Consulta primero el descriptor autenticado")
    path=manager.choose_path(title="Imagen SquashFS local")
    if not path:return
    manager.notify("Verificando imagen local…")
    future=manager.pool.submit(sp.verified_image_audit,path,identity)
    def done():
        if not future.done():return True
        def display():
            audit=future.result()
            manager.port_views.setdefault(gid,{})["image_audit"]=audit
            if manager.selected==gid:manager.port_details(gid)
            manager.notify("Superblock e identidad verificados")
        manager.guarded(display)
        return False
    ui.GLib.timeout_add(200,done)
