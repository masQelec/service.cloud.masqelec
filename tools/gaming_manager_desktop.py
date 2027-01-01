#!/usr/bin/env python3
"""masQelec Gaming Manager — N20 Ubuntu desktop."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from collections import Counter
from datetime import datetime
import io
import json
import os
from pathlib import Path
import tkinter as tk
import tempfile
from tkinter import simpledialog
from lib import gaming_catalog as c
from lib.gaming_catalog_runtime import read_handoff
from gaming_manager_operations import image_data
from gaming_manager_ui import (parse_editor_fields, gnome_dark, palette, native_picker,
                               provider_choices)
import gaming_manager_workspace as workspace
from tkinter import ttk, messagebox

from gaming_manager_desktop_model import (Library, Jobs, STATUS, TASKS, PORT_TASKS, batch_dirs,
                                          import_review)

BG, PANEL, EDGE, FG, MUTED, ACCENT, SELECT = palette(False)
PAGE = 250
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
    p.add_argument("--persistent",action="store_true")
    p.add_argument("--check", action="store_true", help="Validate library and count rows without GUI")
    return p.parse_args()


class App:
    def __init__(self, root, args):
        global BG, PANEL, EDGE, FG, MUTED, ACCENT, SELECT
        BG, PANEL, EDGE, FG, MUTED, ACCENT, SELECT = palette(gnome_dark())
        self.root, self.args = root, args
        if getattr(args,"persistent",False):
            from gaming_manager_queue import PersistentJobs
            self.jobs=PersistentJobs(args.state)
        else:
            self.jobs = Jobs(args.state)
        self.workspace = workspace.read(self.jobs.state)
        self.loading_workspace = None
        self.pool = ThreadPoolExecutor(max_workers=1)
        self.library = None
        self.page = 0
        self.ids = []
        self.pending_load = None
        self.native_future = None
        self.native_refresh = True
        self.image_future = None
        self.image_token = None
        self.photo = None
        self.closing = False
        self.last_job = None
        self.shown_log = None
        self.plan_rows = []
        self.plan_path = None
        self.plan_sha = None
        self.extra_batches = []
        self.sort_column = "title"
        self.sort_desc = False
        root.title("masQelec Gaming Manager")
        self.compact=root.winfo_screenwidth()<1000
        root.geometry(f"{min(1320,root.winfo_screenwidth())}x{min(820,root.winfo_screenheight()-70)}")
        root.minsize(600, 540)
        root.configure(bg=BG)
        root.protocol("WM_DELETE_WINDOW", self.close)
        self.style()
        header = tk.Frame(root, bg=BG, padx=20, pady=12)
        header.pack(fill="x")
        brand = tk.Frame(header, bg=BG)
        brand.pack(side="left")
        tk.Label(brand, text="Gaming Manager", fg=FG, bg=BG,
                 font=("Sans", 15 if self.compact else 21, "bold")).pack(anchor="w")
        self.subtitle = tk.StringVar(value="Cargando biblioteca…")
        tk.Label(brand, textvariable=self.subtitle, fg=MUTED, bg=BG,
                 font=("Sans", 10)).pack(anchor="w", pady=(5, 0))
        self.notebook = ttk.Notebook(root)
        self.notebook.pack(fill="both", expand=True, padx=20, pady=(0, 12))
        self.library_tab = self.tab("Biblioteca")
        self.native_tab = self.tab("Ports nativos")
        self.import_tab = self.tab("Importar")
        self.editor_tab = self.tab("Catálogo" if self.compact else "Preparar catálogo")
        self.tasks_tab = self.tab("Tareas")
        self.setup_tab = self.tab("Configuración")
        self.build_library()
        self.build_native()
        self.build_import()
        self.build_editor()
        self.build_tasks()
        self.build_setup()
        self.status = tk.StringVar(value="Publicación deshabilitada · Escrituras con autorización")
        ttk.Label(root, textvariable=self.status, style="Muted.TLabel").pack(anchor="w", padx=25, pady=(0, 9))
        if self.workspace is not None:
            self.show_workspace(self.workspace)
        self.load_library()
        self.poll()

    def style(self):
        s = ttk.Style(self.root)
        s.theme_use("clam")
        s.configure(".", font=("Sans", 10), background=BG, foreground=FG, bordercolor=EDGE)
        s.configure("TFrame", background=BG)
        s.configure("Panel.TFrame", background=PANEL)
        s.configure("TLabel", background=BG, foreground=FG)
        s.configure("Muted.TLabel", foreground=MUTED)
        s.configure("TButton", background=PANEL, foreground=FG, padding=(10, 7), borderwidth=1)
        s.map("TButton", background=[("active", EDGE), ("disabled", BG)],
              foreground=[("disabled", MUTED)])
        s.configure("Accent.TButton", background=ACCENT, foreground="#ffffff", font=("Sans", 10, "bold"))
        s.map("Accent.TButton", background=[("active", "#a83c16"), ("disabled", EDGE)])
        s.configure("TEntry", fieldbackground=PANEL, foreground=FG, insertcolor=FG, padding=6)
        s.configure("TCombobox", fieldbackground=PANEL, foreground=FG, arrowcolor=FG, padding=6)
        s.map("TCombobox", fieldbackground=[("readonly", PANEL)], foreground=[("readonly", FG)])
        s.configure("TCheckbutton", background=BG, foreground=FG)
        s.configure("TNotebook", background=BG, borderwidth=0)
        s.configure("TNotebook.Tab", padding=(8 if self.compact else 20, 8), background=BG, foreground=MUTED)
        s.map("TNotebook.Tab", background=[("selected", PANEL)], foreground=[("selected", FG)])
        s.configure("Treeview", background=PANEL, fieldbackground=PANEL, foreground=FG,
                    rowheight=27, borderwidth=0)
        s.configure("Treeview.Heading", background=EDGE, foreground=FG, padding=6)
        s.map("Treeview", background=[("selected", SELECT)], foreground=[("selected", FG)])
        s.configure("Horizontal.TProgressbar", background=ACCENT, troughcolor=EDGE)

    def tab(self, label):
        frame = ttk.Frame(self.notebook, padding=16)
        self.notebook.add(frame, text=label)
        return frame

    def heading(self, frame, text, subtitle=None):
        ttk.Label(frame, text=text, font=("Sans", 16, "bold")).pack(anchor="w", pady=(0, 4))
        if subtitle:
            ttk.Label(frame, text=subtitle, style="Muted.TLabel", wraplength=950).pack(anchor="w", pady=(0, 13))

    def input_row(self, parent, label, var, mode=None):
        row = ttk.Frame(parent)
        row.pack(fill="x", pady=5)
        ttk.Label(row, text=label, width=23).pack(side="left")
        ttk.Entry(row, textvariable=var).pack(side="left", fill="x", expand=True)
        if mode:
            ttk.Button(row, text="Examinar…", command=lambda: self.browse(var, mode)).pack(side="left", padx=(8, 0))
        return row

    def browse(self, var, mode):
        value = native_picker(directory=mode == "dir",parent=self.root)
        if value:
            var.set(value)

    def tree(self, parent, cols, headings, widths, select="browse"):
        frame = ttk.Frame(parent)
        frame.pack(fill="both", expand=True)
        tree = ttk.Treeview(frame, columns=cols, show="headings", selectmode=select)
        for key, label, width in zip(cols, headings, widths):
            tree.heading(key, text=label)
            tree.column(key, width=width, minwidth=65, stretch=key in ("title", "path", "detail"))
        bar = ttk.Scrollbar(frame, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=bar.set)
        tree.pack(side="left", fill="both", expand=True)
        bar.pack(side="right", fill="y")
        return tree

    def build_library(self):
        frame = self.library_tab
        summary = tk.Frame(frame, bg=BG)
        summary.pack(fill="x", pady=(0, 12))
        self.metric = {}
        for label in ("Juegos", "Completos", "Incompletos", "Ports nativos", "Sin estado / otros"):
            tile = tk.Frame(summary, bg=PANEL, padx=14, pady=10)
            tile.pack(side="left", fill="x", expand=True, padx=(0, 8))
            tk.Label(tile, text=label, fg=MUTED, bg=PANEL, font=("Sans", 10)).pack(anchor="w")
            v = tk.StringVar(value="—")
            tk.Label(tile, textvariable=v, fg=ACCENT if label == "Completos" else FG,
                     bg=PANEL, font=("Sans", 21, "bold")).pack(anchor="w")
            self.metric[label] = v
        filters = ttk.Frame(frame)
        filters.pack(fill="x", pady=(0, 10))
        self.query = tk.StringVar()
        self.platform = tk.StringVar(value="Todas")
        self.filter_state = tk.StringVar(value="Todos")
        self.missing = tk.BooleanVar()
        ttk.Label(filters, text="Buscar").pack(side="left")
        ttk.Entry(filters, textvariable=self.query, width=27).pack(side="left", padx=(6, 12), fill="x", expand=True)
        self.platform_box = ttk.Combobox(filters, textvariable=self.platform, values=["Todas"], state="readonly", width=16)
        self.platform_box.pack(side="left", padx=(0, 8))
        ttk.Combobox(filters, textvariable=self.filter_state, values=["Todos", *STATUS.values()],
                     state="readonly", width=16).pack(side="left", padx=(0, 8))
        ttk.Checkbutton(filters, text="Faltan imágenes", variable=self.missing).pack(side="left")
        for variable in (self.query, self.platform, self.filter_state, self.missing):
            variable.trace_add("write", lambda *_: self.filter())
        split = ttk.Panedwindow(frame, orient="vertical" if self.compact else "horizontal")
        split.pack(fill="both", expand=True)
        left = ttk.Frame(split)
        right = ttk.Frame(split, padding=(12, 0, 0, 0))
        split.add(left, weight=3); split.add(right, weight=2)
        self.games = self.tree(left, ("title", "system", "status", "media"),
            ("Título", "Sistema", "Editorial", "Imágenes"), (270, 165, 110, 90), "extended")
        self.games.bind("<<TreeviewSelect>>", self.show_game)
        for column in ("title","system","status","media"):
            self.games.heading(column,command=lambda col=column:self.sort(col))
        footer = ttk.Frame(left)
        footer.pack(fill="x", pady=(8, 0))
        self.pagination = tk.StringVar(value="0 resultados")
        ttk.Label(footer, textvariable=self.pagination).pack(side="left")
        ttk.Button(footer, text="Anterior", command=lambda: self.turn_page(-1)).pack(side="right")
        ttk.Button(footer, text="Siguiente", command=lambda: self.turn_page(1)).pack(side="right", padx=6)
        self.game_title = tk.StringVar(value="Selecciona un juego")
        ttk.Label(right, textvariable=self.game_title, font=("Sans", 15, "bold"), wraplength=350).pack(anchor="w")
        self.game_meta = tk.StringVar()
        ttk.Label(right, textvariable=self.game_meta, style="Muted.TLabel", wraplength=350).pack(anchor="w", pady=(5, 8))
        self.image_role = tk.StringVar(value="cover")
        roles = ttk.Frame(right)
        roles.pack(fill="x")
        for label, role in (("Carátula", "cover"), ("Logo", "logo"), ("Captura", "screenshot")):
            ttk.Radiobutton(roles, text=label, value=role, variable=self.image_role,
                            command=self.request_image).pack(side="left", padx=(0, 8))
        self.picture = tk.Label(right, bg=PANEL, fg=MUTED, text="Sin imagen", height=11)
        self.picture.pack(fill="x", pady=8)
        self.description = tk.Text(right, wrap="word", height=6, bg=PANEL, fg=FG, relief="flat",
                                   padx=10, pady=8, font=("Sans", 10))
        self.description.pack(fill="both", expand=True)
        self.description.configure(state="disabled")
        ttk.Button(right, text="Editar ficha…", command=self.edit_game).pack(anchor="w", pady=(8,0))
        ttk.Button(right, text="Buscar ficha (ScreenScraper)…", command=self.scrape_one).pack(anchor="w", pady=(5,0))
        ttk.Button(right, text="Completar datos ausentes…", command=self.scrape_repair).pack(anchor="w", pady=(5,0))
        ttk.Button(right, text="Plan de retirada…", command=self.withdraw_plan).pack(anchor="w", pady=(5,0))
        ttk.Button(right, text="Preparar manifiestos seleccionados…",
                   command=self.manifests).pack(anchor="w", pady=(8, 0))
        ttk.Button(right,text="Generar todos / pendientes…",command=self.batch_manifests).pack(anchor="w",pady=(5,0))

    def build_import(self):
        frame = self.import_tab
        self.heading(frame, "Importar juegos", "Selecciona la carpeta de una plataforma o una carpeta con subcarpetas por sistema.")
        self.source = tk.StringVar()
        self.import_platform = tk.StringVar()
        self.input_row(frame, "Carpeta de origen", self.source, "dir")
        self.input_row(frame, "Plataforma (opcional)", self.import_platform)
        ttk.Label(frame, text="Vacío = detectar por subcarpeta. Ports: usa plataforma ports, con ports/ y ports_scripts/.",
                  style="Muted.TLabel").pack(anchor="w", pady=(3, 10))
        bar = ttk.Frame(frame); bar.pack(fill="x", pady=8)
        ttk.Button(bar,text="Importar port (analizar)",command=self.plan_port).pack(side="left",padx=4)
        ttk.Button(frame,text="Preparar manifiesto nativo SMG…",command=self.native_draft).pack(anchor="w",pady=4)
        ttk.Button(frame,text="Preparar catálogo firmado con SMG…",command=self.native_release).pack(anchor="w",pady=4)
        ttk.Button(bar, text="Analizar archivos", style="Accent.TButton", command=self.plan).pack(side="left")
        ttk.Button(bar, text="Abrir plan existente…", command=self.open_plan).pack(side="left", padx=8)
        ttk.Button(bar, text="Importar plan aprobado…", command=self.import_approved).pack(side="left", padx=8)
        self.plan_summary = tk.StringVar(value="Sin plan. No se copiará ni sobrescribirá ningún juego.")
        ttk.Label(frame, textvariable=self.plan_summary, wraplength=970).pack(anchor="w", pady=8)
        self.plan_filter = tk.StringVar(value="Todos")
        ttk.Combobox(frame, textvariable=self.plan_filter, values=["Todos", *PLAN_LABELS.values()],
                     state="readonly", width=25).pack(anchor="w", pady=(0, 8))
        self.plan_filter.trace_add("write", lambda *_: self.render_plan())
        self.plan_table = self.tree(frame, ("path", "system", "size", "state"),
                                    ("Destino previsto", "Sistema", "Tamaño", "Resultado"),
                                    (600, 110, 100, 180))

    def build_editor(self):
        frame = self.editor_tab
        self.heading(frame, "Preparar catálogo incremental", "Reutiliza entregas C13 existentes; no realiza peticiones a ScreenScraper.")
        self.batch = tk.StringVar()
        self.input_row(frame, "Carpeta de lotes C13", self.batch, "dir")
        bar = ttk.Frame(frame); bar.pack(fill="x", pady=12)
        ttk.Button(bar, text="Preparar catálogo sin firma", style="Accent.TButton", command=self.catalog).pack(side="left")
        ttk.Button(bar, text="Reconciliar copia editorial", command=self.editorial).pack(side="left", padx=10)
        nextbar=ttk.Frame(frame); nextbar.pack(fill="x",pady=6)
        ttk.Button(nextbar,text="Scraping de juegos nuevos…",command=self.scrape).pack(side="left")
        ttk.Button(nextbar,text="Completar fichas pendientes…",command=lambda:self.scrape_repair(all_pending=True)).pack(side="left")
        ttk.Button(nextbar,text="Firmar candidato local…",command=self.seal).pack(side="left",padx=8)
        ttk.Button(nextbar,text="Publicar en GitHub…",command=self.publish_catalog).pack(side="left",padx=8)
        self.editor_info = tk.StringVar(value="La firma crea un commit local verificable. No se publica en GitHub. El scraping acepta RW; verifica la estabilidad de los recursos.")
        ttk.Label(frame, textvariable=self.editor_info, wraplength=920).pack(anchor="w", pady=12)
        self.editor_log = tk.Text(frame, bg=PANEL, fg=FG, relief="flat", height=18, padx=12, pady=10)
        self.editor_log.pack(fill="both", expand=True); self.editor_log.configure(state="disabled")

    def build_tasks(self):
        frame = self.tasks_tab
        self.heading(frame, "Cola de tareas", "Una tarea a la vez. Con servicio activo, los lotes de manifiestos se recuperan tras reinicio.")
        self.task_table = self.tree(frame, ("detail", "state", "created"),
                                    ("Tarea", "Estado", "Creada"), (450, 180, 190))
        self.task_table.bind("<<TreeviewSelect>>", lambda _: self.show_task())
        bar = ttk.Frame(frame); bar.pack(fill="x", pady=8)
        ttk.Button(bar, text="Cancelar seleccionada", command=self.cancel).pack(side="left")
        ttk.Button(bar, text="Ver resultado", command=self.open_result).pack(side="left", padx=8)
        if getattr(self.args,"persistent",False):
            ttk.Button(bar,text="Reanudar lote",command=self.resume_batch).pack(side="left",padx=4)
        self.activity = ttk.Progressbar(bar, mode="indeterminate", length=120)
        self.activity.pack(side="right")
        self.task_log = tk.Text(frame, bg=PANEL, fg=FG, height=9, relief="flat", padx=10, pady=8)
        self.task_log.pack(fill="x"); self.task_log.configure(state="disabled")
        self.refresh_jobs()

    def build_setup(self):
        frame = self.setup_tab
        self.heading(frame, "Fuentes de trabajo", "El commit de distribución y la clave pública fijan la base de lectura. La vista candidata es local y no firmada.")
        self.dist = tk.StringVar(value=str(self.args.dist))
        self.ref = tk.StringVar(value=self.args.ref)
        self.key = tk.StringVar(value=str(self.args.public_key))
        self.stage = tk.StringVar(value=str(self.args.stage or ""))
        self.db = tk.StringVar(value=str(self.args.database or ""))
        self.planner = tk.StringVar(value=str(self.args.planner))
        self.worker = tk.StringVar(value=str(getattr(self.args,"worker",self.args.planner.with_name("gamingcloud-worker.py"))))
        for label, var, mode in (("Repositorio distribución", self.dist, "dir"), ("Commit de referencia", self.ref, None),
                ("Clave pública", self.key, "file"), ("Catálogo candidato", self.stage, "dir"),
                ("Base editorial SQLite", self.db, "file"), ("Planificador Skyscraper", self.planner, "file"), ("Worker Skyscraper N21",self.worker,"file")):
            self.input_row(frame, label, var, mode)
        ttk.Button(frame, text="Cargar biblioteca", style="Accent.TButton", command=self.load_library).pack(anchor="w", pady=12)
        ttk.Label(frame, text="Carpeta de resultados: " + str(self.jobs.state), style="Muted.TLabel",
                  wraplength=900).pack(anchor="w", pady=8)

    def show_workspace(self, doc):
        for var, key in ((self.dist,"dist"),(self.ref,"ref"),(self.key,"public-key"),
                         (self.stage,"stage"),(self.db,"database")):
            var.set(doc[key])

    def load_library(self):
        if self.pending_load is not None:
            messagebox.showinfo("Biblioteca","Espera a que termine la carga actual.",parent=self.root); return
        current = workspace.read(self.jobs.state)
        fields = (self.dist.get(),self.ref.get(),self.key.get(),self.stage.get(),self.db.get())
        if current != self.workspace:
            self.workspace = current
            if current is not None:
                self.show_workspace(current)
                fields = (current["dist"],current["ref"],current["public-key"],current["stage"],current["database"])
        if current is not None and fields != tuple(current[k] for k in ("dist","ref","public-key","stage","database")):
            if not messagebox.askyesno("Cambiar biblioteca activa",
                    "Se conservará el candidato anterior en disco. ¿Activar explícitamente estas otras rutas?",
                    parent=self.root):
                self.show_workspace(current)
                return
        self.subtitle.set("Validando catálogo…")
        self.loading_workspace = current
        def verify():
            lib = Library.load(*fields[:3], fields[3] or None, fields[4] or None)
            wanted = (current is None or fields != tuple(current[k] for k in ("dist","ref","public-key","stage","database")))
            active = workspace.activate(self.jobs.state,current,*fields) if wanted else current
            if workspace.read(self.jobs.state) != active or lib.manifest["generation"] != active["generation"]:
                raise ValueError("WORKSPACE_CHANGED")
            return lib, active
        self.pending_load = self.pool.submit(verify)

    def use_job_result(self, jid, **changes):
        previous = self.jobs.rows[jid].get("workspace")
        if previous is None:
            raise ValueError("Resultado anterior a la persistencia; usa recuperación explícita.")
        self.workspace = workspace.choose(self.jobs.state,previous,**changes)
        self.show_workspace(self.workspace)
        self.load_library()

    def loaded(self):
        self.platform_labels={f"{platform_name(p)} [{p}]":p for p in {r["platform"] for r in self.library.games.values()}}
        self.platform_box.configure(values=["Todas", *sorted(self.platform_labels)])
        self.platform.set("Todas")
        counts = self.library.counts()
        total = len(self.library.games)
        for label, value in (("Juegos", total), ("Completos", counts["READY"]), ("Incompletos", counts["INCOMPLETE"]),
                             ("Ports nativos", counts["NATIVE"]),
                             ("Sin estado / otros", total-counts["READY"]-counts["INCOMPLETE"]-counts["NATIVE"])):
            self.metric[label].set(f"{value:,}".replace(",", "."))
        rev = self.library.manifest["revision"]
        from gaming_manager_repair import plan
        pending=len(plan(self.library))
        self.subtitle.set(f"Revisión {rev} · {pending} fichas con datos ausentes · " + ("Vista candidata local, no firmada" if self.library.stage else "Base Git autenticada (local o remota)"))
        self.filter()

    def filter(self):
        if self.library is None:
            return
        reverse = {value: key for key, value in STATUS.items()}
        self.ids = self.library.select(self.query.get(), getattr(self,"platform_labels",{}).get(self.platform.get(),""),
                                      reverse.get(self.filter_state.get(), ""), self.missing.get())
        self.page = 0
        self.apply_sort()
        self.render_page()

    def sort(self,column):
        self.sort_desc = not self.sort_desc if self.sort_column==column else False
        self.sort_column=column
        self.apply_sort(); self.page=0; self.render_page()

    def apply_sort(self):
        if self.library is None: return
        def key(gid):
            row=self.library.games[gid]
            value={"title":row["title"].casefold(),"system":platform_name(row["platform"]).casefold(),"status":STATUS[self.library.state(gid)],"media":len(row["images"])}[self.sort_column]
            return value,gid
        self.ids.sort(key=key,reverse=self.sort_desc)

    def turn_page(self, delta):
        self.page = max(0, min(self.page+delta, max(0, (len(self.ids)-1)//PAGE)))
        self.render_page()

    def render_page(self):
        if self.library is None:
            return
        self.games.delete(*self.games.get_children())
        start = self.page*PAGE
        for gid in self.ids[start:start+PAGE]:
            row = self.library.games[gid]
            self.games.insert("", "end", iid=gid, values=(row["title"], platform_name(row["platform"]),
                        STATUS[self.library.state(gid)], f"{len(row['images'])}/3"))
        self.pagination.set(f"{len(self.ids)} juegos · Página {self.page+1}/{max(1,(len(self.ids)+PAGE-1)//PAGE)}")

    def set_text(self, widget, text):
        widget.configure(state="normal"); widget.delete("1.0", "end"); widget.insert("1.0", text); widget.configure(state="disabled")

    def show_game(self, event=None):
        selected = self.games.selection()
        if not selected or self.library is None:
            self.game_title.set("Selecciona un juego")
            self.game_meta.set(""); self.set_text(self.description, "")
            self.picture.configure(image="", text="Sin imagen", height=11)
            self.image_token = None
            return
        gid = selected[0]; row = self.library.games[gid]
        self.game_title.set(row["title"])
        self.game_meta.set(f"{platform_name(row['platform'])} · {STATUS[self.library.state(gid)]}\n{self.library.resolver.get(gid, 'Port nativo · manifiesto independiente')}")
        detail = "\n".join(f"{LABELS[key]}: {float(row[key])*10:.1f}/10" if key=="rating" else f"{LABELS[key]}: {row[key]}" for key in ("developer", "publisher", "genre", "release_date", "players", "rating", "region", "language") if key in row)
        self.set_text(self.description, (row.get("description") or "Sin descripción") + ("\n\n"+detail if detail else ""))
        self.request_image()

    def request_image(self):
        selected = self.games.selection()
        if not selected or self.library is None:
            return
        gid, role = selected[0], self.image_role.get()
        self.image_token = (id(self.library), gid, role)
        self.picture.configure(image="", text="Cargando imagen…", height=11)
        # Discard queued image requests; decoding/I/O never blocks the UI.
        if self.image_future is not None:
            self.image_future.cancel()
        lib = self.library
        self.image_future = self.pool.submit(self.decode_image, lib, gid, role, self.image_token)

    @staticmethod
    def decode_image(library, gid, role, token):
        raw = library.image(gid, role)
        if raw is None:
            return token, None
        from PIL import Image
        with Image.open(io.BytesIO(raw)) as image:
            if image.width * image.height > 32_000_000 or getattr(image, "n_frames", 1) != 1:
                raise ValueError("IMAGE_LIMIT")
            image.thumbnail((350, 240))
            return token, image.convert("RGBA")

    def base_fields(self):
        return {"dist": self.dist.get(), "ref": self.ref.get(), "public-key": self.key.get()}

    def submit(self, action, fields):
        try:
            if self.pending_load is not None:
                raise ValueError("Espera a que se valide la biblioteca activa.")
            jid = self.jobs.submit(action, fields)
            self.refresh_jobs()
            self.notebook.select(self.tasks_tab)
            return jid
        except (OSError, ValueError, KeyError) as exc:
            if action in {"seal","catalog","native-seal","native-release"}:
                from gaming_manager_diagnostics import lines
                from lib.rclone_two_mount_journal import _replace_private
                safe = lines(action, exc)
                try:
                    _replace_private(self.jobs.state/"last-submission-diagnostic.log",safe.encode())
                except OSError:
                    pass
                messagebox.showerror("Tarea bloqueada", safe, parent=self.root)
            else:
                messagebox.showerror("Tarea bloqueada", str(exc), parent=self.root)
            return False

    def plan(self):
        self.submit("plan", {"source": self.source.get(), "platform": self.import_platform.get().strip().lower()})

    def build_native(self):
        frame=self.native_tab
        self.heading(frame,"Ports nativos","Biblioteca complementaria · no altera los juegos existentes.")
        self.native_info=tk.StringVar(value="Pendiente de validar biblioteca")
        ttk.Label(frame,text="Super Mario Galaxy",font=("Sans",18,"bold")).pack(anchor="w",pady=(12,8))
        ttk.Label(frame,text="RMGE01 · ARM64 · NG acreditado desde USB · 3,39 GB de datos").pack(anchor="w")
        ttk.Label(frame,textvariable=self.native_info,wraplength=540 if self.compact else 680).pack(anchor="w",pady=8)
        native_actions=ttk.Frame(frame)
        native_actions.pack(anchor="w",fill="x")
        ttk.Button(native_actions,text="Preparar catálogo firmado (local)…",command=self.native_release).pack(side="left",pady=4)
        ttk.Button(native_actions,text="Manifiesto sin firma…",command=self.native_draft).pack(side="left",padx=6,pady=4)
        ttk.Separator(frame).pack(fill="x",pady=8)
        ttk.Label(frame,text="Perfilador automático SquashFS",font=("Sans",13,"bold")).pack(anchor="w")
        ttk.Button(frame,text="Analizar imagen local y generar perfil NG/NE…",command=self.port_profile).pack(anchor="w",pady=4)
        ttk.Button(frame,text="Procesar bandeja de evidencias y optimizar…",
                   command=lambda:self.port_task_config("port-evidence-cycle")).pack(anchor="w",pady=4)
        ttk.Button(frame,text="Conexión MASTER · LAN y evidencias…",command=self.master_lan).pack(anchor="w",pady=4)
        ttk.Button(frame,text="Verificar Galaxy existente (sin reconstruir)…",
                   command=lambda:self.port_task_config("port-galaxy-check")).pack(anchor="w",pady=4)
        ttk.Label(frame,text="Borradores locales · perfil físico y publicación pendientes",
                  style="Muted.TLabel").pack(anchor="w",pady=4)
        ttk.Label(frame,text="La ejecución remota y la descarga en EmuELEC requieren el contrato definitivo y la validación física.",wraplength=680,style="Muted.TLabel").pack(anchor="w",pady=12)

    def master_lan(self):
        from gaming_manager_lan import load, save, probe, last_received
        state=Path(self.jobs.state)
        try:
            row=load(state)
        except (OSError,ValueError,TypeError):
            messagebox.showerror("MASTER LAN","Configuración privada inválida.",parent=self.root)
            return
        win=tk.Toplevel(self.root)
        win.title("MASTER · red LAN")
        win.transient(self.root)
        panel=ttk.Frame(win,padding=16)
        panel.pack(fill="both",expand=True)
        fields={}
        for i,(key,label) in enumerate((("host","IP de MASTER"),("port","Puerto SSH"),("user","Usuario SSH"))):
            ttk.Label(panel,text=label).grid(row=i,column=0,sticky="w",pady=4)
            fields[key]=tk.StringVar(value=str(row[key]))
            ttk.Entry(panel,textvariable=fields[key],width=24).grid(row=i,column=1,sticky="ew",pady=4)
        status=tk.StringVar()
        last=tk.StringVar()
        ttk.Label(panel,textvariable=status,wraplength=460).grid(row=4,column=0,columnspan=2,sticky="w",pady=6)
        ttk.Label(panel,textvariable=last,wraplength=460).grid(row=5,column=0,columnspan=2,sticky="w",pady=6)
        def refresh():
            try:
                received=last_received(state)
                last.set("Última evidencia SSH: "+(received["received_at"]+" · "+received["id"][:16] if received else "Sin recepción acreditada"))
            except (OSError,ValueError,RuntimeError):
                last.set("Ledger no disponible")
            except Exception:
                last.set("Ledger no disponible")
        def store():
            try:
                save(state,{"host":fields["host"].get().strip(),"port":int(fields["port"].get()),"user":fields["user"].get().strip()})
                status.set("Guardado. Si cambia el destino, revisar la confianza y autorización SSH.")
                refresh()
                return True
            except (OSError,ValueError,TypeError):
                status.set("Configuración inválida: solo IPv4 LAN privada y puerto válido.")
                return False
        def check():
            if not store(): return
            button.state(["disabled"])
            status.set("Comprobando ruta LAN y autenticación SSH…")
            pool=ThreadPoolExecutor(max_workers=1)
            future=pool.submit(probe,state)
            pool.shutdown(wait=False)
            def poll():
                if not win.winfo_exists(): return
                if not future.done():
                    win.after(150,poll);return
                try:
                    r=future.result()
                    status.set(f'Ubuntu: {r["source"]} · {r["interface"]} · TCP: {r["tcp"]} · SSH: {r["authentication"]}')
                except Exception:
                    status.set("HOLD: ruta LAN directa no acreditada o prueba fallida.")
                button.state(["!disabled"])
                refresh()
            win.after(150,poll)
        ttk.Button(panel,text="Guardar",command=store).grid(row=3,column=0,sticky="w",pady=8)
        button=ttk.Button(panel,text="Comprobar conexión",command=check)
        button.grid(row=3,column=1,sticky="e",pady=8)
        ttk.Button(panel,text="Actualizar última evidencia",command=refresh).grid(row=6,column=0,columnspan=2,sticky="w")
        status.set("Sin comprobar · transporte de laboratorio")
        refresh()

    def port_profile(self):
        from gaming_manager_port_tasks import profile_request
        port=native_picker(title="Manifiesto de recursos del port (JSON)",
                           filetypes=[("JSON","*.json")],parent=self.root)
        if not port: return
        bundle=native_picker(directory=True,title="Carpeta SquashFS preparada (imagen, árbol e inventario)",parent=self.root)
        if not bundle: return
        mbps=simpledialog.askinteger("Red de referencia","Velocidad nominal (Mbps)",initialvalue=100,
                                     minvalue=1,maxvalue=10000,parent=self.root)
        if mbps is None: return
        try:
            self.submit("port-profile",{"request":profile_request(port,bundle,mbps*1000000)})
        except (OSError,ValueError,TypeError,KeyError) as exc:
            messagebox.showerror("Perfil bloqueado",str(exc),parent=self.root)

    def port_task_config(self, action):
        from gaming_manager_port_tasks import pinned_request, MAX_REQUEST
        from lib import gaming_runtime_evidence_export as ex
        path=native_picker(title="Configuración local aprobada (sin claves privadas)",
                           filetypes=[("JSON","*.json")],parent=self.root)
        if not path: return
        try:
            config=ex.decode(ex.private_read(Path(path),MAX_REQUEST),MAX_REQUEST)
            self.submit(action,{"request":pinned_request(action,config)})
        except (OSError,ValueError,TypeError,KeyError):
            messagebox.showerror("Tarea bloqueada","Configuración privada inválida o incompleta.",parent=self.root)

    def show_port_result(self, output, action):
        report=c.decode(read_handoff(output,"report.json",16*1024**2))
        if (report.get("schema")!="gaming-manager-port-task/1" or report.get("action")!=action
                or any(report.get(k) is not False for k in ("validated","eligible_for_signing","signed","published"))):
            raise ValueError("Informe de perfil inválido")
        result=report["result"]
        lines=[result["status"],"Homologación física y publicación: HOLD"]
        if action=="port-profile":
            draft=result["profile"]
            lines.append(f'Referencia: {draft["reference_link_bps"]/1000000:g} Mbps')
            for target,config in sorted(draft["descriptor_draft"]["profiles"].items()):
                lines.append(f'{target}: {config["strategy"]} · {human_bytes(config["preload_bytes"])}')
            for row in result["simulation"]["results"]:
                lines.append(f'{row["target"]} / {row["scenario"]}: {row["recommendation"]}')
        elif action=="port-evidence-cycle":
            lines.append(f'Importadas: {len(result["imported"])} · existentes: {len(result["existing"])} · rechazadas: {len(result["rejected"])}')
            review=result["review"]
            if review:
                lines.append("Revisión propuesta: "+str(review["descriptor_draft"]["profile_revision"]))
                for target,diag in sorted(review["targets"].items()):
                    lines.append(f'{target}: {diag["state"]} · evidencias: {len(diag["evidence_used"])}')
        else:
            lines.append("Imagen: "+result["integrity"]["image_sha256"])
            lines.append("Verity: "+result["integrity"]["verity_verify"])
        lines.append("Informe completo: "+str(output/"report.json"))
        self.editor_info.set("Perfil de port · "+result["status"])
        self.set_text(self.editor_log,"\n".join(lines))
        self.notebook.select(self.editor_tab)

    def native_release(self):
        if self.library is None or self.workspace is None:
            messagebox.showinfo("Firma nativa","Carga primero la biblioteca activa.",parent=self.root)
            return
        inventory=native_picker(title="Inventario SMG acreditado",filetypes=[("JSON","*.json")],initialdir=str(Path.home()/"Downloads"),parent=self.root)
        if not inventory: return
        key=native_picker(title="Clave existente navigation-signing.pem",initialdir=str(Path.home()/".config/masqelec/gaming-producer"),parent=self.root)
        if key and simpledialog.askstring("Firma nativa","Firmar el catálogo activo y SMG en un candidato Git local. No se publicará ni cambiará la biblioteca activa. Escribe FIRMAR:",parent=self.root)=="FIRMAR":
            self.submit("native-release",{**self.base_fields(),"inventory":inventory,"signing-key":key,
                       "state":self.jobs.state,"stage":self.library.stage or "",
                       "generation":self.library.manifest["generation"],"approved":True})

    def native_draft(self):
        path=native_picker(title="Inventario SMG acreditado",filetypes=[("JSON","*.json")],parent=self.root)
        if path:
            self.submit("native-draft",{"inventory":path})

    def native_seal(self):
        if self.library is None or self.library.stage is not None:
            messagebox.showinfo("Firma nativa","Selecciona primero una base autenticada sin candidato editorial pendiente.",parent=self.root)
            return
        inventory=native_picker(title="Inventario SMG acreditado",filetypes=[("JSON","*.json")],parent=self.root)
        if not inventory: return
        key=native_picker(title="Clave privada existente",parent=self.root)
        if key and simpledialog.askstring("Firma nativa","Candidato Git local; sin publicar ni habilitar juego. Escribe FIRMAR:",parent=self.root)=="FIRMAR":
            self.submit("native-seal",{**self.base_fields(),"inventory":inventory,"signing-key":key,"approved":True})

    def plan_port(self):
        path=native_picker(directory=True,title="Carpeta con ports/ y ports_scripts/",parent=self.root)
        if path:
            self.source.set(path); self.import_platform.set("ports"); self.plan()

    def open_plan(self):
        path = native_picker(directory=True,parent=self.root)
        if path:
            self.load_plan(Path(path))

    def load_plan(self, path):
        self.plan_path=None; self.plan_sha=None; self.plan_rows=[]
        self.render_plan()
        try:
            self.plan_rows, counts, sha = import_review(path)
            self.plan_path, self.plan_sha = Path(path)/"plan.json", sha
            self.plan_summary.set(" · ".join(f"{PLAN_LABELS[k]}: {v}" for k,v in sorted(counts.items())) +
                                  f"  |  SHA-256 {sha[:16]}…")
            self.render_plan()
            self.notebook.select(self.import_tab)
            review=Path(path)/"review.json"
            if review.is_file():
                report=c.decode(read_handoff(Path(path),"review.json",8*1024**2))
                items=report["items"]
                details="\n".join(f"{r['source']}: {r['reason']}" for r in items[:20])
                self.plan_summary.set(self.plan_summary.get()+f" · {len(items)} pendientes de revisar")
                messagebox.showwarning("Archivos sin importar",f"{len(items)} archivos quedaron fuera del plan. "
                    "Los demás se pueden importar por separado si no tienen conflictos. "
                    "Resuelve la plataforma o dependencias y vuelve a planificar.\n\n"+details,parent=self.root)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            messagebox.showerror("Plan no válido", str(exc), parent=self.root)

    def render_plan(self):
        self.plan_table.delete(*self.plan_table.get_children())
        wanted = self.plan_filter.get()
        rows = [r for r in self.plan_rows if wanted == "Todos" or PLAN_LABELS[r["state"]] == wanted]
        for r in rows[:5000]:
            self.plan_table.insert("", "end", values=(r["destination"], r["platform"],
                                     human_bytes(r["size"]), PLAN_LABELS[r["state"]]))
        if len(rows) > 5000:
            self.status.set("Vista limitada a 5.000 filas; el plan JSON conserva todas.")

    def catalog(self):
        try:
            batches = batch_dirs(self.batch.get()) if self.batch.get() else []
            batches=list(dict.fromkeys([*batches,*self.extra_batches]))
            fields={**self.base_fields(),"batches":batches}
            if self.library and self.library.stage: fields["previous-stage"]=self.library.stage
            self.submit("catalog",fields)
        except (OSError, ValueError) as exc:
            messagebox.showerror("Lotes inválidos", str(exc), parent=self.root)

    def editorial(self):
        if self.library is None or self.library.mapping is None or not self.db.get():
            messagebox.showinfo("Plan editorial", "Carga un catálogo candidato y una base editorial.", parent=self.root)
            return
        self.submit("scraper-preview", {"planner": self.planner.get(), "database": self.db.get(),
                                       "mapping": self.library.mapping})

    def candidate_fields(self):
        if self.library is None or self.library.stage is None:
            raise ValueError("Carga primero un candidato local")
        return {**self.base_fields(),"stage":self.library.stage,"generation":self.library.manifest["generation"]}

    def import_approved(self):
        if not self.plan_path or not self.plan_rows:
            messagebox.showinfo("Importación","Analiza y revisa primero un plan.",parent=self.root); return
        if any(row["state"] not in {"NEW","IDENTICAL"} for row in self.plan_rows):
            blocked=Counter(r["state"] for r in self.plan_rows if r["state"] not in {"NEW","IDENTICAL"})
            details="\n".join(f"{PLAN_LABELS[k]}: {v}" for k,v in blocked.items())
            messagebox.showerror("Importación","El plan no se puede transferir:\n"+details+"\nRevisa las filas marcadas.",parent=self.root); return
        probe=simpledialog.askstring("Prueba de transporte","Identificador de prueba crypt PASS del mismo acceso OneDrive:",parent=self.root)
        if not probe: return
        count=sum(row["state"]=="NEW" for row in self.plan_rows)
        size=sum(row["size"] for row in self.plan_rows if row["state"]=="NEW")
        answer=simpledialog.askstring("Confirmar escritura real",
            f"{count} nuevos · {human_bytes(size)}\nSHA del plan: {self.plan_sha}\n"
            "RW permitido. Confirma que NO hay otros escritores ni cargas pendientes. "
            "Escribe IMPORTAR para autorizar este plan exacto:",parent=self.root)
        if answer=="IMPORTAR":
            self.submit("import",{"plan":self.plan_path,"sha256":self.plan_sha,"probe":probe.strip(),"approved":True})

    def edit_game(self):
        selected=self.games.selection()
        if len(selected)!=1 or not self.library or not self.library.stage:
            messagebox.showinfo("Editor","Selecciona un juego del candidato local.",parent=self.root); return
        gid=selected[0]; row=self.library.games[gid]
        if row.get("format") == "native":
            messagebox.showinfo("Editor", "La ficha nativa está vinculada al manifiesto firmado.", parent=self.root); return
        if any(j["status"] in {"RUNNING","QUEUED"} for j in self.jobs.rows.values()):
            messagebox.showinfo("Editor","Espera a que termine la tarea pendiente.",parent=self.root); return
        fields=self.candidate_fields()
        win=tk.Toplevel(self.root); win.title("Editar ficha · candidato local"); win.transient(self.root)
        win.configure(bg=BG); win.geometry("650x730")
        frame=ttk.Frame(win,padding=10); frame.pack(fill="both",expand=True)
        variables={}
        for key in ("title","developer","publisher","genre","release_date","players","rating","region","language"):
            var=variables[key]=tk.StringVar(value=str(row.get(key,"")))
            self.input_row(frame,LABELS[key]+(" (0–1)" if key=="rating" else ""),var)
        ttk.Label(frame,text="Fecha: AAAA (01/01 convencional), DD/MM/AAAA o AAAA-MM-DD.\nValoración: 0,8 · 8/10 · 80%.",style="Muted.TLabel",wraplength=600).pack(anchor="w",pady=(2,6))
        ttk.Label(frame,text="Descripción").pack(anchor="w")
        desc=tk.Text(frame,height=5,wrap="word",bg=PANEL,fg=FG,insertbackground=FG,relief="solid",borderwidth=1); desc.pack(fill="x"); desc.insert("1.0",row.get("description",""))
        images={}
        def pick(role):
            path=native_picker(parent=win,title="Seleccionar imagen",filetypes=[("Imágenes","*.png *.jpg *.jpeg *.webp")])
            if path:
                try:
                    image,_=image_data(path)
                    images[role]={"path":path,"sha256":image["sha256"]}
                    image_status.set("Imágenes seleccionadas: "+", ".join(images))
                except Exception as exc: messagebox.showerror("Imagen inválida",str(exc),parent=win)
        bar=ttk.Frame(frame); bar.pack(fill="x",pady=5)
        for label,role in (("Carátula","cover"),("Logo","logo"),("Captura","screenshot")):
            ttk.Button(bar,text=label,command=lambda r=role:pick(r)).pack(side="left")
        image_status=tk.StringVar(value="Conservar imágenes existentes")
        ttk.Label(frame,textvariable=image_status).pack(anchor="w")
        def save():
            try:
                if self.workspace is None or self.workspace["generation"] != fields["generation"]:
                    raise ValueError("La biblioteca cambió. Abre de nuevo la ficha antes de guardar.")
                if self.pending_load is not None or any(j["status"] in {"RUNNING","QUEUED"} for j in self.jobs.rows.values()):
                    raise ValueError("Espera a que termine la tarea pendiente.")
                changes=parse_editor_fields(row,{k:v.get() for k,v in variables.items()},desc.get("1.0","end-1c"))
                if not changes and not images: win.destroy(); return
                raw=c.encode({"game":gid,"changes":changes,"images":images})
                with tempfile.NamedTemporaryFile(dir=self.jobs.state,suffix=".json") as f:
                    f.write(raw); f.flush()
                    submitted=self.submit("edit",{**fields,"request":Path(f.name),"request-sha256":c.digest(raw)})
                if submitted:
                    save_button.configure(state="disabled")
                    image_status.set("Guardando… la ventana se cerrará cuando se verifique.")
                    def finish():
                        if not win.winfo_exists(): return
                        status=self.jobs.rows.get(submitted,{}).get("status")
                        if status=="DONE":
                            win.destroy()
                        elif status in {"FAILED","CANCELLED","INTERRUPTED"}:
                            save_button.configure(state="normal")
                            image_status.set("Guardado no aplicado. Los datos del formulario se conservan.")
                            log=self.jobs.log(submitted)
                            messagebox.showerror("Guardado no aplicado",log[-1200:] or status,parent=win)
                        else:
                            win.after(450,finish)
                    win.after(450,finish)
            except (ValueError,OSError) as exc: messagebox.showerror("Edición",str(exc),parent=win)
        save_button=ttk.Button(frame,text="Guardar cambios",style="Accent.TButton",command=save)
        save_button.pack(anchor="w",pady=8)

    def scrape_one(self):
        try: fields=self.candidate_fields()
        except ValueError as exc: messagebox.showinfo("Scraping",str(exc),parent=self.root); return
        selected=self.games.selection()
        if len(selected)!=1:
            messagebox.showinfo("Scraping","Selecciona exactamente un juego.",parent=self.root); return
        gid=selected[0]
        if gid not in self.library.resolver:
            messagebox.showinfo("Scraping","Los ports nativos utilizan su manifiesto, no scraping de ROM.",parent=self.root); return
        query=simpledialog.askstring("ScreenScraper","Título de búsqueda o gameid=123. Se realizará una consulta manual; no se cambia la ROM.",
                                      initialvalue=self.library.games[gid]["title"],parent=self.root)
        if query and messagebox.askyesno("ScreenScraper","¿Autorizar una búsqueda real? El resultado se revisará antes de incorporarlo.",parent=self.root):
            self.submit("scrape-one",{**fields,"worker":self.worker.get(),"game":gid,"query":query,"approved":True})

    def scrape_repair(self, all_pending=False):
        from gaming_manager_repair import plan, PROVIDERS, policy, policy_path
        try:
            fields=self.candidate_fields()
            available=policy(policy_path())
            ready=provider_choices(self.db.get(),available)
            if not ready:
                raise ValueError("No hay proveedores autorizados con configuración válida.")
        except (ValueError,OSError) as exc:
            messagebox.showinfo("Multiproveedor","Configura proveedores autorizados en scraper-providers.json. "+str(exc),parent=self.root)
            return
        rows=plan(self.library)
        eligible={r["game"] for r in rows if r["qualified"]}
        selected=[] if all_pending else list(self.games.selection())
        if not all_pending and (not selected or not set(selected)<=eligible):
            messagebox.showinfo("Multiproveedor","Selecciona juegos con datos ausentes y plataforma admitida.",parent=self.root)
            return
        if not eligible or len(selected)>100:
            messagebox.showinfo("Multiproveedor","No hay juegos pendientes o la selección supera 100.",parent=self.root)
            return
        names={"launchbox":"LaunchBox","screenscraper":"ScreenScraper","thegamesdb":"TheGamesDB",
               "mobygames":"MobyGames","igdb":"IGDB","openretro":"OpenRetro"}
        choices={"Automático (proveedores autorizados)": "auto",
                 **{f"{names[p]} · máximo {available[p]} consultas":p for p in ready}}
        class ProviderDialog(simpledialog.Dialog):
            def body(self, master):
                ttk.Label(master,text="Proveedor de metadatos").pack(anchor="w",pady=6)
                self.combo=ttk.Combobox(master,state="readonly",values=list(choices),width=42)
                self.combo.current(0)
                self.combo.pack(fill="x",pady=6)
                return self.combo
            def apply(self):
                self.result=choices[self.combo.get()]
        choice=ProviderDialog(self.root,title="Completar datos ausentes").result
        if choice is None: return
        limit=len(selected) if selected else simpledialog.askinteger("Completar fichas","Pendientes: "+str(len(eligible))+". Máximo a revisar:",
                      minvalue=1,maxvalue=min(100,len(eligible)),initialvalue=min(10,len(eligible)),parent=self.root)
        if not limit: return
        query=None
        if choice!="auto" and len(selected)==1:
            query=simpledialog.askstring("Búsqueda opcional",
                                          "ID de LaunchBox (gameid=123) o vacío para buscar por ROM." if choice=="launchbox" else "Introduce un título/consulta o deja vacío para buscar por ROM.",
                                          initialvalue="",parent=self.root)
            if query is None: return
            query=query.strip() or None
        if messagebox.askyesno("Completar fichas","¿Autorizar consultas reales? Solo se añadirán datos ausentes a un candidato sin firma. Se revisará antes de activarlo.",parent=self.root):
            self.submit("scrape-repair",{**fields,"worker":self.worker.get(),"database":self.db.get(),
                        "provider":choice,"limit":str(limit),"games":",".join(selected),"query":query,"approved":True})

    def withdraw_plan(self):
        try: fields=self.candidate_fields()
        except ValueError as exc: messagebox.showinfo("Retirada",str(exc),parent=self.root); return
        selected=self.games.selection()
        if selected and messagebox.askyesno("Plan de retirada",f"Revisar {len(selected)} juegos seleccionados. No se elimina ningún recurso.",parent=self.root):
            self.submit("withdraw-plan",{**fields,"games":",".join(selected)})

    def scrape(self):
        try: fields=self.candidate_fields()
        except ValueError as exc: messagebox.showinfo("Scraping",str(exc),parent=self.root); return
        n=simpledialog.askinteger("Nuevos juegos","Máximo de juegos nuevos (1–100). No repite READY ni intentos anteriores.",minvalue=1,maxvalue=100,initialvalue=10,parent=self.root)
        if n and messagebox.askyesno("ScreenScraper","Se consumirán peticiones reales. Solo novedades, con recursos estables. ¿Continuar?",parent=self.root):
            self.submit("scrape",{**fields,"worker":self.worker.get(),"limit":str(n),"database":self.db.get(),"approved":True})

    def seal(self):
        try: fields=self.candidate_fields()
        except ValueError as exc: messagebox.showinfo("Firma",str(exc),parent=self.root); return
        keydir=native_picker(directory=True,title="Directorio privado de la clave de firma existente",
                             initialdir=str(Path.home()/".config/masqelec/gaming-producer"),parent=self.root)
        if keydir and simpledialog.askstring("Firma local","Se comprobarán todos los recursos vivos. No se publicará. Escribe FIRMAR:",parent=self.root)=="FIRMAR":
            self.submit("seal",{**fields,"key-directory":keydir,"approved":True})

    def manifests(self):
        gids = list(self.games.selection())
        if not gids or self.library is None:
            return
        if self.library.stage is not None:
            messagebox.showinfo("Manifiestos", "Carga la base GitHub firmada (sin carpeta candidata). "
                                "El productor exige inventario autenticado y recursos estables.", parent=self.root)
            return
        policy = native_picker(title="Política de dependencias firmada", parent=self.root)
        if not policy:
            return
        sha = simpledialog.askstring("Política", "SHA-256 aprobado de esta política:", parent=self.root)
        if sha:
            fields={**self.base_fields(),"policy":policy,"policy-sha256":sha,"games":gids}
            if messagebox.askyesno("Manifiestos","¿Firmar localmente con la clave existente? No = preparar sin firma.",parent=self.root):
                key=native_picker(title="Clave privada existente",parent=self.root)
                if not key: return
                if simpledialog.askstring("Firma","Escribe FIRMAR para autorizar:",parent=self.root)!="FIRMAR": return
                fields.update({"signing-key":key,"approved":True})
            self.submit("manifest",fields)

    def policy_fields(self):
        path=native_picker(title="Política de dependencias firmada",parent=self.root)
        if not path: return None
        sha=simpledialog.askstring("Política","SHA-256 aprobado:",parent=self.root)
        if not sha: return None
        return {"policy":path,"policy-sha256":sha.strip()}

    def batch_manifests(self):
        if self.library is None or self.library.stage is not None:
            messagebox.showinfo("Manifiestos","Carga primero una base autenticada, o firma el candidato local.",parent=self.root); return
        rules=self.policy_fields()
        if not rules: return
        fields={**self.base_fields(),**rules}
        fields["pending"]=messagebox.askyesno("Manifiestos","¿Solo pendientes? No = todos los válidos.",parent=self.root)
        if messagebox.askyesno("Firma","¿Firmar con la clave existente? No = generar sin firma.",parent=self.root):
            key=native_picker(title="Clave privada existente",parent=self.root)
            if not key or simpledialog.askstring("Firma","Escribe FIRMAR:",parent=self.root)!="FIRMAR": return
            fields.update({"signing-key":key,"approved":True})
        self.submit("batch",fields)

    def publish_catalog(self):
        if self.library is None or self.library.stage is not None:
            messagebox.showinfo("Publicar","Firma primero el candidato local.",parent=self.root); return
        parent=simpledialog.askstring("Publicación","Commit remoto esperado de lab/gaming-catalog-v2:",parent=self.root)
        if not parent: return
        fields={**self.base_fields(),"parent":parent.strip()}
        if messagebox.askyesno("Publicar","¿Incluir un lote de manifiestos firmado?",parent=self.root):
            batch=native_picker(directory=True,title="Resultado del lote firmado",parent=self.root)
            rules=self.policy_fields() if batch else None
            if not rules: return
            fields.update({"batch":batch,**rules})
        if simpledialog.askstring("Publicación real","Solo lab/gaming-catalog-v2. Verifica el catálogo y el lote. Escribe PUBLICAR:",parent=self.root)!="PUBLICAR": return
        self.submit("publish",{**fields,"approved":True})

    def resume_batch(self):
        jid=self.selected_job()
        if jid:
            try: self.jobs.resume(jid)
            except ValueError: messagebox.showinfo("Reanudar","Solo se reanudan lotes de manifiestos.",parent=self.root)

    def refresh_jobs(self):
        selected = self.task_table.selection()
        self.task_table.delete(*self.task_table.get_children())
        for jid, row in sorted(self.jobs.rows.items(), key=lambda pair: pair[1]["created"], reverse=True):
            self.task_table.insert("", "end", iid=jid, values=(TASKS[row["action"]], JOB_LABELS[row["status"]],
                                    datetime.fromtimestamp(row["created"]).strftime("%d/%m %H:%M:%S")))
        if selected and self.task_table.exists(selected[0]):
            self.task_table.selection_set(selected[0])

    def selected_job(self):
        selection = self.task_table.selection()
        return selection[0] if selection else None

    def show_task(self):
        jid = self.selected_job()
        log = self.jobs.log(jid) if jid else ""
        explanations={
            "ARCHIVE_AMBIGUOUS_OR_UNSUPPORTED":"El archivo contiene varias ROM o un formato no reconocido. Separa los títulos.",
            "ARCHIVE_DEPENDENCIES_REVIEW":"El archivo contiene dependencias; comprueba el conjunto completo antes de importar.",
            "ARCHIVE_UNSAFE_PATH":"Ruta no segura dentro del archivo; importación rechazada.",
            "ARCHIVE_CORRUPT_OR_ENCRYPTED":"Archivo corrupto, cifrado o no compatible.",
            "ARCHIVE_DESTINATION_COLLISION":"Dos archivos producirían el mismo destino. Revisa los nombres.",
            "LIBARCHIVE_MISSING":"Instala libarchive13t64 (o la versión disponible en Ubuntu).",
            "VFS_WRITES_PENDING_OR_UNVERIFIED":"Hay escrituras pendientes o no se puede certificar la caché VFS. Espera a que se estabilice; RW está permitido.",
            "SCRAPER_NO_MATCH":"No hay ficha válida para esa consulta. Cambia el título o prueba un ID.",
            "SCRAPER_PLATFORM_NOT_QUALIFIED":"Plataforma no homologada en el scraper existente.",
            "EDITORIAL_VALUE":"Campo editorial inválido; revisa el nombre del campo indicado.",
            "EDITORIAL_TEXT":"Título o descripción inválidos; revisa longitud y contenido.",
            "IMAGE_SIZE_LIMIT_8_MIB":"La imagen supera 8 MiB o está vacía.",
            "EDIT_IMAGE_CHANGED":"La imagen cambió desde que fue seleccionada; vuelve a elegirla.",
            "WORKSPACE_CHANGED":"La biblioteca cambió; abre la ficha de nuevo antes de editar.",
            "PRIVATE_DIRECTORY_UNSAFE":"El directorio privado debe pertenecer al usuario y tener permisos 0700. No se modificarán permisos automáticamente.",
            "PRIVATE_FILE_PERMISSIONS_UNSAFE":"El archivo privado tiene permisos inseguros. Comprueba el archivo de firma original.",
            "SIGNING_KEY_OR_CONFIG_UNSAFE":"La clave o configuración privada no supera los controles de identidad y permisos.",
            "LIVE_RESOURCES_CHANGED":"El inventario remoto no coincide con el candidato. Revisa las diferencias sin publicar.",
            "DIRECT_TIMESTAMP_UNVERIFIED":"No se puede determinar la revisión de un juego a partir de su fecha remota.",
            "RESOLUTION_INDEX_INVALID":"El índice de resolución no coincide con el catálogo.",
            "RESOLUTION_PATH_INVALID":"Un recurso no coincide con su identidad o plataforma.",
            "MISSING_GAMES_REQUIRE_REVIEW":"Faltan juegos ya publicados; no se elimina nada automáticamente.",
        }
        for code,msg in explanations.items():
            if "BLOCKED="+code in log: log+="\nDiagnóstico: "+msg
        if self.shown_log != (jid, log):
            self.set_text(self.task_log, log)
            self.shown_log = (jid, log)

    def cancel(self):
        jid = self.selected_job()
        if jid:
            self.jobs.cancel(jid); self.refresh_jobs()

    def open_result(self):
        jid = self.selected_job()
        if jid is None:
            return
        try:
            action = self.jobs.rows[jid]["action"]
            if action=="scrape" and self.jobs.rows[jid]["status"]=="FAILED":
                output=self.jobs.state/jid/"result"
                if not (output/"report.json").is_file(): raise ValueError("No hay informe recuperable")
                if not messagebox.askyesno("Revisión requerida","La tarea no completó todos los juegos. ¿Revisar los lotes válidos recuperados?",parent=self.root): return
            else:
                output = self.jobs.result(jid)
            if action in PORT_TASKS:
                self.show_port_result(output, action)
            elif action == "plan":
                self.load_plan(output)
            elif action in {"catalog","edit"}:
                if action=="edit":
                    current=workspace.read(self.jobs.state)
                    if current is None or current["stage"] != str(output):
                        raise ValueError("Edición histórica: no se restaura sobre el candidato activo.")
                    self.workspace=current
                    self.show_workspace(current)
                    self.load_library()
                else:
                    self.use_job_result(jid,stage=str(output))
                if action=="catalog":
                    self.extra_batches.clear(); self.batch.set("")
                self.notebook.select(self.library_tab)
            elif action == "scraper-preview":
                # Preview is a reporting copy; never replace the canonical SQLite pointer.
                self.editor_info.set("Plan editorial local: "+str(output/"editorial.sqlite3"))
                self.set_text(self.editor_log,self.jobs.log(jid))
                self.notebook.select(self.editor_tab)
            elif action=="seal":
                report=c.decode((output/"report.json").read_bytes())
                self.use_job_result(jid,ref=report["commit"],stage="")
                self.notebook.select(self.library_tab)
            elif action=="publish":
                report=c.decode((output/"report.json").read_bytes())
                if report["published"]:
                    self.use_job_result(jid,ref=report["commit"],stage="")
            elif action=="scrape-one":
                report=c.decode((output/"report.json").read_bytes())
                if (not self.library or self.library.manifest["generation"]!=report["previous_generation"]):
                    raise ValueError("El candidato ha cambiado; repite la búsqueda sobre el actual.")
                if messagebox.askyesno("Elegir ficha",f'Actual: {report["previous_title"]}\nResultado: {report["result_title"]}\n\n{report["description"][:700]}\n\n¿Incorporar esta ficha al candidato local?',parent=self.root):
                    self.use_job_result(jid,stage=str(output/"candidate"))
                    self.notebook.select(self.library_tab)
            elif action=="scrape-repair":
                report=c.decode((output/"report.json").read_bytes())
                if (not self.library or self.library.manifest["generation"]!=report["previous_generation"]):
                    raise ValueError("El candidato ha cambiado; repite la búsqueda sobre el actual.")
                self.set_text(self.editor_log,json.dumps(report,ensure_ascii=False,indent=2))
                self.editor_info.set(f'Fichas con datos nuevos: {report["changed"]}. Informe de proveedores: {output/"report.json"}')
                self.notebook.select(self.editor_tab)
                if report["candidate"] and messagebox.askyesno("Revisar reparación",
                        f'{report["changed"]} fichas con datos añadidos. No se reemplaza ningún campo. ¿Incorporar el candidato local?',parent=self.root):
                    self.use_job_result(jid,stage=str(output/"candidate"))
                    self.notebook.select(self.library_tab)
            elif action=="scrape":
                report=c.decode((output/"report.json").read_bytes())
                self.extra_batches.extend(Path(p) for p in report["batches"])
                self.use_job_result(jid,database=report["database"])
                self.editor_info.set(f"{len(self.extra_batches)} lotes pendientes. Pulsa Preparar catálogo sin firma.")
                self.notebook.select(self.editor_tab)
            else:
                self.editor_info.set("Resultado local: " + str(output))
                self.set_text(self.editor_log, self.jobs.log(jid))
                self.notebook.select(self.editor_tab)
        except (ValueError, OSError, KeyError) as exc:
            messagebox.showinfo("Resultado no disponible", str(exc), parent=self.root)

    def poll(self):
        if self.pending_load is not None and self.pending_load.done():
            future, self.pending_load = self.pending_load, None
            try:
                self.library, self.workspace = future.result()
                self.show_workspace(self.workspace)
                self.loaded()
                self.native_refresh=True
            except Exception:
                self.library = None
                self.ids = []
                self.games.delete(*self.games.get_children())
                for v in self.metric.values(): v.set("—")
                self.subtitle.set("No se pudo verificar la biblioteca")
                self.status.set("Revisa las rutas, el commit y los archivos en Configuración.")
        if self.pending_load is None:
            try:
                current=workspace.read(self.jobs.state)
                if current is not None and current != self.workspace:
                    self.workspace=current
                    self.show_workspace(current)
                    self.load_library()
            except (OSError,ValueError):
                self.status.set("Estado de biblioteca inválido · no se ha restaurado una versión anterior.")
        if self.image_future is not None and self.image_future.done():
            future, self.image_future = self.image_future, None
            try:
                token, img = future.result()
                if token == self.image_token:
                    from PIL import ImageTk
                    self.photo = ImageTk.PhotoImage(img) if img is not None else None
                    if self.photo:
                        self.picture.configure(image=self.photo, text="", height=img.height)
                    else:
                        self.picture.configure(image="", text="Imagen no disponible", height=11)
            except Exception:
                self.picture.configure(image="", text="Imagen no disponible o inválida", height=11)
        if self.jobs.tick():
            self.refresh_jobs()
            self.native_refresh=True
        if self.native_future is not None and self.native_future.done():
            future,self.native_future=self.native_future,None
            try:
                snapshot,report=future.result()
                if self.library and snapshot==self.workspace:
                    if report:
                        self.native_info.set("Firmado y verificado · candidato local "+report["commit"]+" · sin publicar")
                    elif any(row.get("format") == "native" for row in self.library.games.values()):
                        self.native_info.set("Manifiesto nativo heredado · candidato sin firmar" if self.library.stage
                                             else "Catálogo nativo autenticado · base Git")
                    else:
                        self.native_info.set("Pendiente de firma para la biblioteca activa · sin publicar")
            except Exception:
                self.native_info.set("No se pudo verificar el candidato nativo")
        if self.native_refresh and self.native_future is None and self.library is not None:
            from gaming_native_release import latest
            lib=self.library
            snapshot=dict(self.workspace)
            key=Path(snapshot["public-key"])
            rows=dict(self.jobs.rows)
            state=self.jobs.state
            self.native_refresh=False
            self.native_future=self.pool.submit(lambda: (snapshot,latest(state,lib,key.read_bytes(),rows)))
        if self.jobs.active:
            if self.last_job != self.jobs.active:
                self.activity.start(15)
            self.last_job = self.jobs.active
            self.status.set("Tarea en ejecución: " + TASKS[self.jobs.rows[self.jobs.active]["action"]])
        elif self.last_job:
            self.activity.stop()
            self.status.set("Tarea terminada · consulta su estado y resultado en Tareas")
            self.last_job = None
        if self.selected_job():
            self.show_task()
        self.root.after(350, self.poll)

    def close(self):
        if self.jobs.child is not None or any(self.jobs.rows[j]["status"] == "QUEUED" for j,_ in self.jobs.pending):
            messagebox.showinfo("Tareas activas", "Cancela o espera a que terminen las tareas antes de cerrar.", parent=self.root)
            return
        self.jobs.close()
        self.pool.shutdown(wait=False, cancel_futures=True)
        self.root.destroy()


def main():
    os.umask(0o077)
    args = options()
    if args.check:
        active=workspace.read(args.state)
        if active is not None:
            library=Library.load(active["dist"],active["ref"],active["public-key"],
                                 active["stage"] or None,active["database"] or None)
            if library.manifest["generation"]!=active["generation"]:
                raise ValueError("WORKSPACE_CHANGED")
        else:
            library = Library.load(args.dist, args.ref, args.public_key, args.stage, args.database)
        print(json.dumps({"games": len(library.games), "revision": library.manifest["revision"],
                          "states": library.counts(), "baseline_signature": "PASS", "candidate_signed": False if library.stage else None,
                          "publication": False}, indent=2))
        return
    root = tk.Tk()
    try:
        App(root, args)
    except (OSError, ValueError) as exc:
        messagebox.showerror("Gaming Manager", str(exc), parent=root)
        root.destroy()
        return
    root.mainloop()


if __name__ == "__main__":
    main()

