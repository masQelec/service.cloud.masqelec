#!/usr/bin/env python3
"""Gaming Manager Premium — único frontend GTK4 / libadwaita."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from collections import Counter
from datetime import datetime
import io
import json
import os
from pathlib import Path
import tempfile
from lib import gaming_catalog as c
from lib.gaming_catalog_runtime import read_handoff
from gaming_manager_operations import image_data
from gaming_manager_ui import parse_editor_fields, provider_choices
import gaming_manager_workspace as workspace
import gaming_manager_preferences as prefs
from gaming_manager_desktop_model import Library, STATUS, TASKS, PORT_TASKS, import_review
from gaming_manager_queue import PersistentJobs

PAGE = 48
PLATFORMS = {"gba":"Game Boy Advance","gb":"Game Boy","gbc":"Game Boy Color",
 "nes":"Nintendo NES","snes":"Super Nintendo","n64":"Nintendo 64","nds":"Nintendo DS",
 "3ds":"Nintendo 3DS","gc":"GameCube","wii":"Wii","megadrive":"Mega Drive","genesis":"Mega Drive",
 "mastersystem":"Master System","gamegear":"Game Gear","segacd":"Mega CD","sega32x":"Sega 32X",
 "psx":"PlayStation","ps2":"PlayStation 2","psp":"PSP","dreamcast":"Dreamcast","saturn":"Saturn",
 "pcengine":"PC Engine","neogeo":"Neo Geo","arcade":"Arcade","mame":"MAME","fbneo":"FBNeo","ports":"Ports"}
LABELS={"title":"Título","description":"Descripción","developer":"Desarrollador","publisher":"Editor",
        "genre":"Género","release_date":"Fecha","players":"Jugadores","rating":"Valoración",
        "region":"Región","language":"Idioma del juego"}
def platform_name(value):
    return PLATFORMS.get(value,value.upper())

JOB_LABELS = {"QUEUED": "En cola", "RUNNING": "En curso", "DONE": "Completada",
              "FAILED": "Bloqueada", "CANCELLED": "Cancelada", "INTERRUPTED": "Interrumpida"}
PLAN_LABELS = {"NEW": "Nuevo", "IDENTICAL": "Idéntico", "CONFLICT": "Conflicto",
               "REVIEW_DEPENDENCIES": "Revisar dependencias", "REVIEW_FORMAT": "Revisar formato"}


def human_bytes(n):
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if n < 1024 or unit == "TiB":
            return f"{n:.1f} {unit}"
        n /= 1024


def options():
    home = Path.home()
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--dist", type=Path, default=home/"GitHub/cloud.masqelec")
    p.add_argument("--ref", default="a03f8048529df7ecb44c88a23c1fc22c50222ae0")
    p.add_argument("--public-key", type=Path, default=home/".config/masqelec/gaming-producer/navigation-public.pem")
    p.add_argument("--stage", type=Path)
    p.add_argument("--database", type=Path)
    p.add_argument("--planner", type=Path, default=home/"GitHub/skyscraper/tools/gamingcloud-planner.py")
    p.add_argument("--worker", type=Path, default=home/"GitHub/skyscraper/tools/gamingcloud-worker.py")
    p.add_argument("--state", type=Path, default=home/".local/state/masqelec/gaming-manager")
    p.add_argument("--persistent",action="store_true",help=argparse.SUPPRESS)
    p.add_argument("--smoke",action="store_true",help="Abrir y verificar la interfaz sin operaciones de escritura")
    p.add_argument("--check", action="store_true", help="Validate library and count rows without GUI")
    return p.parse_args()


def gtk():
    import gi
    gi.require_version("Gtk","4.0")
    gi.require_version("Adw","1")
    from gi.repository import Gtk, Adw, GLib, Gio, Gdk, GdkPixbuf
    return Gtk, Adw, GLib, Gio, Gdk, GdkPixbuf

# Lazy import permits CLI --check and headless backend regressions.
Gtk=Adw=GLib=Gio=Gdk=GdkPixbuf=None

def init_gtk():
    global Gtk,Adw,GLib,Gio,Gdk,GdkPixbuf
    Gtk,Adw,GLib,Gio,Gdk,GdkPixbuf=gtk()
    Adw.init()

def box(vertical=True, spacing=12):
    return Gtk.Box(orientation=Gtk.Orientation.VERTICAL if vertical else Gtk.Orientation.HORIZONTAL,spacing=spacing)

def label(text="",css=None):
    w=Gtk.Label(label=str(text),xalign=0,wrap=True,selectable=False)
    if css: w.add_css_class(css)
    return w

def themed_image(icon):
    from gaming_manager_appearance import themed_image as image
    return image(Gtk,Gdk,icon)

def button(text, cb, icon=None, accent=False):
    w=Gtk.Button()
    if icon:
        b=box(False,7); b.append(themed_image(icon)); b.append(label(text)); w.set_child(b)
    else: w.set_label(text)
    if accent: w.add_css_class("suggested-action")
    w.connect("clicked",lambda *_: cb())
    return w

def margin(w,n=20):
    for side in ("top","bottom","start","end"): getattr(w,"set_margin_"+side)(n)
    return w

def scroll(w):
    s=Gtk.ScrolledWindow(); s.set_policy(Gtk.PolicyType.NEVER,Gtk.PolicyType.AUTOMATIC)
    s.set_child(w); s.set_vexpand(True); return s

def clear(w):
    while w.get_first_child(): w.remove(w.get_first_child())

def entry(value=""):
    w=Gtk.Entry(); w.set_text(str(value)); w.set_hexpand(True); return w

def textview(text="",editable=False):
    w=Gtk.TextView(editable=editable,wrap_mode=Gtk.WrapMode.WORD_CHAR)
    w.get_buffer().set_text(text); return w

def read_text(w):
    b=w.get_buffer(); return b.get_text(b.get_start_iter(),b.get_end_iter(),True)

def wait_response(dialog):
    result=[]; loop=GLib.MainLoop()
    def response(_d,r):
        result.append(r); loop.quit()
    dialog.connect("response",response)
    dialog.show()
    if not result: loop.run()
    return result[0]

def native_picker(parent, *, directory=False, title="Seleccionar archivo", initialdir=None, images=False):
    d=Gtk.FileChooserNative.new(title,parent,Gtk.FileChooserAction.SELECT_FOLDER if directory else Gtk.FileChooserAction.OPEN,"Seleccionar","Cancelar")
    if initialdir and Path(initialdir).is_dir(): d.set_current_folder(Gio.File.new_for_path(str(initialdir)))
    if images:
        f=Gtk.FileFilter(); f.set_name("Imágenes")
        for suffix in ("png","jpg","jpeg","webp"): f.add_suffix(suffix)
        d.add_filter(f)
    try:
        if wait_response(d)==Gtk.ResponseType.ACCEPT:
            file=d.get_file(); return file.get_path() if file else None
        return None
    finally: d.destroy()

class App:
    """One native window; all mutations continue through durable worker requests."""
    def __init__(self, application,args):
        self.args=args; self.jobs=PersistentJobs(args.state)
        self.workspace=workspace.read(self.jobs.state)
        self.library=None; self.pending_load=None; self.pool=ThreadPoolExecutor(max_workers=2)
        self.images=ThreadPoolExecutor(max_workers=2); self.image_epoch=0
        self.image_jobs=[]; self.selected=None; self.port_gid=None; self.port_panel=None; self.port_views={}; self.page=0; self.ids=[]
        self.plan_rows=[]; self.plan_path=None; self.plan_sha=None; self.job_id=None
        self.signed=None; self.remote_verified=None; self.pending_signature=None; self.signature_dirty=True
        self.editor_windows={}; self.closed=False; self.preferences=prefs.load(self.jobs.state)
        self.root=Adw.ApplicationWindow(application=application,title="masQelec Gaming Manager",default_width=1320,default_height=820)
        self.root.connect("close-request",self.close)
        self.toast=Adw.ToastOverlay(); self.root.set_content(self.toast)
        outer=box(spacing=0); self.toast.set_child(outer)
        header=Adw.HeaderBar(); header.set_title_widget(Adw.WindowTitle(title="Gaming Manager",subtitle="masQelec · GamingCloud"))
        outer.append(header)
        body=box(False,0); body.set_vexpand(True); outer.append(body)
        side=box(spacing=10); side.set_size_request(210,-1); side.add_css_class("navigation-sidebar")
        side.append(margin(label("Gaming Manager","title-3"),12))
        self.nav=Gtk.ListBox(selection_mode=Gtk.SelectionMode.SINGLE); self.nav.add_css_class("navigation-sidebar"); side.append(self.nav)
        self.stack=Gtk.Stack(); self.stack.set_hexpand(True); self.stack.set_vexpand(True)
        self.pages={}
        for name,title,icon in [
            ("library","Biblioteca","view-grid-symbolic"),
            ("import","Importar","folder-download-symbolic"),("catalog","Catálogo","document-send-symbolic"),
            ("tasks","Tareas","view-list-symbolic"),("settings","Configuración","preferences-system-symbolic")]:
            row=Gtk.ListBoxRow(); row.page=name; line=margin(box(False,12),11)
            line.append(themed_image(icon)); line.append(label(title)); row.set_child(line); self.nav.append(row)
            page=margin(box(),24); self.pages[name]=page; self.stack.add_named(page,name)
        self.nav.connect("row-selected",lambda _l,r:self.stack.set_visible_child_name(r.page) if r else None)
        body.append(side); body.append(Gtk.Separator(orientation=Gtk.Orientation.VERTICAL)); body.append(self.stack)
        self.footer=margin(label("Verificando biblioteca…","dim-label"),8); outer.append(self.footer)
        self.build_library(); self.build_import(); self.build_catalog(); self.build_tasks(); self.build_settings()
        from gaming_manager_appearance import DesktopAppearance
        self.appearance=DesktopAppearance(Gtk,Adw,Gio,GLib,self.root.get_display(),self.appearance_updated)
        self.nav.select_row(self.nav.get_row_at_index(0))
        self.load_library(); self.refresh_jobs()
        self.timer=GLib.timeout_add(350,self.poll)

    def navigate(self,name):
        self.nav.select_row(self.nav.get_row_at_index(list(self.pages).index(name)))

    def notify(self,msg):
        self.toast.add_toast(Adw.Toast.new(str(msg)[:500]))

    def ask(self,title,body,*,value=None,choices=None,confirm="Continuar",parent=None):
        d=Gtk.Dialog(title=title,transient_for=parent or self.root,modal=True)
        d.add_button("Cancelar",Gtk.ResponseType.CANCEL); d.add_button(confirm,Gtk.ResponseType.OK)
        area=d.get_content_area(); content=margin(box(),16); area.append(content); content.append(label(body))
        w=None
        if choices is not None:
            w=Gtk.DropDown.new_from_strings(list(choices)); content.append(w)
        elif value is not None:
            w=entry(value); content.append(w); w.connect("activate",lambda *_:d.response(Gtk.ResponseType.OK))
        d.set_default_response(Gtk.ResponseType.OK)
        try:
            if wait_response(d)!=Gtk.ResponseType.OK: return None
            if choices is not None: return choices[w.get_selected()]
            return w.get_text() if w is not None else True
        finally: d.destroy()

    def authorize(self,title,body,word):
        return self.ask(title,body+"\nEscribe "+word+" para confirmar.",value="",confirm=word)==word

    def choose_path(self,**kwargs): return native_picker(self.root,**kwargs)
    def title(self,page,title,subtitle):
        page.append(label(title,"title-1")); page.append(label(subtitle,"dim-label"))
    def buttons(self,parent,items):
        bar=box(False,8)
        for t,cb,icon,accent in items: bar.append(button(t,cb,icon,accent))
        parent.append(bar)
    def build_library(self):
        p=self.pages["library"]; self.title(p,"Biblioteca","Explora y edita el catálogo de juegos")
        self.metrics=box(False,12); p.append(self.metrics)
        self.summary=label("Cargando…","dim-label"); p.append(self.summary)
        filters=box(False,8); p.append(filters)
        self.query=Gtk.SearchEntry(); self.query.set_property("placeholder-text","Buscar juegos…"); self.query.set_hexpand(True); filters.append(self.query)
        self.platform=Gtk.DropDown.new_from_strings(["Todas las plataformas"]); filters.append(self.platform)
        self.status_filter=Gtk.DropDown.new_from_strings(["Todos los estados",*STATUS.values()]); filters.append(self.status_filter)
        self.list_mode=Gtk.ToggleButton(tooltip_text="Alternar lista y cuadrícula"); self.list_mode.set_child(themed_image("view-list-symbolic")); self.list_mode.set_active(True); filters.append(self.list_mode)
        self.missing=Gtk.CheckButton(label="Sin imágenes"); filters.append(self.missing)
        for w,signal in ((self.query,"search-changed"),(self.platform,"notify::selected"),(self.status_filter,"notify::selected"),(self.missing,"toggled"),(self.list_mode,"toggled")):
            w.connect(signal,lambda *_:self.filter())
        self.platform_ids=[]
        panel=Gtk.Paned(orientation=Gtk.Orientation.HORIZONTAL,wide_handle=True); panel.set_vexpand(True); p.append(panel)
        self.cards=Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE,max_children_per_line=6,min_children_per_line=1,column_spacing=10,row_spacing=10)
        self.cards.set_valign(Gtk.Align.START); sc=scroll(self.cards); sc.set_hexpand(True); panel.set_start_child(sc); panel.set_resize_start_child(True); panel.set_shrink_start_child(False)
        self.detail=box(); self.detail.set_size_request(350,-1); panel.set_end_child(scroll(self.detail)); panel.set_position(490); panel.set_shrink_end_child(False)
        self.page_label=label(""); bar=box(False); p.append(bar)
        bar.append(button("Anterior",lambda:self.turn(-1),"go-previous-symbolic")); bar.append(self.page_label)
        bar.append(button("Siguiente",lambda:self.turn(1),"go-next-symbolic"))
        self.buttons(p,[("Añadir juegos",lambda:self.navigate("import"),"list-add-symbolic",True),
            ("Completar datos",lambda:self.scrape_repair(True),"system-search-symbolic",False),
            ("Preparar catálogo",lambda:self.guarded(self.catalog),"document-new-symbolic",False),
            ("Firmar candidato",lambda:self.guarded(self.seal),"emblem-ok-symbolic",False),
            ("Publicar",lambda:self.guarded(self.publish_catalog),"document-send-symbolic",False)])
        self.show_detail()
    def load_library(self):
        if self.pending_load is not None: return
        current=workspace.read(self.jobs.state)
        self.workspace=current
        self.signed=None; self.remote_verified=None
        fields=(current["dist"],current["ref"],current["public-key"],current["stage"],current["database"]) if current else (self.args.dist,self.args.ref,self.args.public_key,self.args.stage,self.args.database)
        def verify():
            lib=Library.load(*fields[:3],fields[3] or None,fields[4] or None)
            active=current or workspace.activate(self.jobs.state,None,*fields)
            if workspace.read(self.jobs.state)!=active or lib.manifest["generation"]!=active["generation"]: raise ValueError("WORKSPACE_CHANGED")
            return lib,active
        self.pending_load=self.pool.submit(verify)
    def loaded(self):
        self.platform_ids=sorted({r["platform"] for r in self.library.games.values()})
        self.platform.set_model(Gtk.StringList.new(["Todas las plataformas",*[platform_name(p) for p in self.platform_ids]]))
        self.platform.set_selected(0)
        clear(self.metrics)
        counts=self.library.counts()
        for title,n,icon,style in (
            ("Juegos",len(self.library.games),"view-grid-symbolic","accent"),
            ("Fichas completas",counts["READY"],"emblem-ok-symbolic","success"),
            ("Fichas incompletas",counts["INCOMPLETE"],"dialog-warning-symbolic","warning"),
            ("Ports",counts["NATIVE"],"applications-games-symbolic","accent"),
            ("Otros",len(self.library.games)-counts["READY"]-counts["INCOMPLETE"]-counts["NATIVE"],"view-list-symbolic","dim-label")):
            card=box(False,10); card.add_css_class("card"); card.set_hexpand(True)
            image=themed_image(icon);image.set_pixel_size(28);image.add_css_class(style);card.append(margin(image,10))
            stats=margin(box(spacing=3),10);stats.append(label(f"{n:,}".replace(",","."),"title-2"));stats.append(label(title,"dim-label"));card.append(stats);self.metrics.append(card)
        self.signature_dirty=True; self.signed=None; self.remote_verified=None
        self.summary.set_text(f'Revisión {self.library.manifest["revision"]} · '+("Candidato local" if self.library.stage else "Base Git autenticada"))
        self.port_views.clear(); self.filter(); self.refresh_catalog()
        for k,w in self.source_fields.items(): w.set_text(self.workspace[k])
    def filter(self):
        if not self.library: return
        idx=self.platform.get_selected(); st=self.status_filter.get_selected()
        ids=self.library.select(self.query.get_text(),self.platform_ids[idx-1] if 0<idx<=len(self.platform_ids) else "",list(STATUS)[st-1] if 0<st<=len(STATUS) else "",self.missing.get_active())
        # Deferred SearchEntry signals after task navigation must not reset its page.
        if ids!=self.ids:self.page=0
        self.ids=ids;self.render_cards()
    def turn(self,delta):
        self.page=max(0,min(self.page+delta,max(0,(len(self.ids)-1)//PAGE))); self.render_cards()
    def picture(self,width,height):
        p=Gtk.Picture(); p.set_size_request(width,height); p.set_content_fit(Gtk.ContentFit.CONTAIN); return p
    def queue_image(self,picture,gid,role="cover",size=(180,220)):
        lib=self.library; epoch=self.image_epoch
        for item in self.image_jobs[:]:
            if item[1] is picture: item[0].cancel(); self.image_jobs.remove(item)
        picture.set_paintable(None)
        def decode():
            from PIL import Image
            raw=lib.image(gid,role)
            if not raw: return None
            with Image.open(io.BytesIO(raw)) as im:
                if im.width*im.height>32000000 or getattr(im,"n_frames",1)!=1: raise ValueError("IMAGE_LIMIT")
                im.thumbnail(size); out=io.BytesIO(); im.convert("RGBA").save(out,format="PNG"); return out.getvalue()
        f=self.images.submit(decode); self.image_jobs.append((f,picture,epoch))
    def render_cards(self):
        self.image_epoch+=1
        for f,_,_ in self.image_jobs: f.cancel()
        self.image_jobs=[]; clear(self.cards); self.card_buttons={}
        page_ids=self.ids[self.page*PAGE:(self.page+1)*PAGE]
        if self.selected not in page_ids:self.selected=page_ids[0] if page_ids else None
        list_mode=self.list_mode.get_active(); self.cards.set_max_children_per_line(1 if list_mode else 6)
        self.page_label.set_text(f"{len(self.ids)} juegos · {self.page+1}/{max(1,(len(self.ids)+PAGE-1)//PAGE)}")
        for gid in page_ids:
            row=self.library.games[gid]; card=box(not list_mode,6); card.set_size_request(140 if not list_mode else 300,-1)
            if "cover" in row["images"]:
                pic=self.picture(48 if list_mode else 136,48 if list_mode else 165);card.append(pic)
                self.queue_image(pic,gid,size=(140,180))
            else:
                pic=themed_image("applications-games-symbolic");pic.set_pixel_size(48)
                pic.set_size_request(48 if list_mode else 136,48 if list_mode else 165);card.append(pic)
            info=box(spacing=3); info.append(label(row["title"],"heading")); info.append(label(platform_name(row["platform"])+" · "+self.library.display_status(gid),"dim-label")); card.append(info)
            b=Gtk.Button(child=margin(card,8)); b.add_css_class("card"); b.connect("clicked",lambda _b,g=gid:self.select_game(g)); self.cards.append(b);self.card_buttons[gid]=b
            if gid==self.selected:b.add_css_class("suggested-action")
        if self.selected not in self.ids: self.selected=None
        self.show_detail()
    def select_game(self,gid):
        for g,b in self.card_buttons.items():
            if g==gid:b.add_css_class("suggested-action")
            else:b.remove_css_class("suggested-action")
        self.selected=gid;self.show_detail()
    def show_detail(self):
        clear(self.detail)
        self.port_gid=None; self.port_panel=None
        if not self.library or self.selected not in self.library.games:
            self.detail.append(label("Selecciona un juego","title-3")); return
        gid=self.selected; row=self.library.games[gid]
        self.detail.append(label(row["title"],"title-2")); self.detail.append(label(platform_name(row["platform"])+" · "+self.library.display_status(gid),"dim-label"))
        content=box(False,12); self.detail.append(content)
        visuals=box(spacing=8); content.append(visuals); pic=self.picture(160,220); visuals.append(pic)
        media=box(False,4); visuals.append(media)
        for role,title,icon in (("cover","Carátula","image-x-generic-symbolic"),("logo","Logo","applications-games-symbolic"),("screenshot","Captura","camera-photo-symbolic")):
            b=Gtk.Button(tooltip_text=title);b.set_child(themed_image(icon));b.connect("clicked",lambda _b,r=role:self.queue_image(pic,gid,r,(350,240)));media.append(b)
        self.queue_image(pic,gid,size=(350,240))
        metadata=box(spacing=8);metadata.set_hexpand(True);content.append(metadata)
        for k in LABELS:
            if k not in ("title","description") and k in row:
                val=f'{float(row[k])*100:g}%' if k=="rating" else row[k]
                metadata.append(label(f"{LABELS[k]}: {val}","dim-label"))
        self.detail.append(Gtk.Separator())
        self.detail.append(label("Descripción","heading"))
        desc=label(row.get("description") or "Sin descripción");desc.set_max_width_chars(65);self.detail.append(desc)
        missing=self.library.missing_editorial(gid)
        if missing:self.detail.append(label("Datos ausentes: "+", ".join(missing),"dim-label"))
        if self.library.state(gid)!="NATIVE":
            self.detail.append(label("Historial scraper: "+STATUS[self.library.worker_state(gid)],"dim-label"))
        if self.library.state(gid)=="NATIVE":
            editorial=box(False,8)
            editorial.append(button("Editar ficha",lambda:self.edit_game(gid),"document-edit-symbolic"))
            editorial.append(button("Completar ficha",lambda:self.scrape_native(gid),"system-search-symbolic"))
            self.detail.append(editorial)
            self.port_panel=box(spacing=10);self.detail.append(self.port_panel)
            self.port_details(gid)
        else:
            self.detail.append(button("Editar ficha",self.edit_game,"document-edit-symbolic",True))
            self.detail.append(button("Buscar metadatos",self.scrape_one,"system-search-symbolic"))
            self.detail.append(button("Completar datos ausentes",self.scrape_repair,"list-add-symbolic"))
            self.detail.append(button("Manifiesto",lambda:self.guarded(self.manifests),"document-properties-symbolic"))
            self.detail.append(button("Plan de retirada",self.withdraw_plan,"edit-delete-symbolic"))
    def base_fields(self):
        if not self.library or not self.workspace or self.pending_load: raise ValueError("LIBRARY_NOT_READY")
        return {k:self.workspace[k] for k in ("dist","ref","public-key")}
    def editorial_fields(self):
        return {**self.base_fields(),"stage":self.workspace["stage"],"generation":self.workspace["generation"]}
    def candidate_fields(self):
        if not self.library or not self.library.stage: raise ValueError("Carga primero un candidato local")
        return {**self.base_fields(),"stage":self.workspace["stage"],"generation":self.workspace["generation"]}
    def submit(self,action,fields,navigate=True):
        try:
            jid=self.jobs.submit(action,fields); self.job_id=jid; self.refresh_jobs()
            if navigate: self.navigate("tasks")
            return jid
        except Exception as exc:
            from gaming_manager_diagnostics import lines
            from lib.rclone_two_mount_journal import _replace_private
            safe=lines(action,exc)
            try: _replace_private(self.jobs.state/"last-submission-diagnostic.log",safe.encode())
            except OSError: pass
            self.notify(safe); return None
    def guarded(self,cb):
        try: return cb()
        except (OSError,ValueError,KeyError,TypeError,RuntimeError) as e: self.notify(str(e))
    def select_port(self,gid):
        if not self.library or gid not in self.library.games or self.library.state(gid)!="NATIVE":
            raise ValueError("PORT_SELECTION_MISMATCH")
        self.navigate("library")
        if gid not in self.ids:
            self.query.set_text("");self.platform.set_selected(0)
            self.status_filter.set_selected(0);self.missing.set_active(False)
            self.filter()
        if gid not in self.ids:raise ValueError("PORT_SELECTION_MISMATCH")
        self.page=self.ids.index(gid)//PAGE
        self.selected=gid;self.render_cards()
    def port_details(self,gid):
        # A detached background result must never alter another game's panel.
        if (not self.library or gid!=self.selected or self.port_panel is None
                or self.library.state(gid)!="NATIVE"):return
        self.port_gid=gid;clear(self.port_panel)
        from gaming_manager_e7_ui import port_section
        port_section(self,gid,self.port_panel)
        for jid,job in sorted(self.jobs.rows.items(),key=lambda x:x[1]["created"],reverse=True):
            if job.get("status")!="DONE" or job.get("action") not in PORT_TASKS:continue
            try:
                report=prefs.result_report(self.jobs.state,jid)
                if any(report.get(k) is not False for k in ("validated","eligible_for_signing","signed","published")):continue
                request=c.decode(read_handoff(self.jobs.state/jid,"port-request.json",16384))
                if job["action"]=="port-import":
                    if (report.get("game_id")==gid and report.get("schema")=="gaming-manager-port-import/1"
                            and request.get("workspace")==self.workspace):
                        self.port_panel.append(label("Port preparado · distribución pendiente","title-3"))
                        self.port_panel.append(button("Configurar port preparado",lambda j=jid:self.guarded(lambda:self.review_prepared_port(j)),"preferences-system-symbolic"))
                        self.port_panel.append(label(f'{human_bytes(report["data_bytes"])} → {human_bytes(report["image_bytes"])}'))
                        break
                    continue
                if job["action"]=="port-profile":
                    from gaming_manager_port_analyzer import read_json
                    from lib import native_port_manifest as native
                    source=read_json(Path(request["port"]))
                    if native.sha(native.canonical(source))!=request["port_sha256"]:continue
                    prefs.port_matches(self.library,gid,source)
                    profiles=report["result"]["profile"]["descriptor_draft"]["profiles"]
                else:
                    # Historical evidence is displayed only if its authenticated context still identifies this port.
                    from lib import gaming_runtime_evidence_export as ex
                    raw=ex.private_read(Path(request["context"]),8192)
                    if c.digest(raw)!=request["context_sha256"]:continue
                    ctx=ex.decode(raw,8192)
                    if ctx["game_id"]!=gid or ctx["catalog_parent"]!=self.workspace["ref"]:
                        # Context generation may be the signed parent of the candidate; avoid claiming current profile.
                        continue
                    review=report["result"].get("review")
                    profiles=review["descriptor_draft"]["profiles"] if review else {}
                if profiles:
                    self.port_panel.append(label("Último borrador de diagnóstico · no firmado","heading"))
                    for target,profile in sorted(profiles.items()):
                        self.port_panel.append(label(f'{target} · {profile["strategy"]} · {human_bytes(profile["preload_bytes"])}'))
                    break
            except (OSError,ValueError,TypeError,KeyError):continue

    def review_prepared_port(self,jid):
        from gaming_manager_prepared_port import receipt,current,update
        from gaming_manager_simple_profiles import load,effective,NG,NE
        from gaming_manager_e7_ui import edit,STRATEGIES
        if self.jobs.rows[jid]["status"]!="DONE" or self.jobs.rows[jid]["action"]!="port-import":
            raise ValueError("PORT_REVIEW_JOB")
        report=receipt(self.jobs.state,jid);gid=report["game_id"]
        body,row=current(self.jobs.state,jid,report)
        d=Gtk.Dialog(title="Port preparado",transient_for=self.root,modal=True)
        d.set_default_size(620,520);d.add_button("Cerrar",Gtk.ResponseType.CLOSE)
        content=margin(box(),18);d.get_content_area().append(scroll(content))
        content.append(label(row["title"],"title-2"))
        content.append(label("Imagen local verificada · sin firma ni publicación","heading"))
        content.append(label(f'{human_bytes(report["data_bytes"])} → {human_bytes(report["image_bytes"])} · '+report["recipe"]["compression"].upper()+f' · {report["recipe"]["block_bytes"]//1024} KiB · DM-Verity: '+report["image"]["verity_verify"]))
        profiles=Adw.PreferencesGroup(title="Perfiles de ejecución",description="Editar sin reconstruir · borrador local");content.append(profiles)
        for target,short,response in ((NG,"NG",10),(NE,"NE",11)):
            cfg=body["profiles"].get(target)
            r=Adw.ActionRow(title=short,subtitle=(STRATEGIES[cfg["strategy"]]+" · "+human_bytes(cfg["preload_bytes"])) if cfg else "Motor no declarado para este destino",use_markup=False)
            if cfg:
                b=Gtk.Button(label="Editar");b.set_valign(Gtk.Align.CENTER);r.add_suffix(b)
                b.connect("clicked",lambda _b,n=response:d.response(n))
            profiles.add(r)
        content.append(label("Revisión del borrador: "+str(body["profile_revision"]),"dim-label"))
        content.append(button("Editar ficha",lambda:d.response(12),"document-edit-symbolic"))
        tech=Adw.ExpanderRow(title="Información técnica",use_markup=False)
        group=Adw.PreferencesGroup();group.add(tech);content.append(group)
        for title,value in (("Identidad",gid),("Motor",report["port"]["engine"]["name"]),("Variante",report["port"]["variant"]),("Imagen SHA-256",body["image"]["sha256"])):
            tech.add_row(Adw.ActionRow(title=title,subtitle=value,use_markup=False))
        content.append(label("Distribución pendiente del contrato común. No se modifica la imagen anterior.","dim-label"))
        try: answer=wait_response(d)
        finally:d.destroy()
        if answer in (10,11):
            target=NG if answer==10 else NE
            if target not in body["profiles"]:raise ValueError("PORT_REVIEW_TARGET")
            if edit(self,gid,target):
                update(self.jobs.state,jid,target=target,values=effective(load(self.jobs.state),gid,target))
                self.notify("Borrador actualizado sin reconstrucción")
        elif answer==12:
            if gid in self.library.games:
                self.select_port(gid);self.edit_game(gid)
            elif report["classification"]=="NEW":
                title=self.ask("Ficha del port","Título",value=row["title"])
                if title is None:return
                desc=self.ask("Ficha del port","Descripción",value=row["description"])
                if desc is None:return
                images={}
                for role,name in (("cover","Carátula"),("logo","Logo"),("screenshot","Captura")):
                    if self.ask("Ficha del port","¿Añadir "+name+"?"):
                        path=self.choose_path(title=name)
                        if path:images[role]=path
                update(self.jobs.state,jid,editorial={"title":title,"description":desc},images=images)
                self.notify("Ficha del borrador guardada")
        elif gid in self.library.games:self.select_port(gid)

    def simple_port_draft(self,gid):
        from gaming_manager_simple_profiles import generate_lab,load,atomic
        from gaming_manager_port_analyzer import read_json
        from lib import native_port_manifest as native
        source=self.choose_path(title="Manifiesto de recursos del port")
        if not source:return
        port=read_json(Path(source));prefs.port_matches(self.library,gid,port)
        report=self.choose_path(title="Informe report.json de la construcción SquashFS")
        if not report:return
        if gid!=self.selected:raise ValueError("PORT_SELECTION_MISMATCH")
        prefs.port_matches(self.library,gid,port)
        body=generate_lab(port,read_json(Path(report)),load(self.jobs.state),gid)
        folder=Path(tempfile.mkdtemp(prefix="profile-draft-",dir=self.jobs.state))
        atomic(folder/"descriptor-draft.json",native.canonical(body))
        self.notify("Borrador de laboratorio sin firma · "+str(folder))
        from gaming_manager_e7_ui import store_draft_view
        store_draft_view(self,gid,body)
        self.port_details(gid)
    def sign_simple_profile(self,gid):
        from gaming_manager_simple_profiles import effective,draft_lab,load,atomic
        from gaming_manager_port_tasks import base_inputs
        from lib import gaming_runtime_evidence_export as ex
        from lib import native_port_manifest as native
        from gaming_manager_preferences import pinned_public
        from gaming_manager_e7_ui import local_history,store_verified_view,store_draft_view
        path=self.choose_path(title="Configuración autenticada del descriptor existente")
        if not path:return
        req=ex.decode(ex.private_read(Path(path),16384),16384)
        req["context_sha256"]=native.sha(ex.private_read(Path(req["context"]),8192))
        port,base,ctx=base_inputs(req)
        if gid!=self.port_gid or ctx["game_id"]!=gid:raise ValueError("PORT_SELECTION_MISMATCH")
        prefs.port_matches(self.library,gid,port)
        public=pinned_public(req["public_key"])
        if public!=pinned_public(self.workspace["public-key"]):raise ValueError("PORT_PUBLIC_KEY")
        target=self.ask("Destino","Borrador experimental sin firma; contrato bilateral pendiente",choices=sorted(base["profiles"]))
        if target is None:return
        folder=self.jobs.state/"profiles-e7"/gid/base["image"]["sha256"]
        local=local_history(folder,port,base,public)
        latest=local or base
        body=draft_lab(port,latest,target,effective(load(self.jobs.state),gid,target),latest["profile_revision"]+1)
        folder=Path(tempfile.mkdtemp(prefix="profile-lab-",dir=self.jobs.state))
        atomic(folder/"descriptor-lab-unsigned.json",native.canonical(body))
        store_verified_view(self,gid,base,ctx,local)
        store_draft_view(self,gid,body)
        self.notify("Borrador experimental sin firma · "+str(folder))
        self.port_details(gid)
    def sign_legacy_profile(self,gid):
        from gaming_manager_simple_profiles import effective,sign_revision,NG,NE,load
        from gaming_manager_port_tasks import base_inputs
        from lib import gaming_runtime_evidence_export as ex
        from lib import native_port_manifest as native
        from gaming_manager_preferences import pinned_public
        path=self.choose_path(title="Configuración autenticada del descriptor existente")
        if not path:return
        req=ex.decode(ex.private_read(Path(path),16384),16384)
        req["context_sha256"]=native.sha(ex.private_read(Path(req["context"]),8192))
        port,base,ctx=base_inputs(req)
        if gid!=self.port_gid or ctx["game_id"]!=gid:raise ValueError("PORT_SELECTION_MISMATCH")
        prefs.port_matches(self.library,gid,port)
        if pinned_public(req["public_key"])!=pinned_public(self.workspace["public-key"]):raise ValueError("PORT_PUBLIC_KEY")
        target=self.ask("Destino","Revisión actual: "+str(base["profile_revision"]),choices=sorted(base["profiles"]))
        if target is None:return
        values=effective(load(self.jobs.state),gid,target)
        if not self.authorize("Firma de perfil local","Contrato ANTERIOR: conserva límite de fondo legado, no activa velocidad máxima nueva. No se publica.","FIRMAR"):return
        folder=self.jobs.state/"profiles-e7"/gid/base["image"]["sha256"]
        folder.mkdir(parents=True,mode=0o700,exist_ok=True)
        history=[]
        while self.ask("Historial de perfiles","¿Añadir otra revisión firmada anterior para evitar reutilizar su número?",choices=["No","Sí"])=="Sí":
            previous=self.choose_path(title="Descriptor firmado histórico")
            if not previous:return
            history.append(Path(previous))
        result,new,digest=sign_revision(folder,port,base,target,values,self.signing_key(),pinned_public(req["public_key"]),historical=history,use_latest=True)
        self.notify("Perfil local firmado · revisión "+str(new["profile_revision"])+" · "+result.name)
        from gaming_manager_e7_ui import store_verified_view
        store_verified_view(self,gid,base,ctx,new)
        self.port_details(gid)
    def port_profile(self):
        from gaming_manager_port_tasks import profile_request
        from gaming_manager_port_analyzer import read_json
        gid=self.port_gid
        port=self.choose_path(title="Manifiesto de recursos del port")
        if not port: return
        prefs.port_matches(self.library,gid,read_json(Path(port)))
        bundle=self.choose_path(directory=True,title="Carpeta SquashFS preparada")
        if not bundle: return
        if gid!=self.port_gid:raise ValueError("PORT_SELECTION_MISMATCH")
        prefs.port_matches(self.library,gid,read_json(Path(port)))
        self.submit("port-profile",{"request":profile_request(port,bundle,self.preferences["reference_link_bps"])})
    def port_config(self,action):
        from gaming_manager_port_tasks import pinned_request, MAX_REQUEST, base_inputs
        from lib import gaming_runtime_evidence_export as ex
        path=self.choose_path(title="Configuración autenticada de este port")
        if not path: return
        req=pinned_request(action,ex.decode(ex.private_read(Path(path),MAX_REQUEST),MAX_REQUEST))
        port,_,ctx=base_inputs(req)
        if ctx["game_id"]!=self.port_gid: raise ValueError("PORT_SELECTION_MISMATCH")
        prefs.port_matches(self.library,self.port_gid,port)
        self.submit(action,{"request":req})
    def native_action(self,action):
        from gaming_manager_port_tasks import GALAXY_ID
        if self.port_gid!=GALAXY_ID: raise ValueError("NATIVE_PILOT_ONLY")
        inventory=self.choose_path(title="Inventario acreditado del piloto")
        if not inventory: return
        if action=="native-draft": self.submit(action,{"inventory":inventory}); return
        key=self.signing_key()
        if self.authorize("Firma local","No activa ni publica el catálogo.","FIRMAR"):
            self.submit(action,{**self.base_fields(),"inventory":inventory,"signing-key":key,"state":self.jobs.state,"stage":self.workspace["stage"],"generation":self.workspace["generation"],"approved":True})
    def input_row(self,parent,title,value="",directory=None):
        row=box(False,8); row.append(label(title)); w=entry(value); row.append(w)
        if directory is not None:
            def pick():
                p=native_picker(self.root,directory=directory,initialdir=w.get_text())
                if p: w.set_text(p)
            row.append(button("",pick,"folder-open-symbolic"))
        parent.append(row); return w
    def build_import(self):
        p=self.pages["import"]; self.title(p,"Importar juegos","Analiza los archivos y revisa el plan antes de transferirlos")
        self.source=self.input_row(p,"Origen",directory=True)
        self.import_platform=self.input_row(p,"Plataforma (opcional)")
        self.buttons(p,[("Analizar",lambda:self.guarded(self.plan),"system-search-symbolic",True),("Abrir plan",lambda:self.guarded(self.open_plan),"folder-open-symbolic",False),("Importar port",lambda:self.guarded(self.plan_port),"applications-games-symbolic",False)])
        self.plan_summary=label("Sin plan"); p.append(self.plan_summary)
        self.plan_view=textview(); p.append(scroll(self.plan_view))
        p.append(button("Importar plan revisado",lambda:self.guarded(self.import_approved),"document-save-symbolic",True))
    def plan(self): self.submit("plan",{"source":self.source.get_text(),"platform":self.import_platform.get_text().strip().lower()})
    def plan_port(self):
        from gaming_manager_port_import import request
        from gaming_manager_simple_profiles import load,effective_build,common_build_settings
        from gaming_manager_kernel_configs import resolve
        from lib import gaming_native_navigation as nn
        from gaming_manager_port_analyzer import read_json
        self.base_fields()
        pointer=dict(self.workspace)
        folder=self.choose_path(directory=True,title="Carpeta local del port adaptado (gamedata y embedded)")
        if not folder:return
        existing=[g for g in self.library.games if self.library.state(g)=="NATIVE"]
        choices=["Nuevo / actualización con manifiesto"]+[
            self.library.games[g]["title"]+" · "+g for g in existing]
        mode=self.ask("Identidad del port","Conservar identidad existente o usar los datos de adaptación",choices=choices)
        if mode is None:return
        spec=None
        if mode==choices[0]:
            path=self.choose_path(title="Manifiesto de adaptación port-spec.json")
            if not path:return
            spec=read_json(Path(path))
            gid=nn.game_id(self.library.manifest["library"],spec["port_id"],spec["variant"])
        else:gid=existing[choices.index(mode)-1]
        from gaming_manager_e7_ui import choose_build
        settings=load(self.jobs.state)
        choice=choose_build(self,effective_build(settings,gid),importing=True,gid=gid)
        if choice is None:return
        recipe=common_build_settings(choice[1])
        try:
            configs=resolve(self.jobs.state,recipe)
        except (OSError,ValueError,TypeError,KeyError) as exc:
            self.ask("Configuración inicial de ports",
                     "No se han podido verificar los kernels NG y NE. Ve a Configuración → Ports nativos → Configurar kernels una sola vez.\n"+str(exc))
            return
        if self.workspace!=pointer:raise ValueError("WORKSPACE_CHANGED")
        if not self.authorize("Preparar port","Se leerán los recursos locales y se creará una imagen verificada independiente. No se subirá ni reemplazará nada. Los perfiles se guardarán como borrador sin firma.\n"+recipe["compression"].upper()+" · "+str(recipe["block_bytes"]//1024)+" KiB","PREPARAR"):return
        req=request(folder,pointer,self.library.manifest["library"],gid,spec,configs,settings,recipe,None)
        if self.submit("port-import",{"request":req}):
            from gaming_manager_simple_profiles import save
            save(self.jobs.state,gid=gid,build=recipe)
    def open_plan(self):
        p=self.choose_path(directory=True,title="Resultado del plan")
        if p: self.load_plan(Path(p))
    def load_plan(self,path):
        self.plan_path=None; self.plan_rows=[]; self.plan_sha=None
        rows,counts,sha=import_review(path); self.plan_path=Path(path)/"plan.json"; self.plan_rows=rows; self.plan_sha=sha
        self.plan_summary.set_text(" · ".join(f"{PLAN_LABELS[k]}: {v}" for k,v in sorted(counts.items()))+f" · SHA-256 {sha[:16]}…")
        lines=[f'{PLAN_LABELS[r["state"]]} · {r["destination"]} · {human_bytes(r["size"])}' for r in rows[:5000]]
        if (Path(path)/"review.json").is_file():
            report=c.decode(read_handoff(Path(path),"review.json",8*1024**2))
            lines+=["Archivos excluidos del plan:"]+[f'{r["source"]}: {r["reason"]}' for r in report["items"][:100]]
        self.plan_view.get_buffer().set_text("\n".join(lines)); self.navigate("import")
    def import_approved(self):
        if not self.plan_path or not self.plan_rows or any(r["state"] not in {"NEW","IDENTICAL"} for r in self.plan_rows): raise ValueError("Revisa primero un plan sin conflictos.")
        new=[r for r in self.plan_rows if r["state"]=="NEW"]
        auto=all(r["destination"].startswith("roms/") for r in self.plan_rows)
        extra="\nSe actualizará la biblioteca local y se consultará ScreenScraper para hasta 100 juegos nuevos." if auto else ""
        if self.authorize("Escritura real",f"{len(new)} nuevos · {human_bytes(sum(r['size'] for r in new))}\nSHA: {self.plan_sha}\nSe realizará una prueba sintética privada de OneDrive antes de transferir. Confirma que no hay otros escritores ni cargas pendientes."+extra,"IMPORTAR"):
            if auto:
                self.submit("import-flow",{"mode":"import","plan":self.plan_path,"sha256":self.plan_sha,
                    "worker":self.args.worker,"limit":100,"approved":True})
            else:
                self.submit("import",{"plan":self.plan_path,"sha256":self.plan_sha,"approved":True})
    def build_catalog(self):
        p=self.pages["catalog"]; self.title(p,"Catálogo","Preparación incremental, firma local y publicación explícita")
        self.catalog_state=label("Pendiente de verificar","title-3"); p.append(self.catalog_state)
        self.batch_status=label("","dim-label"); p.append(self.batch_status)
        for t,cb,ic,accent in [("Preparar catálogo sin firma",self.catalog,"document-new-symbolic",True),("Reconciliar copia editorial",self.editorial,"view-refresh-symbolic",False),("Scraping de novedades",self.scrape,"system-search-symbolic",False),("Completar fichas pendientes",lambda:self.scrape_repair(True),"list-add-symbolic",False),("Firmar candidato local",self.seal,"document-properties-symbolic",False),("Verificar revisión publicada",self.check_remote,"network-server-symbolic",False),("Publicar catálogo",self.publish_catalog,"document-send-symbolic",False),("Publicar con lote firmado",lambda:self.publish_catalog(include_batch=True),"document-send-symbolic",False),("Lote de manifiestos",self.batch_manifests,"folder-documents-symbolic",False)]:
            p.append(button(t,lambda f=cb:self.guarded(f),ic,accent))
        self.catalog_log=textview(); p.append(scroll(self.catalog_log))
    def refresh_catalog(self):
        if not self.library: return
        state="Candidato local sin firma verificada" if self.library.stage else "Base Git autenticada (publicación no comprobada)"
        if self.signed: state="Candidato firmado y verificado · "+self.signed["commit"][:12]+" · "+("publicado" if self.remote_verified and self.remote_verified[0]==self.signed["commit"] else "pendiente de confirmación remota")
        self.catalog_state.set_text(f'Revisión {self.library.manifest["revision"]} · '+state)
        if self.remote_verified:
            oid,rev=self.remote_verified
            self.catalog_state.set_text(self.catalog_state.get_text()+f"\nGitHub verificado: revisión {rev} · {oid[:12]}")
        try:
            batches=prefs.discover_batches(self.jobs.state,self.jobs.rows,self.workspace,self.preferences["batch_root"])
            self.batch_status.set_text(f"{len(batches)} lotes editoriales recuperados · se validarán al preparar")
        except (OSError,ValueError): self.batch_status.set_text("Carpeta de lotes configurada no válida")
    def catalog(self):
        batches=prefs.discover_batches(self.jobs.state,self.jobs.rows,self.workspace,self.preferences["batch_root"])
        fields={**self.base_fields(),"batches":batches}
        if self.library.stage: fields["previous-stage"]=self.library.stage
        self.submit("catalog",fields)
    def editorial(self):
        if not self.library or not self.library.mapping or not self.workspace["database"]: raise ValueError("Carga un candidato y una base editorial.")
        self.submit("scraper-preview",{"planner":self.args.planner,"database":self.workspace["database"],"mapping":self.library.mapping})
    def signing_key(self):
        return prefs.signing_directory(self.preferences["key_directory"],self.workspace["public-key"],(self.workspace["dist"],self.workspace["stage"],Path.home()/"GamingCloud",Path(__file__).parents[1]))/"navigation-signing.pem"
    def seal(self):
        fields=self.candidate_fields(); key=self.signing_key()
        if prefs.verified_seal(self.jobs.state,self.jobs.rows,self.library,self.workspace): raise ValueError("Ya hay un candidato firmado y verificado para esta generación.")
        if self.authorize("Firma local","Se comprobarán todos los recursos. No se publicará ni activará.","FIRMAR"):
            self.submit("seal",{**fields,"key-directory":key.parent,"approved":True})
    def check_remote(self):
        from gaming_manager_publish import check_origin, remote_head
        from gaming_ubuntu_stage import GitBaseline,validate_baseline
        from gaming_ubuntu_download import pinned_public
        p=dict(self.workspace)
        def run():
            check_origin(Path(p["dist"])); oid=remote_head(Path(p["dist"]))
            m,_,_=validate_baseline(GitBaseline(p["dist"],oid),pinned_public(p["public-key"]))
            return oid,m["revision"]
        self.check_remote_future=self.pool.submit(run); self.notify("Comprobando GitHub en modo lectura…")
    def policy_fields(self):
        path=self.choose_path(title="Política de dependencias firmada")
        if not path:return None
        sha=self.ask("Política","SHA-256 aprobado",value="")
        return {"policy":path,"policy-sha256":sha.strip()} if sha else None
    def manifests(self):
        if not self.selected or not self.library or self.library.stage: raise ValueError("Carga la base autenticada sin candidato editorial.")
        rules=self.policy_fields()
        if not rules:return
        fields={**self.base_fields(),**rules,"games":[self.selected]}
        if self.ask("Manifiesto","¿Firmar localmente? Cancelar prepara sin firma.",confirm="Firmar"):
            key=self.signing_key()
            if not self.authorize("Firma","Firma local del manifiesto.","FIRMAR"):return
            fields.update({"signing-key":key,"approved":True})
        self.submit("manifest",fields)
    def batch_manifests(self):
        if not self.library or self.library.stage: raise ValueError("Activa explícitamente una base Git autenticada.")
        rules=self.policy_fields()
        if not rules:return
        mode=self.ask("Lote","Alcance del lote",choices=["Pendientes","Todos"])
        if mode is None:return
        fields={**self.base_fields(),**rules,"pending":mode=="Pendientes"}
        if self.ask("Firma","¿Firmar localmente? Cancelar prepara sin firma.",confirm="Firmar"):
            key=self.signing_key()
            if not self.authorize("Firma","Firma local de manifiestos.","FIRMAR"):return
            fields.update({"signing-key":key,"approved":True})
        self.submit("batch",fields)
    def publish_catalog(self,include_batch=False):
        if not self.library or self.library.stage: raise ValueError("Activa explícitamente el candidato firmado desde Tareas antes de publicar.")
        fields={**self.base_fields(),"parent":"auto"}
        if include_batch:
            batch=self.choose_path(directory=True,title="Resultado del lote firmado")
            rules=self.policy_fields() if batch else None
            if not rules:return
            fields.update({"batch":batch,**rules})
        from gaming_manager_publish import NATIVE_EDITORIAL_ACKS
        if not include_batch and any(fields["ref"]==entry[0] for entry in NATIVE_EDITORIAL_ACKS):
            if not self.authorize("Compatibilidad de consumidores",
                                  "Confirma que TODOS los consumidores activos (MASTER y clientes) tienen soporte de edición de ports nativos. Los incompatibles deben permanecer desconectados hasta actualizarse. No basta con la validación del código fuente.",
                                  "COMPATIBLES"):return
            fields["compatible-active-consumers"]=True
        if self.authorize("Publicación real","Solo lab/gaming-catalog-v2. Se comprobará automáticamente el commit remoto y no se sobrescribirán cambios concurrentes.","PUBLICAR"):
            self.submit("publish",{**fields,"approved":True})
    def edit_game(self,gid=None):
        try:
            fields=self.editorial_fields(); gid=gid or self.selected; row=self.library.games[gid]
            if any(j["status"] in {"RUNNING","QUEUED"} for j in self.jobs.rows.values()):raise ValueError("Espera a que termine la tarea pendiente.")
        except (KeyError,ValueError) as e: self.notify(e); return
        win=Adw.Window(title="Editar ficha",transient_for=self.root,modal=True,default_width=640,default_height=720)
        outer=box(spacing=0); win.set_content(outer); header=Adw.HeaderBar(); outer.append(header)
        content=margin(box(),20); outer.append(scroll(content)); content.append(label(row["title"],"title-2"))
        vars={k:self.input_row(content,LABELS[k],str(row.get(k,""))) for k in ("title","developer","publisher","genre","release_date","players","rating","region","language")}
        content.append(label("Fecha AAAA, DD/MM/AAAA o AAAA-MM-DD · valoración 0–1, 8/10 o 80%","dim-label"))
        content.append(label("Descripción")); desc=textview(row.get("description",""),True); desc.set_size_request(-1,100); content.append(desc)
        images={}; info=label("Se conservan las imágenes existentes","dim-label")
        def select_image(role):
            p=native_picker(win,title="Seleccionar imagen",images=True)
            if p:
                try:
                    image,_=image_data(p); images[role]={"path":p,"sha256":image["sha256"]}; info.set_text("Imágenes seleccionadas: "+", ".join(images))
                except (ValueError,OSError) as exc: info.set_text(str(exc))
        bar=box(False,8); content.append(bar)
        for role,t in (("cover","Carátula"),("logo","Logo"),("screenshot","Captura")):bar.append(button(t,lambda r=role:select_image(r)))
        content.append(info)
        def save():
            try:
                if workspace.read(self.jobs.state)!=self.workspace or self.workspace["generation"]!=fields["generation"] or self.pending_load:raise ValueError("La biblioteca cambió. Abre otra vez la ficha.")
                if any(j["status"] in {"RUNNING","QUEUED"} for j in self.jobs.rows.values()):raise ValueError("Espera a que termine la tarea pendiente.")
                changes=parse_editor_fields(row,{k:w.get_text() for k,w in vars.items()},read_text(desc))
                if not changes and not images:win.close();return
                raw=c.encode({"game":gid,"changes":changes,"images":images})
                with tempfile.NamedTemporaryFile(dir=self.jobs.state,suffix=".json") as f:
                    f.write(raw); f.flush(); jid=self.submit("edit",{**fields,"request":Path(f.name),"request-sha256":c.digest(raw)},navigate=False)
                if jid: self.editor_windows[jid]=(win,save_button,info); save_button.set_sensitive(False); info.set_text("Guardando y verificando…")
            except (ValueError,OSError) as exc:info.set_text(str(exc))
        save_button=button("Guardar",save,"document-save-symbolic",True); header.pack_end(save_button)
        def closed(*_):
            if any(w is win for w,_,_ in self.editor_windows.values()):return True
            return False
        win.connect("close-request",closed); win.present()
    def scrape_native(self,gid):
        def run():
            from gaming_manager_repair import policy,policy_path
            import gaming_manager_launchbox as lb
            fields=self.editorial_fields()
            if "launchbox" not in policy(policy_path()) or not lb.ready():
                raise ValueError("LaunchBox no autorizado o índice local ausente")
            platform=self.ask("Plataforma original","Selecciona la plataforma de la edición original; no modifica el port.",
                              choices=sorted(lb.PLATFORMS))
            if not platform:return
            query=self.ask("Identidad editorial","ID LaunchBox opcional (gameid=123). Vacío: título original firmado.",value="")
            if query is None:return
            if self.ask("Completar ficha nativa","Consultar LaunchBox y añadir solo datos ausentes. No se toca el contenido ni se publica."):
                self.submit("scrape-repair",{**fields,"worker":self.args.worker,
                    "database":self.workspace["database"],"provider":"launchbox","limit":"1",
                    "games":gid,"native-platform":platform,"query":query,"approved":True})
        self.guarded(run)
    def scrape_one(self):
        def run():
            fields=self.editorial_fields(); gid=self.selected
            if self.library.state(gid)=="NATIVE":return self.scrape_native(gid)
            if gid not in self.library.resolver:raise ValueError("Selecciona una ROM")
            query=self.ask("ScreenScraper","Título o gameid=123",value=self.library.games[gid]["title"])
            if query and self.ask("Consulta real","¿Autorizar una búsqueda real? Se revisará el resultado."):
                self.submit("scrape-one",{**fields,"worker":self.args.worker,"game":gid,"query":query,"approved":True})
        self.guarded(run)
    def scrape_repair(self,all_pending=False):
        def run():
            from gaming_manager_repair import plan,policy,policy_path
            if not all_pending and self.library.state(self.selected)=="NATIVE":return self.scrape_native(self.selected)
            fields=self.editorial_fields(); budgets=policy(policy_path()); ready=provider_choices(self.workspace["database"],budgets)
            if not ready:raise ValueError("No hay proveedores autorizados configurados.")
            eligible={r["game"] for r in plan(self.library) if r["qualified"]}
            selected=[] if all_pending else [self.selected]
            if not eligible or (selected and not set(selected)<=eligible):raise ValueError("No hay fichas elegibles en la selección.")
            provider=self.ask("Completar fichas","Proveedor autorizado",choices=["auto",*ready])
            if not provider:return
            limit=self.ask("Límite","Número máximo (1–100)",value=str(min(10,len(eligible)))) if all_pending else "1"
            if not limit:return
            n=int(limit)
            if not 1<=n<=min(100,len(eligible)):raise ValueError("Límite inválido")
            query=self.ask("Búsqueda opcional","Título o ID del proveedor; vacío para ROM",value="") if selected and provider!="auto" else ""
            if query is None:return
            if self.ask("Consulta real","Solo se añadirán datos ausentes; se revisará antes de activar."):
                self.submit("scrape-repair",{**fields,"worker":self.args.worker,"database":self.workspace["database"],"provider":provider,"limit":str(n),"games":",".join(selected),"query":query,"approved":True})
        self.guarded(run)
    def scrape(self):
        fields=self.candidate_fields(); n=self.ask("Scraping de novedades","Máximo de juegos nuevos (1–100)",value="10")
        if n and 1<=int(n)<=100 and self.ask("Consulta real","¿Autorizar consultas reales a ScreenScraper?"):
            self.submit("import-flow",{"mode":"new","worker":self.args.worker,"limit":int(n),"plan":"","sha256":"","approved":True})
    def withdraw_plan(self):
        self.guarded(lambda:self.submit("withdraw-plan",{**self.candidate_fields(),"games":self.selected}) if self.selected and self.ask("Retirada","Solo preparar plan, no eliminar recursos.") else None)
    def build_tasks(self):
        p=self.pages["tasks"]; self.title(p,"Tareas","Cola persistente · progreso y resultados reales")
        self.task_list=Gtk.ListBox(selection_mode=Gtk.SelectionMode.SINGLE); self.task_list.add_css_class("boxed-list")
        self.task_list.connect("row-selected",self.task_selected); p.append(scroll(self.task_list))
        self.buttons(p,[("Ver resultado",lambda:self.guarded(self.open_result),"document-open-symbolic",True),("Cancelar",lambda:self.guarded(lambda:self.jobs.cancel(self.job_id)) if self.job_id else None,"process-stop-symbolic",False),("Reanudar tarea",lambda:self.guarded(self.resume_task) if self.job_id else None,"media-playback-start-symbolic",False)])
        exp=Gtk.Expander(label="Registro y diagnóstico"); self.task_log=textview(); self.task_log.set_monospace(True); sc=scroll(self.task_log); sc.set_min_content_height(180); exp.set_child(sc); p.append(exp)
    def resume_task(self):
        if self.jobs.rows[self.job_id]["action"]=="port-import" and not self.ask("Reanudar port","Reutilizar la última imagen completa verificada o repetir la construcción interrumpida. No se subirá nada."):
            return
        if self.jobs.rows[self.job_id]["action"]=="import-flow" and not self.ask("Reanudar importación","Continuar desde la última fase verificada. Puede repetir una consulta interrumpida."):
            return
        self.jobs.resume(self.job_id)
    def refresh_jobs(self):
        selected=self.job_id; clear(self.task_list)
        for jid,r in sorted(self.jobs.rows.items(),key=lambda x:x[1]["created"],reverse=True):
            row=Adw.ActionRow(title=TASKS[r["action"]],subtitle=datetime.fromtimestamp(r["created"]).strftime("%d/%m %H:%M:%S"))
            row.jid=jid; row.add_suffix(label(JOB_LABELS.get(r["status"],r["status"]))); self.task_list.append(row)
            if selected==jid:self.task_list.select_row(row)
        self.job_id=selected
    def task_selected(self,_list,row):
        if row:self.job_id=row.jid; self.task_log.get_buffer().set_text(self.jobs.log(row.jid))
    def use_job_result(self,jid,**changes):
        previous=self.jobs.rows[jid].get("workspace")
        if not previous:raise ValueError("Resultado histórico sin contexto.")
        self.workspace=workspace.choose(self.jobs.state,previous,**changes); self.load_library(); self.navigate("library")
    def open_result(self):
        jid=self.job_id
        if not jid:return
        row=self.jobs.rows[jid]; action=row["action"]
        out=self.jobs.result(jid) if row["status"]=="DONE" else self.jobs.state/jid/"result"
        if row["status"]!="DONE" and not (action=="scrape" and (out/"report.json").is_file()):raise ValueError("Resultado no completado")
        if action=="plan":self.load_plan(out);return
        if action=="edit":
            if not prefs.edit_committed(self.jobs.state,jid,row):raise ValueError("Edición histórica.")
            self.load_library();self.navigate("library");return
        if action=="port-import":self.review_prepared_port(jid);return
        report=prefs.result_report(self.jobs.state,jid) if (out/"report.json").is_file() else {}
        self.catalog_log.get_buffer().set_text(json.dumps(report,indent=2,ensure_ascii=False) if report else self.jobs.log(jid)); self.navigate("catalog")
        if action=="import-flow":
            self.load_library(); self.navigate("library")
            self.ask("Resultado local",f'Fichas incorporadas: {len(report["completed"])} · pendientes de revisión: {len(report["review"])}. No publicado.')
        elif action=="catalog" and self.ask("Activar candidato","¿Activar explícitamente este candidato local?"):self.use_job_result(jid,stage=str(out))
        elif action=="seal":
            if not self.library or not self.workspace:raise ValueError("Carga la biblioteca")
            verified=prefs.verified_seal(self.jobs.state,{jid:row},self.library,self.workspace)
            if not verified:raise ValueError("Firma no coincide con la generación activa")
            if self.ask("Firma verificada","¿Activar explícitamente el commit local firmado? No se publica."):self.use_job_result(jid,ref=verified["commit"],stage="")
        elif action=="publish" and report.get("published") is True:self.use_job_result(jid,ref=report["commit"],stage="")
        elif action in {"scrape-one","scrape-repair"}:
            if self.workspace["generation"]!=report["previous_generation"]:raise ValueError("Candidato cambiado")
            if action=="scrape-one" or report.get("candidate"):
                desc=report.get("result_title",f'{report.get("changed",0)} fichas actualizadas')
                if self.ask("Revisar resultado",desc+"\n¿Incorporar al candidato local?"):self.use_job_result(jid,stage=str(out/"candidate"))
            elif report.get("source_platform"):
                statuses=", ".join(str(a.get("status",""))+" "+", ".join(a.get("database_ids",[])) for a in report.get("attempts",[]))
                self.ask("Resultado editorial",statuses or "No hay datos nuevos.")
        elif action=="scrape":
            if self.ask("Lotes recuperados",f'{len(report["batches"])} lotes editoriales. ¿Conservar la base y preparar después?'):
                if report["database"]!=self.workspace["database"]:self.use_job_result(jid,database=report["database"])
                self.refresh_catalog()
        elif action in PORT_TASKS:
            if (report.get("schema")!="gaming-manager-port-task/1" or report.get("action")!=action or
                any(report.get(k) is not False for k in ("validated","eligible_for_signing","signed","published"))):
                raise ValueError("Informe de perfil inválido")
            req=c.decode(read_handoff(self.jobs.state/jid,"port-request.json",16384))
            from lib import gaming_native_navigation as nn, native_port_manifest as native
            if action=="port-profile":
                from gaming_manager_port_analyzer import read_json
                port=read_json(Path(req["port"]))
                if native.sha(native.canonical(port))!=req["port_sha256"]:raise ValueError("PORT_DRAFT_CHANGED")
                gid=nn.game_id(self.library.manifest["library"],port["port_id"],port["variant"])
            else:
                from gaming_manager_port_tasks import base_inputs
                port,_,ctx=base_inputs(req);gid=ctx["game_id"]
            prefs.port_matches(self.library,gid,port)
            self.select_port(gid)
            result=report["result"]
            self.port_panel.append(label("Resultado: "+result["status"],"title-3"))
            if action=="port-profile":
                for target,profile in sorted(result["profile"]["descriptor_draft"]["profiles"].items()):
                    self.port_panel.append(label(f'{target} · {profile["strategy"]} · {human_bytes(profile["preload_bytes"])}'))
            elif action=="port-evidence-cycle":
                self.port_panel.append(label(f'Importadas: {len(result["imported"])} · existentes: {len(result["existing"])} · rechazadas: {len(result["rejected"])}'))
            else:
                self.port_panel.append(label("DM-Verity: "+result["integrity"]["verity_verify"]))
            exp=Gtk.Expander(label="Informe detallado");tv=textview(json.dumps(result,indent=2,ensure_ascii=False));sc=scroll(tv);sc.set_min_content_height(180);exp.set_child(sc);self.port_panel.append(exp)
    def appearance_updated(self,status):
        messages={"NATIVE_LIBADWAITA":"Estilo nativo libadwaita",
                  "HIGH_CONTRAST_NATIVE":"Alto contraste nativo",
                  "GTK4_CSS_LOADED":"CSS GTK4 cargado (compatibilidad visual no garantizada)",
                  "GTK4_CSS_NOT_FOUND":"Sin CSS GTK4 compatible · estilo nativo",
                  "GTK4_CSS_REJECTED":"CSS no compatible · estilo nativo"}
        selected=status["selected_gtk_theme"] or "Sistema"
        icons=status["effective_icon_theme"] or "Sistema"
        self.appearance_status.set_text(f'Tema: {selected} · {messages[status["appearance"]]}\nIconos: {icons} · '+("Oscuro" if status["dark"] else "Claro")+f' · Acento: {status["accent"]}')
        if status["user_css_present"]:
            self.appearance_status.set_text(self.appearance_status.get_text()+"\nCSS personal de GTK4 presente (prioridad del usuario).")

    def build_settings(self):
        p=self.pages["settings"]; self.title(p,"Configuración","Preferencias locales · las claves privadas nunca se muestran")
        content=box(); p.append(scroll(content))
        content.append(label("Apariencia del sistema","title-3"))
        self.appearance_status=label("Detectando tema e iconos…","dim-label");content.append(self.appearance_status)
        self.key_dir=self.input_row(content,"Directorio de firma",self.preferences["key_directory"],True)
        self.batch_root=self.input_row(content,"Lotes editoriales adicionales",self.preferences["batch_root"],True)
        content.append(button("Guardar preferencias",lambda:self.guarded(self.save_preferences),"document-save-symbolic",True))
        from gaming_manager_e7_ui import edit,build_editor
        content.append(label("Ports nativos","title-3"))
        content.append(button("Valores globales de perfiles",lambda:self.guarded(lambda:edit(self)),"preferences-system-symbolic"))
        content.append(button("Configuración de construcción SquashFS",lambda:self.guarded(lambda:build_editor(self)),"preferences-system-symbolic"))
        content.append(button("Configurar kernels una sola vez",lambda:self.guarded(self.configure_port_kernels),"preferences-system-symbolic"))
        content.append(label("Conexión MASTER · exclusivamente LAN","title-3"))
        from gaming_manager_lan import load
        lan=load(self.jobs.state); self.lan_fields={k:self.input_row(content,t,lan[k]) for k,t in (("host","IP MASTER"),("port","Puerto SSH"),("user","Usuario SSH"))}
        self.lan_status=label("Sin comprobar","dim-label"); content.append(self.lan_status)
        self.buttons(content,[("Guardar conexión",lambda:self.guarded(self.save_lan),"document-save-symbolic",False),("Comprobar conexión",lambda:self.guarded(self.probe_lan),"network-wired-symbolic",False)])
        exp=Gtk.Expander(label="Fuentes avanzadas de biblioteca"); b=box(); exp.set_child(b); content.append(exp)
        self.source_fields={k:self.input_row(b,t,"",mode) for k,t,mode in [("dist","Repositorio distribución",True),("ref","Commit Git",None),("public-key","Clave pública",False),("stage","Candidato",True),("database","SQLite",False)]}
        b.append(button("Validar y activar otras rutas",lambda:self.guarded(self.change_workspace),"view-refresh-symbolic"))
    def configure_port_kernels(self):
        from gaming_manager_kernel_configs import redetect,save,TARGETS
        from gaming_manager_simple_profiles import COMMON_BUILD_DEFAULTS
        mode=self.ask("Kernels de construcción",
                      "Se utilizan para todos los ports. La detección automática busca compilaciones locales NG y NE; si existen varias distintas, selecciona las correctas una sola vez.",
                      choices=["Detectar automáticamente","Seleccionar rutas manualmente"])
        if mode is None:return
        if mode=="Detectar automáticamente":
            pins=redetect(self.jobs.state,COMMON_BUILD_DEFAULTS)
        else:
            paths={}
            for target in TARGETS:
                path=self.choose_path(title="Configuración de kernel "+target)
                if not path:return
                paths[target]=path
            if not self.ask("Guardar kernels","¿Usar estas configuraciones para todos los ports?"):return
            pins=save(self.jobs.state,paths,COMMON_BUILD_DEFAULTS)
        self.notify("Kernels NG y NE guardados y verificados.")
    def save_preferences(self):
        doc={"key_directory":self.key_dir.get_text(),"batch_root":self.batch_root.get_text(),"reference_link_bps":self.preferences["reference_link_bps"]}
        prefs.signing_directory(doc["key_directory"],self.workspace["public-key"],(self.workspace["dist"],self.workspace["stage"],Path.home()/"GamingCloud",Path(__file__).parents[1]))
        if doc["batch_root"]:prefs.discover_batches(self.jobs.state,{},self.workspace,doc["batch_root"])
        prefs.save(self.jobs.state,doc);self.preferences=doc;self.refresh_catalog();self.notify("Preferencias guardadas")
    def save_lan(self):
        from gaming_manager_lan import save
        save(self.jobs.state,{"host":self.lan_fields["host"].get_text().strip(),"port":int(self.lan_fields["port"].get_text()),"user":self.lan_fields["user"].get_text().strip()})
        self.lan_status.set_text("Guardado · comprueba la confianza SSH si cambia el destino.")
    def probe_lan(self):
        from gaming_manager_lan import probe,last_received
        self.save_lan(); self.lan_future=self.pool.submit(lambda:(probe(self.jobs.state),last_received(self.jobs.state)));self.lan_status.set_text("Comprobando…")
    def change_workspace(self):
        if self.pending_load or any(r["status"] in {"QUEUED","RUNNING"} for r in self.jobs.rows.values()):raise ValueError("Espera a las tareas activas.")
        fields={k:w.get_text() for k,w in self.source_fields.items()}
        if not self.ask("Cambiar biblioteca","¿Activar explícitamente estas rutas? Se conserva el candidato anterior."):return
        old=self.workspace
        def run():
            active=workspace.activate(self.jobs.state,old,**{"dist":fields["dist"],"ref":fields["ref"],"public_key":fields["public-key"],"stage":fields["stage"],"database":fields["database"]})
            lib=Library.load(active["dist"],active["ref"],active["public-key"],active["stage"] or None,active["database"] or None)
            return lib,active
        self.pending_load=self.pool.submit(run)
    def poll(self):
        if self.closed:return False
        if self.pending_load and self.pending_load.done():
            f,self.pending_load=self.pending_load,None
            try:self.library,self.workspace=f.result();self.loaded()
            except Exception as e:self.library=None;self.notify("Biblioteca no verificada: "+type(e).__name__)
        if not self.pending_load:
            try:
                current=workspace.read(self.jobs.state)
                if current is not None and current!=self.workspace:self.load_library()
            except (ValueError,OSError):self.footer.set_text("Estado de biblioteca inválido")
        for item in self.image_jobs[:]:
            f,p,epoch=item
            if not f.done():continue
            self.image_jobs.remove(item)
            try:
                raw=f.result()
                if raw and epoch==self.image_epoch:p.set_paintable(Gdk.Texture.new_from_bytes(GLib.Bytes.new(raw)))
            except Exception:pass
        if self.jobs.tick():
            self.refresh_jobs();self.signature_dirty=True
            if self.library and not self.pending_load:self.refresh_catalog()
        for jid,(win,b,info) in list(self.editor_windows.items()):
            row=self.jobs.rows.get(jid,{}); status=row.get("status")
            if status in {"FAILED","CANCELLED","INTERRUPTED","DONE"}:
                self.editor_windows.pop(jid)
                try:ok=prefs.edit_committed(self.jobs.state,jid,row)
                except (OSError,ValueError,KeyError):ok=False
                if ok:win.close();self.notify("Ficha guardada y biblioteca actualizada")
                else:b.set_sensitive(True);info.set_text("Guardado no aplicado. Datos conservados. "+self.jobs.log(jid)[-800:])
        if self.pending_signature and self.pending_signature.done():
            f,self.pending_signature=self.pending_signature,None
            try:
                pointer,result=f.result()
                if pointer==self.workspace:self.signed=result;self.refresh_catalog()
            except Exception:self.signed=None
        if self.signature_dirty and not self.pending_signature and self.library and not self.pending_load:
            p=dict(self.workspace);lib=self.library;rows=dict(self.jobs.rows);self.signature_dirty=False
            self.pending_signature=self.pool.submit(lambda:(p,prefs.verified_seal(self.jobs.state,rows,lib,p)))
        for attr in ("lan_future","check_remote_future"):
            f=getattr(self,attr,None)
            if f and f.done():
                setattr(self,attr,None)
                try:
                    a,b=f.result()
                    if attr=="lan_future":self.lan_status.set_text(f'LAN {a["source"]} · TCP {a["tcp"]} · SSH {a["authentication"]} · última evidencia: '+(b["received_at"] if b else "ninguna"))
                    else:self.remote_verified=(a,b); self.refresh_catalog(); self.notify(f"GitHub autenticado · revisión {b} · {a[:12]}")
                except Exception:self.notify("Comprobación no acreditada")
        self.footer.set_text("Tarea en ejecución: "+TASKS[self.jobs.rows[self.jobs.active]["action"]] if self.jobs.active else ("Biblioteca verificada · operaciones con autorización" if self.library else "Validación pendiente"))
        if self.job_id and self.stack.get_visible_child_name()=="tasks":
            current_log=self.jobs.log(self.job_id)
            self.task_log.get_buffer().set_text(current_log)
            if self.jobs.rows.get(self.job_id,{}).get("action")=="port-import":
                phases=[x for x in current_log.splitlines() if x.startswith("E8_PROGRESS=")]
                if phases:
                    value=phases[-1].split("=",1)[1].split(" ",1)
                    self.footer.set_text("Fase "+value[0]+"% · "+value[1])
        return True
    def close(self,*_):
        if self.editor_windows:return True
        self.closed=True;self.appearance.close();GLib.source_remove(self.timer);self.jobs.close();self.pool.shutdown(wait=False,cancel_futures=True);self.images.shutdown(wait=False,cancel_futures=True)
        return False

def main():
    os.umask(0o077);args=options()
    if args.check:
        active=workspace.read(args.state)
        lib=Library.load(active["dist"],active["ref"],active["public-key"],active["stage"] or None,active["database"] or None) if active else Library.load(args.dist,args.ref,args.public_key,args.stage,args.database)
        if active and lib.manifest["generation"]!=active["generation"]:raise ValueError("WORKSPACE_CHANGED")
        print(json.dumps({"games":len(lib.games),"revision":lib.manifest["revision"],"states":lib.counts(),"baseline_signature":"PASS","candidate_signed":False if lib.stage else None,"publication":False},indent=2));return
    if args.smoke and workspace.read(args.state) is None:raise ValueError("SMOKE_REQUIRES_ACTIVE_LIBRARY")
    init_gtk()
    application=Adw.Application(application_id="org.masqelec.GamingManager")
    def activate(app):
        if app.get_active_window():app.get_active_window().present();return
        ui=App(app,args);app.ui=ui;ui.root.present()
        if args.smoke:
            def smoke():
                if ui.pending_load:return True
                ok=ui.library is not None and len(ui.pages)==6
                if ok:
                    try:
                        if ui.ids:ui.select_game(ui.ids[0])
                        ui.list_mode.set_active(False);ui.list_mode.set_active(True)
                        for page in ui.pages:
                            ui.navigate(page)
                            assert ui.stack.get_visible_child_name()==page
                        ui.navigate("library")
                        assert workspace.read(ui.jobs.state)==ui.workspace
                    except Exception:ok=False
                if ok:
                    from gaming_manager_appearance import diagnose_user_css
                    report=dict(ui.appearance.status,user_css=diagnose_user_css(Gtk,GLib))
                    print("GM_R11_APPEARANCE="+json.dumps(report,ensure_ascii=False,sort_keys=True),flush=True)
                print("GM_R11_GUI_SMOKE="+("PASS" if ok else "FAIL"),flush=True)
                app.smoke_ok=ok;ui.root.close();app.quit();return False
            GLib.timeout_add(200,smoke)
    application.connect("activate",activate)
    code=application.run([])
    if args.smoke and not getattr(application,"smoke_ok",False):raise SystemExit(2)
    raise SystemExit(code)

if __name__=="__main__":main()
