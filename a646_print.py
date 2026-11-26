"""A646 - impression d'etiquettes d'expedition (PDF ou image) en TSPL via Bluetooth.

Usage :
    python a646_print.py                 # ouvre un selecteur de fichier
    python a646_print.py etiquette.pdf   # ou .png / .jpg / .bmp / .gif / .tif / .webp

Dans la fenetre :
    - glisser a la souris pour dessiner la zone a imprimer (recadrage)
    - "Ratio" : Libre / 2:3 (portrait 100x150) / 3:2 (paysage, pivote automatiquement)
    - "Apercu" montre exactement ce qui sera imprime (noir et blanc, 800x1200 points)
    - "Imprimer" envoie a l'A646 en Bluetooth (RFCOMM), sans passer par Windows

Reglages valides sur l'imprimante (100x150 mm, 203 dpi) :
    GAPDETECT en debut de tache, SHIFT -24 pour le cadrage, FEED 128 pour la decoupe.
"""

import json
import os
import re
import socket
import sys
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk

from PIL import Image, ImageOps, ImageTk

try:
    import fitz  # PyMuPDF
except ImportError:  # PDF non supporte sans PyMuPDF
    fitz = None

__version__ = "0.1.0-beta"

# --- Configuration imprimante ------------------------------------------------
# L'adresse Bluetooth est demandee au premier lancement et enregistree ici :
CONFIG_PATH = Path(os.environ.get("APPDATA", str(Path.home()))) / "a646-print" / "config.json"
DEFAULT_CONFIG = {"mac": "", "channel": 1}
MAC_RE = re.compile(r"^([0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}$")
LABEL_W_MM, LABEL_H_MM, GAP_MM = 100, 150, 3
DOTS_W, DOTS_H = 800, 1200          # 203 dpi -> 8 points/mm
SHIFT = -24                         # cadrage vertical valide
TEAR_FEED = 128                     # avance jusqu'a la barre de decoupe (16 mm)
PDF_DPI = 300                       # resolution de rendu des PDF
JOB_TIMEOUT_S = 60

IMAGE_TYPES = (".png", ".jpg", ".jpeg", ".bmp", ".gif", ".tif", ".tiff", ".webp")


# --- Conversion et envoi -------------------------------------------------------
def to_label_bitmap(img: Image.Image, threshold: int, dither: bool, fill: bool) -> Image.Image:
    """Redimensionne l'image recadree vers 800x1200 et la passe en 1 bit."""
    if img.mode in ("RGBA", "LA", "P"):
        bg = Image.new("RGBA", img.size, "white")
        bg.alpha_composite(img.convert("RGBA"))
        img = bg
    gray = img.convert("L")
    if fill:
        gray = ImageOps.fit(gray, (DOTS_W, DOTS_H), Image.LANCZOS)
    else:
        gray = ImageOps.pad(gray, (DOTS_W, DOTS_H), Image.LANCZOS, color=255)
    if dither:
        return gray.convert("1")  # Floyd-Steinberg
    return gray.point(lambda v: 255 if v >= threshold else 0).convert("1")


def build_tspl_job(bw: Image.Image) -> bytes:
    """Tache TSPL complete avec les reglages valides. Bit 1 = blanc, 0 = noir."""
    assert bw.size == (DOTS_W, DOTS_H) and bw.mode == "1"
    raw = bw.tobytes()  # mode "1" : 1 = blanc, MSB en premier -> convention TSPL
    width_bytes = DOTS_W // 8
    head = "\r\n".join([
        f"SIZE {LABEL_W_MM} mm,{LABEL_H_MM} mm",
        f"GAP {GAP_MM} mm,0 mm",
        "GAPDETECT",
        "DIRECTION 1",
        "REFERENCE 0,0",
        f"SHIFT {SHIFT}",
        "OFFSET 0 mm",
        "CLS",
        f"BITMAP 0,0,{width_bytes},{DOTS_H},0,",
    ]).encode("ascii")
    tail = f"\r\nPRINT 1,1\r\nFEED {TEAR_FEED}\r\n".encode("ascii")
    return head + raw + tail


def load_config() -> dict:
    try:
        return {**DEFAULT_CONFIG, **json.loads(CONFIG_PATH.read_text(encoding="utf-8"))}
    except (OSError, ValueError):
        return dict(DEFAULT_CONFIG)


def save_config(cfg: dict) -> None:
    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    CONFIG_PATH.write_text(json.dumps(cfg, indent=2), encoding="utf-8")


def send_job(payload: bytes, mac: str, channel: int = 1, log=print) -> None:
    """Envoie une tache et attend les 2 'DONE' (GAPDETECT + impression)."""
    s = socket.socket(socket.AF_BLUETOOTH, socket.SOCK_STREAM, socket.BTPROTO_RFCOMM)
    s.settimeout(15)
    try:
        log("Connexion Bluetooth...")
        s.connect((mac, channel))
        log(f"Envoi de {len(payload)} octets...")
        for i in range(0, len(payload), 1024):
            s.sendall(payload[i:i + 1024])
        s.settimeout(1)
        buf, deadline = b"", time.time() + JOB_TIMEOUT_S
        while time.time() < deadline:
            try:
                chunk = s.recv(1024)
            except socket.timeout:
                continue
            if not chunk:
                break
            buf += chunk
            if b"Cmd error" in buf:
                raise RuntimeError("Commande refusee : " + buf.decode("ascii", "replace").strip())
            if buf.count(b"DONE") >= 2:
                return
        raise RuntimeError("Pas de confirmation de l'imprimante (reponse : %r)" % buf[-200:])
    finally:
        s.close()


# --- Chargement des fichiers -------------------------------------------------------
class Document:
    def __init__(self, path: Path):
        self.path = path
        self.is_pdf = path.suffix.lower() == ".pdf"
        if self.is_pdf:
            if fitz is None:
                raise RuntimeError("PyMuPDF manquant : python -m pip install pymupdf")
            self.pdf = fitz.open(path)
            self.page_count = self.pdf.page_count
        else:
            self.image = Image.open(path)
            self.image.load()
            self.page_count = 1

    def render(self, page: int) -> Image.Image:
        if not self.is_pdf:
            return ImageOps.exif_transpose(self.image).convert("RGB")
        pix = self.pdf[page].get_pixmap(dpi=PDF_DPI, alpha=False)
        return Image.frombytes("RGB", (pix.width, pix.height), pix.samples)


# --- Interface ----------------------------------------------------------------------
class App(tk.Tk):
    VIEW_MAX = (760, 860)

    def __init__(self, path: Path | None):
        super().__init__()
        self.title(f"A646 - impression d'etiquette (v{__version__})")
        self.cfg = load_config()
        self.doc: Document | None = None
        self.page = 0
        self.src: Image.Image | None = None   # page/image courante (apres rotation)
        self.scale = 1.0
        self.crop = None                       # (x0, y0, x1, y1) en pixels source
        self.drag_start = None
        self.preview_mode = False
        self._tk_img = None

        bar = ttk.Frame(self, padding=4)
        bar.pack(fill="x")
        ttk.Button(bar, text="Ouvrir...", command=self.open_dialog).pack(side="left")
        ttk.Button(bar, text="< Page", command=lambda: self.goto(self.page - 1)).pack(side="left", padx=(8, 0))
        self.page_lbl = ttk.Label(bar, text="-", width=8, anchor="center")
        self.page_lbl.pack(side="left")
        ttk.Button(bar, text="Page >", command=lambda: self.goto(self.page + 1)).pack(side="left")
        ttk.Button(bar, text="Pivoter 90", command=self.rotate).pack(side="left", padx=(8, 0))
        ttk.Button(bar, text="Tout", command=self.reset_crop).pack(side="left")

        ttk.Label(bar, text="  Ratio").pack(side="left")
        self.ratio = tk.StringVar(value="2:3")
        ttk.Combobox(bar, textvariable=self.ratio, values=["Libre", "2:3", "3:2"], width=6,
                     state="readonly").pack(side="left")

        opts = ttk.Frame(self, padding=(4, 0))
        opts.pack(fill="x")
        self.fill = tk.BooleanVar(value=False)
        ttk.Checkbutton(opts, text="Remplir (rogner) au lieu d'ajuster", variable=self.fill).pack(side="left")
        self.dither = tk.BooleanVar(value=False)
        ttk.Checkbutton(opts, text="Tramage (photos)", variable=self.dither).pack(side="left", padx=8)
        ttk.Label(opts, text="Seuil").pack(side="left")
        self.threshold = tk.IntVar(value=160)
        ttk.Scale(opts, from_=60, to=230, variable=self.threshold, length=120).pack(side="left")
        ttk.Label(opts, text="  Copies").pack(side="left")
        self.copies = tk.IntVar(value=1)
        ttk.Spinbox(opts, from_=1, to=50, textvariable=self.copies, width=4).pack(side="left")

        self.canvas = tk.Canvas(self, width=self.VIEW_MAX[0], height=self.VIEW_MAX[1], bg="#777",
                                highlightthickness=0, cursor="crosshair")
        self.canvas.pack(padx=4, pady=4)
        self.canvas.bind("<ButtonPress-1>", self.on_press)
        self.canvas.bind("<B1-Motion>", self.on_drag)
        self.canvas.bind("<ButtonRelease-1>", self.on_release)

        bottom = ttk.Frame(self, padding=4)
        bottom.pack(fill="x")
        self.preview_btn = ttk.Button(bottom, text="Apercu", command=self.toggle_preview)
        self.preview_btn.pack(side="left")
        self.print_btn = ttk.Button(bottom, text="Imprimer", command=self.print_label)
        self.print_btn.pack(side="left", padx=8)
        ttk.Button(bottom, text="Imprimante...", command=self.ask_printer).pack(side="left")
        self.status = ttk.Label(bottom, text="Ouvrez un PDF ou une image.")
        self.status.pack(side="left", padx=8)

        if path:
            self.after(50, lambda: self.load(path))
        else:
            self.after(50, self.open_dialog)

    # --- fichiers / pages
    def open_dialog(self):
        p = filedialog.askopenfilename(
            title="Etiquette a imprimer",
            filetypes=[("PDF ou image", "*.pdf " + " ".join("*" + e for e in IMAGE_TYPES)),
                       ("Tous les fichiers", "*.*")])
        if p:
            self.load(Path(p))

    def load(self, path: Path):
        try:
            self.doc = Document(path)
        except Exception as e:
            messagebox.showerror("Ouverture impossible", str(e))
            return
        self.title(f"A646 - {path.name}")
        self.goto(0)

    def goto(self, page: int):
        if not self.doc or not (0 <= page < self.doc.page_count):
            return
        self.page = page
        self.src = self.doc.render(page)
        self.page_lbl.config(text=f"{page + 1}/{self.doc.page_count}")
        self.reset_crop()

    def rotate(self):
        if self.src:
            self.src = self.src.rotate(-90, expand=True)
            self.reset_crop()

    def reset_crop(self):
        self.crop = None
        self.preview_mode = False
        self.preview_btn.config(text="Apercu")
        self.redraw()
        self.set_status("Glissez pour choisir la zone a imprimer.")

    # --- dessin
    def redraw(self):
        self.canvas.delete("all")
        if self.preview_mode:
            bw = self.render_label().convert("L")
            s = min(self.VIEW_MAX[0] / DOTS_W, self.VIEW_MAX[1] / DOTS_H)
            img = bw.resize((int(DOTS_W * s), int(DOTS_H * s)), Image.LANCZOS)
        elif self.src:
            w, h = self.src.size
            self.scale = min(self.VIEW_MAX[0] / w, self.VIEW_MAX[1] / h)
            img = self.src.resize((max(1, int(w * self.scale)), max(1, int(h * self.scale))), Image.LANCZOS)
        else:
            return
        self._tk_img = ImageTk.PhotoImage(img)
        self.canvas.config(width=img.width, height=img.height)
        self.canvas.create_image(0, 0, anchor="nw", image=self._tk_img)
        if not self.preview_mode and self.crop:
            x0, y0, x1, y1 = (v * self.scale for v in self.crop)
            self.canvas.create_rectangle(x0, y0, x1, y1, outline="red", width=2, dash=(6, 3))

    # --- souris (recadrage)
    def on_press(self, e):
        if self.src and not self.preview_mode:
            self.drag_start = (e.x / self.scale, e.y / self.scale)

    def on_drag(self, e):
        if not self.drag_start:
            return
        x0, y0 = self.drag_start
        x1, y1 = e.x / self.scale, e.y / self.scale
        ratio = {"2:3": 1.5, "3:2": 2 / 3}.get(self.ratio.get())
        if ratio:
            dx, dy = x1 - x0, y1 - y0
            h = abs(dx) * ratio
            if h > abs(dy):
                dy = h if dy >= 0 else -h
            else:
                dx = (abs(dy) / ratio) * (1 if dx >= 0 else -1)
            x1, y1 = x0 + dx, y0 + dy
        w, h = self.src.size
        x0, x1 = sorted((max(0, min(w, x0)), max(0, min(w, x1))))
        y0, y1 = sorted((max(0, min(h, y0)), max(0, min(h, y1))))
        self.crop = (x0, y0, x1, y1)
        self.redraw()

    def on_release(self, _e):
        self.drag_start = None
        if self.crop and (self.crop[2] - self.crop[0] < 10 or self.crop[3] - self.crop[1] < 10):
            self.crop = None
            self.redraw()
        if self.crop:
            self.set_status("Zone choisie. 'Apercu' pour verifier, puis 'Imprimer'.")

    # --- rendu / impression
    def render_label(self) -> Image.Image:
        img = self.src.crop(tuple(int(v) for v in self.crop)) if self.crop else self.src
        if img.width > img.height:  # contenu paysage -> pivote pour l'etiquette portrait
            img = img.rotate(90, expand=True)
        return to_label_bitmap(img, int(self.threshold.get()), self.dither.get(), self.fill.get())

    def toggle_preview(self):
        if not self.src:
            return
        self.preview_mode = not self.preview_mode
        self.preview_btn.config(text="Retour recadrage" if self.preview_mode else "Apercu")
        self.redraw()

    def set_status(self, text):
        self.status.config(text=text)

    def ask_printer(self) -> bool:
        mac = simpledialog.askstring(
            "Imprimante",
            "Adresse Bluetooth de l'imprimante (ex. AA:BB:CC:DD:EE:FF)\n"
            "Windows : Gestionnaire de peripheriques > Bluetooth > imprimante >\n"
            "Proprietes > Details > 'Adresse du peripherique Bluetooth'.",
            initialvalue=self.cfg.get("mac", ""), parent=self)
        if mac is None:
            return False
        mac = mac.strip().upper().replace("-", ":")
        if len(mac) == 12 and ":" not in mac:
            mac = ":".join(mac[i:i + 2] for i in range(0, 12, 2))
        if not MAC_RE.match(mac):
            messagebox.showerror("Adresse invalide", f"'{mac}' n'est pas une adresse Bluetooth valide.")
            return False
        self.cfg["mac"] = mac
        save_config(self.cfg)
        self.set_status(f"Imprimante : {mac}")
        return True

    def print_label(self):
        if not self.src:
            return
        if not MAC_RE.match(self.cfg.get("mac", "")) and not self.ask_printer():
            return
        mac, channel = self.cfg["mac"], int(self.cfg.get("channel", 1))
        payload = build_tspl_job(self.render_label())
        copies = max(1, int(self.copies.get()))
        self.print_btn.config(state="disabled")

        def worker():
            try:
                for i in range(copies):
                    self.after(0, self.set_status, f"Impression {i + 1}/{copies}...")
                    send_job(payload, mac, channel, log=lambda m: self.after(0, self.set_status, m))
                self.after(0, self.set_status, f"Termine : {copies} etiquette(s) imprimee(s).")
            except Exception as e:
                self.after(0, messagebox.showerror, "Erreur d'impression", str(e))
                self.after(0, self.set_status, "Erreur d'impression.")
            finally:
                self.after(0, lambda: self.print_btn.config(state="normal"))

        threading.Thread(target=worker, daemon=True).start()


if __name__ == "__main__":
    App(Path(sys.argv[1]) if len(sys.argv) > 1 else None).mainloop()
