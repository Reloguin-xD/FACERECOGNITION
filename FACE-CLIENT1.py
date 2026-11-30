# ============================================================
# FACE-CLIENT.py - Cliente de RECONHECIMENTO FACIAL v2.3
# ============================================================
import os
import sys
import json
import base64
import gc
import platform
import re
import secrets
import subprocess
import threading
import tkinter as tk
from io import BytesIO
from datetime import datetime
from tkinter import filedialog, messagebox
import numpy as np

try:
    import customtkinter as ctk
    from PIL import Image, ImageOps
except ImportError:
    print("Instale: pip install customtkinter pillow numpy")
    sys.exit(1)

try:
    import requests
    HAS_REQUESTS = True
except ImportError:
    HAS_REQUESTS = False
    print("[AVISO] requests nao instalado. pip install requests")

try:
    import face_recognition
    HAS_FR = True
except ImportError:
    HAS_FR = False
    print("[AVISO] face_recognition nao instalado. pip install face-recognition")

DND_AVAILABLE = False
DND_FILES = None
try:
    from tkinterdnd2 import TkinterDnD, DND_FILES
    DND_AVAILABLE = True
except ImportError:
    print("[AVISO] tkinterdnd2 nao instalado. pip install tkinterdnd2")

# ------------------------------------------------------------
# Paths e constantes
# ------------------------------------------------------------
HOME = os.path.expanduser("~")
CFG_DIR = os.path.join(HOME, ".contador_gerenciador")
os.makedirs(CFG_DIR, exist_ok=True)
CONN_FILE = os.path.join(CFG_DIR, "conexao.json")

DB_PATH_DEFAULT = os.path.join(CFG_DIR, "banco_facial.db")

APP_NAME = "Reconhecimento Facial"
APP_VERSION = "2.3"
MODELOS = ("AP", "FNR")
THUMB_SIZE = 240
MAX_DIM = 1600

FONT_SIZE = 20
FONT_NORMAL = ("Segoe UI", FONT_SIZE)
FONT_BOLD = ("Segoe UI", FONT_SIZE, "bold")

BTN_HEIGHT = 40
ENTRY_HEIGHT = 38
SEG_HEIGHT = 38

AGE_BASE_URL = "https://age.toolpie.com/"
AGE_HEADERS = {
    "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                   "AppleWebKit/537.36 (KHTML, like Gecko) "
                   "Chrome/120.0 Safari/537.36"),
    "Referer": AGE_BASE_URL,
    "Accept-Language": "en-US,en;q=0.9",
}
AGE_DEBUG_DIR = os.path.join(CFG_DIR, "_debug_age")


# ------------------------------------------------------------
# Conexao
# ------------------------------------------------------------
def _novo_machine_id():
    return secrets.token_hex(16)


def load_conexao():
    try:
        with open(CONN_FILE, "r", encoding="utf-8") as f:
            d = json.load(f)
    except Exception:
        d = {}

    modo = d.get("modo", "local")
    if modo not in ("local", "ngrok", "vps"):
        modo = "local"

    mid = d.get("machine_id", "") or _novo_machine_id()

    conn = {
        "modo": modo,
        "url": d.get("url", "http://127.0.0.1:8000"),
        "db_path": d.get("db_path", DB_PATH_DEFAULT),
        "machine_id": mid,
        "machine_token": d.get("machine_token", ""),
    }
    save_conexao(conn)
    return conn


def save_conexao(conn):
    try:
        with open(CONN_FILE, "w", encoding="utf-8") as f:
            json.dump(conn, f, indent=2, ensure_ascii=False)
    except Exception as e:
        print(f"[CFG] save: {e}")


class RemoteClient:
    def __init__(self, url, machine_id="", machine_token=""):
        self.url = (url or "").rstrip("/")
        self.machine_id = machine_id or ""
        self.machine_token = machine_token or ""

    def _headers(self):
        h = {"Content-Type": "application/json"}
        if self.machine_id:
            h["x-machine-id"] = self.machine_id
        if self.machine_token:
            h["x-machine-token"] = self.machine_token
        return h

    @staticmethod
    def _tratar_403(r):
        try:
            d = r.json()
        except Exception:
            d = {}
        erro = d.get("erro", "")
        msg = d.get("msg", "")
        if erro == "maquina_nao_identificada":
            return "Máquina não identificada. Abra 'Solicitar vínculo'."
        if erro == "maquina_nao_vinculada":
            return ("Máquina não vinculada.\n"
                    "Peça ao admin para autorizar em 'Máquinas > Pendentes'.")
        if erro == "token_invalido":
            return ("Token inválido/expirado.\n"
                    "Peça ao admin para 'Reautorizar' e cole o token novo.")
        return msg or "HTTP 403 (acesso negado)"

    def health(self, timeout=6):
        if not HAS_REQUESTS:
            return {"ok": False, "erro": "requests nao instalado"}
        if not self.url:
            return {"ok": False, "erro": "URL vazia"}
        try:
            r = requests.get(f"{self.url}/health",
                             headers=self._headers(), timeout=timeout)
            if r.status_code == 403:
                return {"ok": False, "erro": self._tratar_403(r), "status": 403}
            if r.status_code != 200:
                return {"ok": False, "erro": f"HTTP {r.status_code}"}
            return {"ok": True, "data": r.json()}
        except Exception as e:
            return {"ok": False, "erro": str(e)}

    def check(self, encoding, modelo, threshold=0.8, timeout=30):
        if not HAS_REQUESTS:
            return {"ok": False, "erro": "requests nao instalado"}
        if not self.url:
            return {"ok": False, "erro": "URL vazia"}
        enc_b64 = base64.b64encode(encoding.tobytes()).decode()
        try:
            r = requests.post(
                f"{self.url}/check",
                headers=self._headers(),
                json={"encoding_b64": enc_b64,
                      "modelo": modelo,
                      "threshold": threshold},
                timeout=timeout)
            if r.status_code == 403:
                return {"ok": False, "erro": self._tratar_403(r), "status": 403}
            if r.status_code != 200:
                return {"ok": False,
                        "erro": f"HTTP {r.status_code}: {r.text[:200]}"}
            return {"ok": True, "data": r.json()}
        except Exception as e:
            return {"ok": False, "erro": str(e)}

    def vincular_url(self):
        return f"{self.url}/vincular" if self.url else ""


# ------------------------------------------------------------
# Helpers de imagem
# ------------------------------------------------------------
def parse_drop_data(data):
    if not data:
        return []
    data = str(data).strip()
    files = []
    i = 0
    while i < len(data):
        if data[i] == '{':
            j = data.find('}', i)
            if j == -1:
                break
            files.append(data[i + 1:j])
            i = j + 1
        elif data[i] == ' ':
            i += 1
        else:
            j = i
            while j < len(data) and data[j] != ' ':
                j += 1
            files.append(data[i:j])
            i = j
    return [f for f in files if f]


def _first_image(paths):
    exts = ('.jpg', '.jpeg', '.png', '.bmp', '.gif', '.webp')
    for p in paths:
        if os.path.isfile(p) and p.lower().endswith(exts):
            return p
    return None


def _pil_to_rgb(im):
    try:
        im = ImageOps.exif_transpose(im)
    except Exception:
        pass
    if im.mode in ("RGBA", "LA", "P"):
        if im.mode == "P":
            im = im.convert("RGBA")
        if im.mode in ("RGBA", "LA"):
            a = im.split()[3] if im.mode == "RGBA" else im.split()[1]
            bg = Image.new("RGB", im.size, (255, 255, 255))
            bg.paste(im, mask=a)
            return bg
    return im.convert("RGB") if im.mode != "RGB" else im


def load_image_array(path, max_dim=MAX_DIM):
    try:
        with Image.open(path) as im:
            im.load()
            im = _pil_to_rgb(im)
            w, h = im.size
            if max(w, h) > max_dim:
                s = max_dim / float(max(w, h))
                im = im.resize((int(w * s), int(h * s)), Image.LANCZOS)
            return np.ascontiguousarray(np.array(im, dtype=np.uint8))
    except Exception as e:
        print(f"[IMG] {path}: {e}")
        return None


def encode_face(path):
    if not HAS_FR:
        return None
    arr = load_image_array(path)
    if arr is None:
        return None
    try:
        encs = face_recognition.face_encodings(arr)
        return encs[0] if encs else None
    except Exception as e:
        print(f"[ENC] {path}: {e}")
        return None


def make_thumb(path, size=(THUMB_SIZE, THUMB_SIZE)):
    try:
        with Image.open(path) as im:
            im.load()
            im = _pil_to_rgb(im)
            im.thumbnail(size, Image.LANCZOS)
            canvas = Image.new("RGB", size, (26, 26, 46))
            canvas.paste(im, ((size[0] - im.width) // 2,
                              (size[1] - im.height) // 2))
            return canvas
    except Exception:
        return None


def make_ctk_thumb(path, size=(THUMB_SIZE, THUMB_SIZE)):
    im = make_thumb(path, size)
    if im is None:
        return None
    return ctk.CTkImage(light_image=im, dark_image=im, size=size)


def open_in_system(path):
    try:
        if platform.system() == "Windows":
            os.startfile(path)
        elif platform.system() == "Darwin":
            subprocess.Popen(["open", path])
        else:
            subprocess.Popen(["xdg-open", path])
    except Exception as e:
        print(f"Erro ao abrir: {e}")


def open_folder(path):
    if not path or not os.path.isdir(path):
        return False
    try:
        if platform.system() == "Windows":
            os.startfile(path)
        elif platform.system() == "Darwin":
            subprocess.Popen(["open", path])
        else:
            subprocess.Popen(["xdg-open", path])
        return True
    except Exception as e:
        print(f"Erro ao abrir pasta: {e}")
        return False


# ------------------------------------------------------------
# DB local
# ------------------------------------------------------------
def db_load_encodings(db_path, modelo):
    import sqlite3
    if not os.path.isfile(db_path):
        return []
    try:
        conn = sqlite3.connect(db_path)
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT image_path, folder, encoding FROM facial_cache "
            "WHERE modelo = ? AND encoding IS NOT NULL",
            (modelo,)).fetchall()
        conn.close()
    except Exception as e:
        print(f"[DB] {e}")
        return []
    out = []
    for r in rows:
        try:
            enc = np.frombuffer(r["encoding"], dtype=np.float64)
            out.append({"path": r["image_path"],
                        "folder": r["folder"],
                        "encoding": enc})
        except Exception:
            continue
    return out


def db_count(db_path):
    import sqlite3
    if not os.path.isfile(db_path):
        return {"AP": 0, "FNR": 0}
    try:
        conn = sqlite3.connect(db_path)
        out = {}
        for m in MODELOS:
            out[m] = conn.execute(
                "SELECT COUNT(*) FROM facial_cache WHERE modelo = ?",
                (m,)).fetchone()[0]
        conn.close()
        return out
    except Exception:
        return {"AP": 0, "FNR": 0}


# ------------------------------------------------------------
# Deteccao de idade
# ------------------------------------------------------------
def _age_obter_token(sess):
    r = sess.get(AGE_BASE_URL, headers=AGE_HEADERS, timeout=30)
    r.raise_for_status()
    m = re.search(r'name="_token"\s+value="([^"]+)"', r.text)
    return m.group(1) if m else ""


def age_detectar_online(caminho_img, debug_dir=AGE_DEBUG_DIR):
    try:
        sess = requests.Session()
        token = _age_obter_token(sess)
        with open(caminho_img, "rb") as f:
            files = {"picture": (os.path.basename(caminho_img),
                                 f, "image/jpeg")}
            data = {"_token": token} if token else {}
            r = sess.post(AGE_BASE_URL, headers=AGE_HEADERS, files=files,
                          data=data, timeout=60, allow_redirects=True)
        if debug_dir:
            try:
                os.makedirs(debug_dir, exist_ok=True)
                nome = re.sub(r"[^\w\-.]", "_",
                              os.path.basename(caminho_img))
                with open(os.path.join(debug_dir, f"{nome}.result.html"),
                          "w", encoding="utf-8") as f:
                    f.write(r.text)
            except Exception:
                pass
        padroes = [
            r"Age\s+detect\s+result:\s*<span[^>]*>\s*(\d{1,3})\s*</span>",
            r"Age\s+detect\s+result[^\d]{0,30}(\d{1,3})",
            r"text-warning[^>]*>\s*(\d{1,3})\s*<",
        ]
        for p in padroes:
            m = re.search(p, r.text, re.IGNORECASE | re.DOTALL)
            if m:
                v = int(m.group(1))
                if 1 <= v <= 120:
                    return v
        return None
    except Exception as e:
        print(f"[AGE] {caminho_img}: {e}")
        return None


def age_calcular_ano_nascimento(idade):
    return datetime.now().year - idade


# ============================================================
# POPUP imagem
# ============================================================
class ImagePopup(ctk.CTkToplevel):
    def __init__(self, parent, image_path, title="Imagem"):
        super().__init__(parent)
        self.title(title)
        self.geometry("820x860")
        self.image_path = image_path

        info = ctk.CTkFrame(self, fg_color="#1e293b", corner_radius=10)
        info.pack(fill="x", padx=10, pady=5)
        ctk.CTkLabel(info, text=os.path.basename(image_path),
                     font=FONT_BOLD,
                     wraplength=760).pack(pady=5, padx=5)
        ctk.CTkLabel(info, text=os.path.dirname(image_path),
                     font=FONT_NORMAL, text_color="#94a3b8",
                     wraplength=760).pack(pady=2, padx=5)

        try:
            with Image.open(image_path) as im:
                im.load()
                im = _pil_to_rgb(im)
                im.thumbnail((760, 640), Image.LANCZOS)
            self.photo = ctk.CTkImage(light_image=im, dark_image=im,
                                       size=(im.width, im.height))
            lbl = ctk.CTkLabel(self, image=self.photo, text="")
            lbl.pack(pady=10)
            lbl._image = self.photo
        except Exception as e:
            ctk.CTkLabel(self, text=f"Erro:\n{e}",
                         text_color="#ef4444", font=FONT_NORMAL
                         ).pack(pady=20)

        bf = ctk.CTkFrame(self, fg_color="transparent")
        bf.pack(pady=10)
        ctk.CTkButton(bf, text="Abrir imagem",
                      command=lambda: open_in_system(image_path),
                      fg_color="#e11d48", height=BTN_HEIGHT,
                      font=FONT_NORMAL).pack(side="left", padx=5)
        ctk.CTkButton(bf, text="Abrir pasta",
                      command=lambda: open_folder(os.path.dirname(image_path)),
                      fg_color="#8b5cf6", height=BTN_HEIGHT,
                      font=FONT_NORMAL).pack(side="left", padx=5)
        ctk.CTkButton(bf, text="Fechar", command=self.destroy,
                      fg_color="#ef4444", height=BTN_HEIGHT,
                      font=FONT_NORMAL).pack(side="left", padx=5)


# ============================================================
# CARD de resultado
# ============================================================
class ResultCard(ctk.CTkFrame):
    def __init__(self, parent, result, base_url=""):
        self._path2 = result.get("path2", "")
        self._pasta2 = result.get("pasta2", "")
        self._preview_url = result.get("preview_url", "")
        self._base_url = base_url
        
        sim = float(result.get("similaridade", 0))
        border = ("#10b981" if sim >= 80 else
                  "#f59e0b" if sim >= 60 else "#ef4444")

        super().__init__(parent, fg_color="#1e293b",
                         corner_radius=10, border_width=2,
                         border_color=border)
        self._thumb_refs = []

        left = ctk.CTkFrame(self, fg_color="transparent")
        left.pack(side="left", padx=10, pady=10)
        
        self.lbl_thumb = ctk.CTkLabel(
            left, text="Carregando...", 
            width=THUMB_SIZE, height=THUMB_SIZE,
            fg_color="#0f172a", font=FONT_NORMAL, text_color="#94a3b8",
            cursor="hand2")
        self.lbl_thumb.pack()

        if self._preview_url and self._base_url:
            full_url = self._base_url.rstrip("/") + self._preview_url
            threading.Thread(target=self._load_remote_thumb, args=(full_url,), daemon=True).start()
        else:
            self._load_local_thumb()

        mid = ctk.CTkFrame(self, fg_color="transparent")
        mid.pack(side="left", expand=True, fill="both", padx=10, pady=10)

        ctk.CTkLabel(mid, text=f"{sim:.2f}%",
                     font=FONT_BOLD,
                     text_color=border).pack(pady=4)
        ctk.CTkLabel(mid, text=f"Modelo: {result.get('modelo', 'AP')}",
                     font=FONT_BOLD,
                     text_color="#e11d48").pack()
        ctk.CTkLabel(mid, text=f"Fonte: {result.get('fonte', '-')}",
                     font=FONT_NORMAL,
                     text_color="#94a3b8").pack()

        bf = ctk.CTkFrame(mid, fg_color="transparent")
        bf.pack(pady=8)
        ctk.CTkButton(bf, text="Abrir imagem",
                      command=self._abrir_imagem,
                      fg_color="#8b5cf6",
                      width=170, height=BTN_HEIGHT,
                      font=FONT_NORMAL
                      ).pack(side="left", padx=4)
        ctk.CTkButton(bf, text="Abrir pasta",
                      command=self._abrir_pasta,
                      fg_color="#3b82f6",
                      width=170, height=BTN_HEIGHT,
                      font=FONT_NORMAL
                      ).pack(side="left", padx=4)

        pasta_nome = os.path.basename(self._pasta2) if self._pasta2 else "-"
        ctk.CTkLabel(mid, text=f"Pasta: {pasta_nome}",
                     font=FONT_NORMAL, text_color="#94a3b8",
                     wraplength=520).pack()

    def _load_local_thumb(self):
        t1 = make_ctk_thumb(self._path2, (THUMB_SIZE, THUMB_SIZE))
        if t1:
            self.lbl_thumb.configure(image=t1, text="")
            self.lbl_thumb._image = t1
            self.lbl_thumb.bind("<Button-1>", lambda e: self._popup_local(self._path2))
            self._thumb_refs.append(t1)
            ctk.CTkLabel(self.lbl_thumb.master, text=os.path.basename(self._path2)[:30],
                         font=FONT_NORMAL, text_color="#94a3b8",
                         wraplength=THUMB_SIZE).pack(pady=(4, 0))
        else:
            self.lbl_thumb.configure(text="[sem preview]")

    def _load_remote_thumb(self, url):
        try:
            r = requests.get(url, timeout=10)
            if r.status_code == 200:
                with Image.open(BytesIO(r.content)) as im:
                    im.load()
                    im = _pil_to_rgb(im)
                    im.thumbnail((THUMB_SIZE, THUMB_SIZE), Image.LANCZOS)
                    canvas = Image.new("RGB", (THUMB_SIZE, THUMB_SIZE), (26, 26, 46))
                    canvas.paste(im, ((THUMB_SIZE - im.width) // 2, (THUMB_SIZE - im.height) // 2))
                    ph = ctk.CTkImage(light_image=canvas, dark_image=canvas, size=(THUMB_SIZE, THUMB_SIZE))
                    
                    def _update():
                        self.lbl_thumb.configure(image=ph, text="")
                        self.lbl_thumb._image = ph
                        self.lbl_thumb.bind("<Button-1>", lambda e: self._popup_remote(url))
                        ctk.CTkLabel(self.lbl_thumb.master, text=os.path.basename(self._path2)[:30],
                                     font=FONT_NORMAL, text_color="#94a3b8",
                                     wraplength=THUMB_SIZE).pack(pady=(4, 0))
                    self.after(0, _update)
        except Exception:
            self.after(0, lambda: self.lbl_thumb.configure(text="[sem preview]"))

    def _popup_local(self, path):
        if path and os.path.exists(path):
            ImagePopup(self.winfo_toplevel(), path, "Imagem")

    def _popup_remote(self, url):
        try:
            r = requests.get(url, timeout=10)
            if r.status_code == 200:
                import tempfile
                fd, temp_path = tempfile.mkstemp(suffix=".jpg")
                with os.fdopen(fd, 'wb') as f:
                    f.write(r.content)
                ImagePopup(self.winfo_toplevel(), temp_path, "Imagem Remota")
        except Exception as e:
            messagebox.showerror("Erro", f"Não foi possível baixar a imagem: {e}")

    def _abrir_imagem(self):
        if self._preview_url and self._base_url:
            self._popup_remote(self._base_url.rstrip("/") + self._preview_url)
        else:
            open_in_system(self._path2)

    def _abrir_pasta(self):
        if self._pasta2 and os.path.isdir(self._pasta2):
            open_folder(self._pasta2)
        else:
            if self._path2 and os.path.exists(self._path2):
                open_folder(os.path.dirname(self._path2))
            else:
                messagebox.showwarning(
                    "Pasta indisponivel",
                    "A pasta original nao existe nesta maquina.")


# ============================================================
# Janela de conexao
# ============================================================
class ConnectionWindow(ctk.CTkToplevel):
    def __init__(self, parent, on_change):
        super().__init__(parent)
        self.title("Conexao com o servidor")
        self.geometry("900x900")
        self.resizable(False, False)
        self.on_change = on_change
        self.conn = load_conexao()

        ctk.CTkLabel(self, text="CONEXAO",
                     font=FONT_BOLD).pack(pady=(16, 4))
        ctk.CTkLabel(self,
                     text="Local: le o .db direto (sem vinculo).\n"
                          "ngrok/vps: consulta o servidor "
                          "(exige machine_id + token).",
                     font=FONT_NORMAL, text_color="#94a3b8",
                     justify="center").pack(pady=(0, 8))

        row_modo = ctk.CTkFrame(self, fg_color="transparent")
        row_modo.pack(fill="x", padx=20, pady=6)
        ctk.CTkLabel(row_modo, text="Modo:",
                     font=FONT_NORMAL).pack(side="left")
        self.modo_var = tk.StringVar(value=self.conn["modo"])
        ctk.CTkSegmentedButton(
            row_modo, values=["local", "ngrok", "vps"],
            variable=self.modo_var, width=360, height=SEG_HEIGHT,
            font=FONT_NORMAL,
            command=self._on_modo
        ).pack(side="left", padx=8)

        row_url = ctk.CTkFrame(self, fg_color="transparent")
        row_url.pack(fill="x", padx=20, pady=4)
        ctk.CTkLabel(row_url, text="URL do servidor (ngrok/vps):",
                     font=FONT_NORMAL).pack(anchor="w")
        row_url2 = ctk.CTkFrame(row_url, fg_color="transparent")
        row_url2.pack(fill="x", pady=2)
        self.url_var = tk.StringVar(value=self.conn["url"])
        self.ent_url = ctk.CTkEntry(row_url2, textvariable=self.url_var,
                                     width=620, height=ENTRY_HEIGHT,
                                     font=FONT_NORMAL,
                                     placeholder_text="https://xxxx.ngrok-free.app  ou  http://IP:8000")
        self.ent_url.pack(side="left", padx=(0, 6))
        self.btn_colar_url = ctk.CTkButton(row_url2, text="Colar",
                                            width=110, height=BTN_HEIGHT,
                                            font=FONT_NORMAL,
                                            command=self._colar)
        self.btn_colar_url.pack(side="left")

        row_db = ctk.CTkFrame(self, fg_color="transparent")
        row_db.pack(fill="x", padx=20, pady=4)
        ctk.CTkLabel(row_db, text="Banco local (.db) [modo local]:",
                     font=FONT_NORMAL).pack(anchor="w")
        row_db2 = ctk.CTkFrame(row_db, fg_color="transparent")
        row_db2.pack(fill="x", pady=2)
        self.db_var = tk.StringVar(value=self.conn["db_path"])
        self.ent_db = ctk.CTkEntry(row_db2, textvariable=self.db_var,
                                    width=620, height=ENTRY_HEIGHT,
                                    font=FONT_NORMAL)
        self.ent_db.pack(side="left", padx=(0, 6))
        self.btn_db = ctk.CTkButton(row_db2, text="Escolher",
                                     width=110, height=BTN_HEIGHT,
                                     font=FONT_NORMAL,
                                     command=self._escolher_db)
        self.btn_db.pack(side="left")

        row_mid = ctk.CTkFrame(self, fg_color="transparent")
        row_mid.pack(fill="x", padx=20, pady=4)
        ctk.CTkLabel(row_mid, text="Machine ID (para vinculo remoto):",
                     font=FONT_NORMAL).pack(anchor="w")
        row_mid2 = ctk.CTkFrame(row_mid, fg_color="transparent")
        row_mid2.pack(fill="x", pady=2)
        self.mid_var = tk.StringVar(value=self.conn["machine_id"])
        self.ent_mid = ctk.CTkEntry(row_mid2, textvariable=self.mid_var,
                                     width=620, height=ENTRY_HEIGHT,
                                     font=FONT_NORMAL, state="readonly")
        self.ent_mid.pack(side="left", padx=(0, 6))
        self.btn_copiar_mid = ctk.CTkButton(row_mid2, text="Copiar",
                                             width=110, height=BTN_HEIGHT,
                                             font=FONT_NORMAL,
                                             command=self._copiar_mid)
        self.btn_copiar_mid.pack(side="left")

        row_tok = ctk.CTkFrame(self, fg_color="transparent")
        row_tok.pack(fill="x", padx=20, pady=4)
        ctk.CTkLabel(row_tok, text="Token (recebido do admin):",
                     font=FONT_NORMAL).pack(anchor="w")
        row_tok2 = ctk.CTkFrame(row_tok, fg_color="transparent")
        row_tok2.pack(fill="x", pady=2)
        self.tok_var = tk.StringVar(value=self.conn["machine_token"])
        self.ent_tok = ctk.CTkEntry(row_tok2, textvariable=self.tok_var,
                                     width=460, height=ENTRY_HEIGHT,
                                     font=FONT_NORMAL, show="•",
                                     placeholder_text="Cole o token aqui")
        self.ent_tok.pack(side="left", padx=(0, 6))
        self.btn_show = ctk.CTkButton(row_tok2, text="👁",
                                       width=60, height=BTN_HEIGHT,
                                       font=FONT_NORMAL,
                                       command=self._toggle_show)
        self.btn_show.pack(side="left", padx=2)
        self.btn_colar_tok = ctk.CTkButton(row_tok2, text="Colar",
                                            width=90, height=BTN_HEIGHT,
                                            font=FONT_NORMAL,
                                            command=self._colar_token)
        self.btn_colar_tok.pack(side="left", padx=2)
        self.btn_solicitar = ctk.CTkButton(row_tok2, text="Solicitar",
                                            width=130, height=BTN_HEIGHT,
                                            font=FONT_NORMAL,
                                            fg_color="#8b5cf6",
                                            command=self._abrir_vincular)
        self.btn_solicitar.pack(side="left", padx=2)

        row_status = ctk.CTkFrame(self, fg_color="transparent")
        row_status.pack(fill="x", padx=20, pady=8)
        ctk.CTkLabel(row_status, text="Status:",
                     font=FONT_NORMAL).pack(side="left")
        self.lbl_status = ctk.CTkLabel(row_status, text="offline",
                                        font=FONT_BOLD,
                                        text_color="#ef4444")
        self.lbl_status.pack(side="left", padx=6)
        self.lbl_info = ctk.CTkLabel(row_status, text="",
                                       font=FONT_NORMAL,
                                       text_color="#94a3b8",
                                       wraplength=600, justify="left")
        self.lbl_info.pack(side="left", padx=6)

        row_btn = ctk.CTkFrame(self, fg_color="transparent")
        row_btn.pack(pady=14)
        ctk.CTkButton(row_btn, text="🔍 Testar conexao",
                      width=200, height=BTN_HEIGHT,
                      font=FONT_NORMAL,
                      fg_color="#3b82f6",
                      command=self._testar).pack(side="left", padx=4)
        ctk.CTkButton(row_btn, text="💾 Salvar",
                      width=160, height=BTN_HEIGHT,
                      font=FONT_NORMAL,
                      fg_color="#10b981",
                      command=self._salvar).pack(side="left", padx=4)
        ctk.CTkButton(row_btn, text="✖ Fechar",
                      width=160, height=BTN_HEIGHT,
                      font=FONT_NORMAL,
                      fg_color="#64748b",
                      command=self.destroy).pack(side="left", padx=4)

        info = ctk.CTkFrame(self, fg_color="#0f172a", corner_radius=8)
        info.pack(fill="x", padx=20, pady=8)
        self.lbl_desc = ctk.CTkLabel(
            info, text="", font=FONT_NORMAL,
            text_color="#94a3b8", wraplength=820, justify="left")
        self.lbl_desc.pack(padx=10, pady=8, anchor="w")

        self._on_modo(self.modo_var.get())

    def _on_modo(self, modo):
        if modo == "local":
            self.ent_url.configure(state="disabled")
            self.btn_colar_url.configure(state="disabled")
            self.ent_mid.configure(state="disabled")
            self.btn_copiar_mid.configure(state="disabled")
            self.ent_tok.configure(state="disabled")
            self.btn_show.configure(state="disabled")
            self.btn_colar_tok.configure(state="disabled")
            self.btn_solicitar.configure(state="disabled")
            self.ent_db.configure(state="normal")
            self.btn_db.configure(state="normal")
            self.lbl_desc.configure(
                text="LOCAL: usa o banco SQLite local (.db).\n"
                     "Nao precisa de servidor rodando.\n"
                     "Nao usa vinculo (nao ha HTTP).\n"
                     "Escolha o .db abaixo.")
        else:
            self.ent_db.configure(state="disabled")
            self.btn_db.configure(state="disabled")
            self.ent_url.configure(state="normal")
            self.btn_colar_url.configure(state="normal")
            self.ent_mid.configure(state="readonly")
            self.btn_copiar_mid.configure(state="normal")
            self.ent_tok.configure(state="normal")
            self.btn_show.configure(state="normal")
            self.btn_colar_tok.configure(state="normal")
            self.btn_solicitar.configure(state="normal")
            if modo == "ngrok":
                self.lbl_desc.configure(
                    text="NGROK: consulta o servidor publico exposto "
                         "pelo ngrok.\nCole a URL publica "
                         "(https://xxxx.ngrok-free.app).\n"
                         "O vinculo (mid + token) e obrigatorio.")
            else:
                self.lbl_desc.configure(
                    text="VPS: consulta o servidor na VPS.\n"
                         "Cole http://IP_DA_VPS:8000 (ou https://dominio).\n"
                         "O vinculo (mid + token) e obrigatorio.")

    def _colar(self):
        try:
            t = self.clipboard_get().strip()
            if t:
                self.url_var.set(t)
        except Exception:
            pass

    def _colar_token(self):
        try:
            t = self.clipboard_get().strip()
            if t:
                self.tok_var.set(t)
        except Exception:
            pass

    def _copiar_mid(self):
        try:
            self.clipboard_clear()
            self.clipboard_append(self.mid_var.get())
            messagebox.showinfo("Copiado", "machine_id copiado.")
        except Exception as e:
            messagebox.showerror("Erro", str(e))

    def _toggle_show(self):
        atual = self.ent_tok.cget("show")
        self.ent_tok.configure(show="" if atual == "•" else "•")

    def _abrir_vincular(self):
        url = self.url_var.get().strip().rstrip("/")
        if not url:
            messagebox.showwarning("Aviso", "Informe a URL do servidor antes.")
            return
        try:
            import webbrowser
            webbrowser.open(f"{url}/vincular")
            messagebox.showinfo(
                "Solicitar vínculo",
                f"Abra a página no navegador e clique em "
                f"'Solicitar vínculo'.\n\n"
                f"Seu machine_id:\n{self.mid_var.get()}\n\n"
                f"Depois peça ao admin para autorizar em "
                f"'Máquinas > Pendentes'.")
        except Exception as e:
            messagebox.showerror("Erro", str(e))

    def _escolher_db(self):
        p = filedialog.askopenfilename(
            title="Banco .db", filetypes=[("SQLite", "*.db")])
        if p:
            self.db_var.set(p)

    def _testar(self):
        modo = self.modo_var.get()

        if modo == "local":
            p = self.db_var.get().strip()
            if not os.path.isfile(p):
                self.lbl_status.configure(text="offline",
                                            text_color="#ef4444")
                self.lbl_info.configure(text="arquivo .db nao encontrado")
                return
            c = db_count(p)
            self.lbl_status.configure(text="online", text_color="#10b981")
            self.lbl_info.configure(
                text=f"AP: {c.get('AP',0)} | FNR: {c.get('FNR',0)}")
            return

        url = self.url_var.get().strip().rstrip("/")
        if not url:
            messagebox.showwarning("Aviso", "Cole a URL do servidor.")
            return
        self.lbl_status.configure(text="testando...", text_color="#f59e0b")
        self.lbl_info.configure(text="")
        self.update_idletasks()

        mid = self.mid_var.get().strip()
        tok = self.tok_var.get().strip()

        def _run():
            rc = RemoteClient(url, machine_id=mid, machine_token=tok)
            res = rc.health(timeout=8)

            def _done():
                if res["ok"]:
                    self.lbl_status.configure(text="online",
                                                text_color="#10b981")
                    d = res["data"]
                    c = d.get("contagem", {})
                    ap = c.get("AP", {}).get("imagens", 0)
                    fnr = c.get("FNR", {}).get("imagens", 0)
                    mv = d.get("maquinas_vinculadas", "?")
                    mp = d.get("maquinas_pendentes", "?")
                    self.lbl_info.configure(
                        text=f"AP: {ap} | FNR: {fnr}\n"
                             f"vinculadas: {mv} | pendentes: {mp}")
                else:
                    self.lbl_status.configure(text="offline",
                                                text_color="#ef4444")
                    self.lbl_info.configure(
                        text=str(res.get("erro", ""))[:300])

            self.after(0, _done)

        threading.Thread(target=_run, daemon=True).start()

    def _salvar(self):
        modo = self.modo_var.get()
        url = self.url_var.get().strip().rstrip("/")
        dbp = self.db_var.get().strip()
        tok = self.tok_var.get().strip()

        if modo == "local":
            if not os.path.isfile(dbp):
                if not messagebox.askyesno(
                        "Aviso",
                        f"O arquivo .db nao existe:\n{dbp}\n"
                        f"Salvar mesmo assim?"):
                    return
        else:
            if not url:
                messagebox.showwarning("Aviso",
                                       "Informe a URL do servidor.")
                return

        self.conn["modo"] = modo
        self.conn["url"] = url
        self.conn["db_path"] = dbp
        self.conn["machine_token"] = tok
        save_conexao(self.conn)
        try:
            self.on_change(self.conn)
        except Exception:
            pass
        self.destroy()


# ============================================================
# Aba principal
# ============================================================
class MainTab(ctk.CTkFrame):
    WORKERS = 4

    def __init__(self, parent, conn):
        super().__init__(parent, fg_color="transparent")
        self.conn = conn
        self.modelo_var = None
        self.search_image_path = None
        self.img1_path = None
        self.img2_path = None
        self._search_cancel = False
        self._search_thread = None
        self._cards = []
        self.age_image_path = None
        self._age_thread = None
        self._age_cancel = False
        self._build()

    def _build(self):
        bar = ctk.CTkFrame(self, fg_color="#1e293b", corner_radius=10)
        bar.pack(fill="x", padx=8, pady=(8, 4))
        self.lbl_modo = ctk.CTkLabel(bar, text="",
                                      font=FONT_BOLD,
                                      text_color="#10b981")
        self.lbl_modo.pack(side="left", padx=12, pady=8)
        self.lbl_counts = ctk.CTkLabel(bar, text="",
                                        font=FONT_NORMAL,
                                        text_color="#94a3b8")
        self.lbl_counts.pack(side="right", padx=12)
        self._refresh_conn_labels()

        row_top = ctk.CTkFrame(self, fg_color="transparent")
        row_top.pack(fill="x", padx=8, pady=4)

        card_search = ctk.CTkFrame(row_top, fg_color="#1e293b",
                                    corner_radius=10)
        card_search.pack(side="left", fill="both", expand=True,
                          padx=(0, 4))
        ctk.CTkLabel(card_search, text="BUSCA FACIAL NO BANCO",
                     font=FONT_BOLD
                     ).pack(anchor="w", padx=12, pady=(10, 4))

        row1 = ctk.CTkFrame(card_search, fg_color="transparent")
        row1.pack(fill="x", padx=12, pady=4)
        ctk.CTkLabel(row1, text="Modelo:",
                     font=FONT_NORMAL).pack(side="left")
        self.modelo_var = tk.StringVar(value="AP")
        ctk.CTkSegmentedButton(row1, values=list(MODELOS),
                               variable=self.modelo_var,
                               width=200, height=SEG_HEIGHT,
                               font=FONT_NORMAL,
                               command=lambda _v: self._refresh_conn_labels()
                               ).pack(side="left", padx=8)
        ctk.CTkLabel(row1, text="Sim. min:",
                     font=FONT_NORMAL).pack(side="left",
                                                  padx=(16, 2))
        self.thr_var = tk.StringVar(value="80")
        ctk.CTkEntry(row1, textvariable=self.thr_var,
                     width=100, height=ENTRY_HEIGHT, justify="center",
                     font=FONT_NORMAL
                     ).pack(side="left")
        ctk.CTkLabel(row1, text="%",
                     font=FONT_NORMAL).pack(side="left", padx=(2, 0))

        row2 = ctk.CTkFrame(card_search, fg_color="transparent")
        row2.pack(fill="x", padx=12, pady=4)
        self.preview_search = ctk.CTkLabel(
            row2, text="Clique ou arraste\nimagem",
            width=THUMB_SIZE, height=THUMB_SIZE,
            fg_color="#0f172a", corner_radius=8,
            font=FONT_NORMAL, text_color="#94a3b8")
        self.preview_search.pack(side="left", padx=(0, 12))
        self.preview_search.bind("<Button-1>",
                                  lambda e: self._choose_search_image())

        col = ctk.CTkFrame(row2, fg_color="transparent")
        col.pack(side="left", fill="both", expand=True)
        ctk.CTkButton(col, text="Escolher imagem",
                      command=self._choose_search_image,
                      fg_color="#3b82f6", width=230, height=BTN_HEIGHT,
                      font=FONT_NORMAL
                      ).pack(anchor="w", pady=3)
        ctk.CTkButton(col, text="Buscar no BD",
                      command=self._do_search,
                      fg_color="#e11d48", width=230, height=BTN_HEIGHT,
                      font=FONT_NORMAL
                      ).pack(anchor="w", pady=3)
        self.btn_cancel = ctk.CTkButton(
            col, text="Cancelar",
            command=self._cancel_search,
            fg_color="#ef4444", width=230, height=BTN_HEIGHT,
            font=FONT_NORMAL, state="disabled")
        self.btn_cancel.pack(anchor="w", pady=3)
        self.lbl_search_status = ctk.CTkLabel(
            col, text="", font=FONT_NORMAL,
            text_color="#94a3b8", wraplength=480, justify="left")
        self.lbl_search_status.pack(anchor="w", pady=(4, 0))

        card_age = ctk.CTkFrame(row_top, fg_color="#1e293b",
                                 corner_radius=10)
        card_age.pack(side="left", fill="both", expand=True, padx=(4, 0))

        header_age = ctk.CTkFrame(card_age, fg_color="transparent")
        header_age.pack(fill="x", padx=12, pady=(10, 2))
        ctk.CTkLabel(header_age, text="DETECTAR IDADE",
                     font=FONT_BOLD).pack(side="left")
        ctk.CTkLabel(header_age, text="(age.toolpie.com)",
                     font=FONT_NORMAL,
                     text_color="#64748b").pack(side="left", padx=6)

        rowa = ctk.CTkFrame(card_age, fg_color="transparent")
        rowa.pack(fill="x", padx=12, pady=4)

        self.preview_age = ctk.CTkLabel(
            rowa, text="Clique ou arraste\nimagem",
            width=THUMB_SIZE, height=THUMB_SIZE,
            fg_color="#0f172a", corner_radius=8,
            font=FONT_NORMAL, text_color="#94a3b8")
        self.preview_age.pack(side="left", padx=(0, 12))
        self.preview_age.bind("<Button-1>",
                               lambda e: self._choose_age_image())

        cola = ctk.CTkFrame(rowa, fg_color="transparent")
        cola.pack(side="left", fill="both", expand=True)
        ctk.CTkButton(cola, text="Escolher imagem",
                      command=self._choose_age_image,
                      fg_color="#3b82f6", width=230, height=BTN_HEIGHT,
                      font=FONT_NORMAL
                      ).pack(anchor="w", pady=3)
        ctk.CTkButton(cola, text="Checar idade",
                      command=self._do_age_check,
                      fg_color="#e11d48", width=230, height=BTN_HEIGHT,
                      font=FONT_NORMAL
                      ).pack(anchor="w", pady=3)
        self.btn_cancel_age = ctk.CTkButton(
            cola, text="Cancelar",
            command=self._cancel_age,
            fg_color="#ef4444", width=230, height=BTN_HEIGHT,
            font=FONT_NORMAL, state="disabled")
        self.btn_cancel_age.pack(anchor="w", pady=3)
        self.lbl_age_status = ctk.CTkLabel(
            cola, text="", font=FONT_NORMAL,
            text_color="#94a3b8", wraplength=480, justify="left")
        self.lbl_age_status.pack(anchor="w", pady=(4, 0))

        self.lbl_age_result = ctk.CTkLabel(
            card_age, text="Idade: ---   |   Nascimento: ---",
            font=FONT_BOLD, text_color="#94a3b8")
        self.lbl_age_result.pack(anchor="w", padx=12, pady=(8, 12))

        card_cmp = ctk.CTkFrame(self, fg_color="#1e293b", corner_radius=10)
        card_cmp.pack(fill="x", padx=8, pady=4)
        ctk.CTkLabel(card_cmp, text="COMPARAR 2 IMAGENS",
                     font=FONT_BOLD
                     ).pack(anchor="w", padx=12, pady=(10, 4))

        rowc = ctk.CTkFrame(card_cmp, fg_color="transparent")
        rowc.pack(fill="x", padx=12, pady=4)

        self.cmp1 = ctk.CTkFrame(rowc, fg_color="#0f172a", corner_radius=8,
                                   width=THUMB_SIZE, height=THUMB_SIZE,
                                   border_width=2, border_color="#334155")
        self.cmp1.pack(side="left")
        self.cmp1.pack_propagate(False)
        self.cmp1_lbl = ctk.CTkLabel(
            self.cmp1, text="Imagem 1\nClique ou arraste",
            font=FONT_NORMAL, text_color="#94a3b8",
            width=THUMB_SIZE, height=THUMB_SIZE)
        self.cmp1_lbl.pack(fill="both", expand=True)
        self.cmp1_lbl.bind("<Button-1>", lambda e: self._load_cmp(1))

        self.cmp2 = ctk.CTkFrame(rowc, fg_color="#0f172a", corner_radius=8,
                                   width=THUMB_SIZE, height=THUMB_SIZE,
                                   border_width=2, border_color="#334155")
        self.cmp2.pack(side="left", padx=12)
        self.cmp2.pack_propagate(False)
        self.cmp2_lbl = ctk.CTkLabel(
            self.cmp2, text="Imagem 2\nClique ou arraste",
            font=FONT_NORMAL, text_color="#94a3b8",
            width=THUMB_SIZE, height=THUMB_SIZE)
        self.cmp2_lbl.pack(fill="both", expand=True)
        self.cmp2_lbl.bind("<Button-1>", lambda e: self._load_cmp(2))

        col2 = ctk.CTkFrame(rowc, fg_color="transparent")
        col2.pack(side="left", fill="both", expand=True, padx=12)

        ctk.CTkButton(col2, text="Comparar",
                      command=self._do_compare,
                      fg_color="#8b5cf6", width=220, height=BTN_HEIGHT,
                      font=FONT_NORMAL
                      ).pack(anchor="w", pady=3)
        ctk.CTkButton(col2, text="Limpar",
                      command=self._clear_compare,
                      fg_color="#64748b", width=220, height=BTN_HEIGHT,
                      font=FONT_NORMAL
                      ).pack(anchor="w", pady=3)

        row_thr = ctk.CTkFrame(col2, fg_color="transparent")
        row_thr.pack(anchor="w", pady=(10, 0))
        ctk.CTkLabel(row_thr, text="Similaridade min:",
                     font=FONT_NORMAL).pack(side="left")
        self.cmp_thr_var = tk.StringVar(value="80")
        ctk.CTkEntry(row_thr, textvariable=self.cmp_thr_var,
                     width=100, height=ENTRY_HEIGHT, justify="center",
                     font=FONT_NORMAL
                     ).pack(side="left", padx=4)
        ctk.CTkLabel(row_thr, text="%",
                     font=FONT_NORMAL).pack(side="left")

        self.lbl_cmp = ctk.CTkLabel(
            col2, text="Similaridade: ---",
            font=FONT_BOLD, text_color="#94a3b8")
        self.lbl_cmp.pack(anchor="w", pady=(8, 0))

        ctk.CTkLabel(self, text="RESULTADOS",
                     font=FONT_BOLD
                     ).pack(anchor="w", padx=12, pady=(8, 2))
        self.results = ctk.CTkScrollableFrame(self, fg_color="#0f172a",
                                                corner_radius=10)
        self.results.pack(fill="both", expand=True, padx=8, pady=(0, 8))

        self.after(200, self._setup_dnd_search)
        self.after(200, self._setup_dnd_compare)
        self.after(200, self._setup_dnd_age)

    def atualizar_conexao(self, conn):
        self.conn = conn
        self._refresh_conn_labels()

    def _refresh_conn_labels(self):
        modo = self.conn.get("modo", "local")
        if modo == "local":
            self.lbl_modo.configure(
                text=f"LOCAL - "
                     f"{os.path.basename(self.conn.get('db_path',''))}",
                text_color="#94a3b8")
            c = db_count(self.conn.get("db_path", ""))
            self.lbl_counts.configure(
                text=f"AP: {c['AP']} | FNR: {c['FNR']}")
        else:
            self.lbl_modo.configure(
                text=f"{modo.upper()} - {self.conn.get('url','')}",
                text_color="#10b981")
            url = self.conn.get("url", "")
            mid = self.conn.get("machine_id", "")
            tok = self.conn.get("machine_token", "")
            rc = RemoteClient(url, machine_id=mid, machine_token=tok)

            def _probe():
                r = rc.health(timeout=5)

                def _upd():
                    if r["ok"]:
                        c = r["data"].get("contagem", {})
                        ap = c.get("AP", {}).get("imagens", 0)
                        fnr = c.get("FNR", {}).get("imagens", 0)
                        self.lbl_counts.configure(
                            text=f"AP: {ap} | FNR: {fnr}")
                    else:
                        self.lbl_counts.configure(text="offline")

                self.after(0, _upd)

            threading.Thread(target=_probe, daemon=True).start()

    def _get_threshold_pct(self):
        try:
            v = float(str(self.thr_var.get()).replace(',', '.'))
        except Exception:
            v = 80.0
        return max(0.0, min(100.0, v))

    def _setup_dnd_search(self):
        if not DND_AVAILABLE:
            return
        try:
            TkinterDnD._require(self.winfo_toplevel())
            self.preview_search.drop_target_register(DND_FILES)
            self.preview_search.dnd_bind('<<Drop>>', self._on_drop_search)
        except Exception as e:
            print(f"[DND] busca falhou: {e}")

    def _on_drop_search(self, event):
        try:
            data = event.data if hasattr(event, "data") else ""
            paths = parse_drop_data(data)
            p = _first_image(paths)
            if not p:
                messagebox.showwarning(
                    "Aviso",
                    "Nenhuma imagem valida no que foi arrastado.")
                return
            self._aplicar_search(p)
        except Exception as e:
            print(f"[DND] drop search: {e}")

    def _setup_dnd_compare(self):
        if not DND_AVAILABLE:
            return
        try:
            TkinterDnD._require(self.winfo_toplevel())
        except Exception as e:
            print(f"[DND] _require falhou: {e}")
            return
        for w, num in ((self.cmp1, 1), (self.cmp1_lbl, 1),
                       (self.cmp2, 2), (self.cmp2_lbl, 2)):
            try:
                w.drop_target_register(DND_FILES)
                w.dnd_bind('<<Drop>>',
                            lambda e, n=num: self._on_drop_cmp(e, n))
            except Exception as ex:
                print(f"[DND] widget {num}: {ex}")

    def _on_drop_cmp(self, event, num):
        try:
            data = event.data if hasattr(event, "data") else ""
            paths = parse_drop_data(data)
            p = _first_image(paths)
            if not p:
                messagebox.showwarning(
                    "Aviso",
                    "Nenhuma imagem valida no que foi arrastado.")
                return
            self._aplicar_cmp(num, p)
        except Exception as e:
            print(f"[DND] drop cmp {num}: {e}")

    def _setup_dnd_age(self):
        if not DND_AVAILABLE:
            return
        try:
            TkinterDnD._require(self.winfo_toplevel())
            self.preview_age.drop_target_register(DND_FILES)
            self.preview_age.dnd_bind('<<Drop>>', self._on_drop_age)
        except Exception as e:
            print(f"[DND] age falhou: {e}")

    def _on_drop_age(self, event):
        try:
            data = event.data if hasattr(event, "data") else ""
            paths = parse_drop_data(data)
            p = _first_image(paths)
            if not p:
                messagebox.showwarning(
                    "Aviso",
                    "Nenhuma imagem valida no que foi arrastado.")
                return
            self._aplicar_age(p)
        except Exception as e:
            print(f"[DND] drop age: {e}")

    def _apply_thumb(self, label_widget, path):
        im = make_thumb(path, (THUMB_SIZE, THUMB_SIZE))
        if im is None:
            return False
        ph = ctk.CTkImage(light_image=im, dark_image=im,
                          size=(THUMB_SIZE, THUMB_SIZE))
        label_widget.configure(image=ph, text="")
        label_widget._image = ph
        return True

    def _aplicar_search(self, p):
        self.search_image_path = p
        self._apply_thumb(self.preview_search, p)
        self.lbl_search_status.configure(
            text=f"Imagem: {os.path.basename(p)}", text_color="#10b981")

    def _aplicar_cmp(self, num, p):
        if num == 1:
            self.img1_path = p
            self._apply_thumb(self.cmp1_lbl, p)
        else:
            self.img2_path = p
            self._apply_thumb(self.cmp2_lbl, p)

    def _aplicar_age(self, p):
        self.age_image_path = p
        self._apply_thumb(self.preview_age, p)
        self.lbl_age_status.configure(
            text=f"Imagem: {os.path.basename(p)}", text_color="#10b981")
        self.lbl_age_result.configure(
            text="Idade: ---   |   Nascimento: ---",
            text_color="#94a3b8")

    def _choose_search_image(self):
        p = filedialog.askopenfilename(
            title="Imagem de busca",
            filetypes=[("Imagens", "*.jpg *.jpeg *.png *.bmp *.webp")])
        if p:
            self._aplicar_search(p)

    def _choose_age_image(self):
        p = filedialog.askopenfilename(
            title="Imagem para detectar idade",
            filetypes=[("Imagens", "*.jpg *.jpeg *.png *.bmp *.webp")])
        if p:
            self._aplicar_age(p)

    def _cancel_search(self):
        self._search_cancel = True
        self.lbl_search_status.configure(text="Cancelando...",
                                           text_color="#f59e0b")

    def _cancel_age(self):
        self._age_cancel = True
        self.lbl_age_status.configure(text="Cancelando...",
                                       text_color="#f59e0b")

    def _do_search(self):
        if self._search_thread and self._search_thread.is_alive():
            return
        if not self.search_image_path:
            messagebox.showwarning("Aviso", "Escolha uma imagem.")
            return
        if not HAS_FR:
            messagebox.showerror("Erro", "face_recognition nao instalado.")
            return

        modelo = self.modelo_var.get()
        thr_pct = self._get_threshold_pct()
        conn = dict(self.conn)
        img_path = self.search_image_path

        self._search_cancel = False
        self.btn_cancel.configure(state="normal")
        self.lbl_search_status.configure(text="Extraindo encoding...",
                                           text_color="#f59e0b")
        self._clear_results()

        self._search_thread = threading.Thread(
            target=self._search_worker,
            args=(img_path, modelo, thr_pct, self.WORKERS, conn),
            daemon=True)
        self._search_thread.start()

    def _search_worker(self, img_path, modelo, thr_pct, workers, conn):
        enc = encode_face(img_path)
        if enc is None:
            self.after(0, lambda: self._finish_search(
                [], "Nenhum rosto detectado na imagem.", "#ef4444"))
            return

        modo = conn.get("modo", "local")

        if modo == "local":
            dbp = conn.get("db_path", "")
            lista = db_load_encodings(dbp, modelo)
            if not lista:
                self.after(0, lambda: self._finish_search(
                    [], f"Banco vazio no modelo {modelo}.", "#f59e0b"))
                return
            self.after(0, lambda: self.lbl_search_status.configure(
                text=f"Comparando com {len(lista)} registros..."))
            results = []
            done = 0
            total = len(lista)
            for item in lista:
                if self._search_cancel:
                    break
                try:
                    enc2 = item["encoding"]
                    dist = float(np.linalg.norm(enc - enc2))
                    sim = (1.0 - dist) * 100
                    if sim >= thr_pct:
                        results.append({
                            "path2": item["path"],
                            "pasta2": item["folder"],
                            "similaridade": sim,
                            "modelo": modelo,
                            "fonte": f"local ({modo})",
                        })
                except Exception:
                    continue
                done += 1
                if done % 25 == 0:
                    self.after(0, lambda d=done, t=total, r=len(results):
                               self.lbl_search_status.configure(
                                   text=f"{d}/{t} - {r} matches"))
            results.sort(key=lambda x: x["similaridade"], reverse=True)
            msg = f"[{modelo}] {len(results)} matches (>= {thr_pct:.0f}%)"
            self.after(0, lambda: self._finish_search(
                results, msg, "#10b981"))
            return

        rc = RemoteClient(conn.get("url", ""),
                          machine_id=conn.get("machine_id", ""),
                          machine_token=conn.get("machine_token", ""))
        self.after(0, lambda: self.lbl_search_status.configure(
            text=f"Consultando {conn.get('url')}..."))
        r = rc.check(enc, modelo, thr_pct / 100.0)
        if not r["ok"]:
            err = r.get("erro", "erro")
            self.after(0, lambda: self._finish_search(
                [], f"Erro remoto: {err}", "#ef4444"))
            return
        data = r["data"]
        results = []
        for it in data.get("resultados", []):
            results.append({
                "path2": it["path"],
                "pasta2": it.get("folder", ""),
                "similaridade": float(it["similaridade"]),
                "modelo": modelo,
                "fonte": f"remoto ({modo})",
                "preview_url": it.get("preview_url", "")
            })
        results.sort(key=lambda x: x["similaridade"], reverse=True)
        msg = f"[{modelo}] {len(results)} matches (remoto {modo})"
        self.after(0, lambda: self._finish_search(
            results, msg, "#10b981"))

    def _finish_search(self, results, msg, color):
        self._render_results(results)
        self.lbl_search_status.configure(text=msg, text_color=color)
        self.btn_cancel.configure(state="disabled")
        gc.collect()

    def _clear_results(self):
        for w in self.results.winfo_children():
            w.destroy()
        self._cards = []

    def _render_results(self, results):
        self._clear_results()
        if not results:
            ctk.CTkLabel(self.results, text="Nenhum resultado.",
                         text_color="#64748b",
                         font=FONT_NORMAL).pack(pady=20)
            return
        
        base_url = ""
        if self.conn.get("modo") != "local":
            base_url = self.conn.get("url", "")
            
        for r in results:
            c = ResultCard(self.results, r, base_url=base_url)
            c.pack(fill="x", padx=6, pady=4)
            self._cards.append(c)

    def _do_age_check(self):
        if self._age_thread and self._age_thread.is_alive():
            return
        if not self.age_image_path:
            messagebox.showwarning("Aviso", "Escolha uma imagem.")
            return
        if not HAS_REQUESTS:
            messagebox.showerror("Erro", "requests nao instalado.")
            return

        img = self.age_image_path
        self._age_cancel = False
        self.btn_cancel_age.configure(state="normal")
        self.lbl_age_status.configure(
            text="Consultando age.toolpie.com...", text_color="#f59e0b")
        self.lbl_age_result.configure(
            text="Idade: ...   |   Nascimento: ...", text_color="#f59e0b")

        def worker():
            idade = age_detectar_online(img)

            def done():
                if self._age_cancel:
                    self.btn_cancel_age.configure(state="disabled")
                    return
                self.btn_cancel_age.configure(state="disabled")
                if idade is None:
                    self.lbl_age_status.configure(
                        text="Nao foi possivel detectar a idade "
                             "(verifique conexao ou a imagem).",
                        text_color="#ef4444")
                    self.lbl_age_result.configure(
                        text="Idade: ---   |   Nascimento: ---",
                        text_color="#ef4444")
                    return
                ano = age_calcular_ano_nascimento(idade)
                ano_atual = datetime.now().year
                cor = "#10b981" if idade >= 18 else "#f59e0b"
                self.lbl_age_result.configure(
                    text=(f"Idade: {idade} anos   |   "
                          f"Nascimento estimado: {ano}   "
                          f"(ano atual: {ano_atual})"),
                    text_color=cor)
                self.lbl_age_status.configure(
                    text=f"Fonte: age.toolpie.com | "
                         f"imagem: {os.path.basename(img)}",
                    text_color="#94a3b8")

            self.after(0, done)

        self._age_thread = threading.Thread(target=worker, daemon=True)
        self._age_thread.start()

    def _load_cmp(self, num):
        p = filedialog.askopenfilename(
            title=f"Imagem {num}",
            filetypes=[("Imagens", "*.jpg *.jpeg *.png *.bmp *.webp")])
        if p:
            self._aplicar_cmp(num, p)

    def _clear_compare(self):
        self.img1_path = None
        self.img2_path = None
        self.cmp1_lbl.configure(image=None,
                                  text="Imagem 1\nClique ou arraste")
        self.cmp2_lbl.configure(image=None,
                                  text="Imagem 2\nClique ou arraste")
        self.lbl_cmp.configure(text="Similaridade: ---",
                                text_color="#94a3b8")
        try:
            self.cmp_thr_var.set("80")
        except Exception:
            pass

    def _do_compare(self):
        if not self.img1_path or not self.img2_path:
            messagebox.showwarning("Aviso", "Carregue as 2 imagens.")
            return
        if not HAS_FR:
            messagebox.showerror("Erro", "face_recognition nao instalado.")
            return
        try:
            lim = float(str(self.cmp_thr_var.get()).replace(",", "."))
        except Exception:
            lim = 80.0
        lim = max(0.0, min(100.0, lim))

        self.lbl_cmp.configure(text="Comparando...", text_color="#f59e0b")
        self.update_idletasks()
        try:
            e1 = encode_face(self.img1_path)
            e2 = encode_face(self.img2_path)
            if e1 is None or e2 is None:
                self.lbl_cmp.configure(
                    text="Nenhum rosto detectado em pelo menos 1 imagem",
                    text_color="#ef4444")
                return
            dist = float(np.linalg.norm(e1 - e2))
            sim = (1.0 - dist) * 100
            if sim < lim:
                color = "#ef4444"
                txt = f"Similaridade: {sim:.1f}%  (abaixo de {lim:.0f}%)"
            elif sim >= 80:
                color = "#10b981"
                txt = f"Similaridade: {sim:.1f}%  (>= {lim:.0f}%)"
            else:
                color = "#f59e0b"
                txt = f"Similaridade: {sim:.1f}%  (>= {lim:.0f}%)"
            self.lbl_cmp.configure(text=txt, text_color=color)
        except Exception as e:
            messagebox.showerror("Erro", f"Erro: {e}")
        finally:
            gc.collect()


# ============================================================
# App
# ============================================================
if DND_AVAILABLE:
    class MainApplication(ctk.CTk, TkinterDnD.DnDWrapper):
        def __init__(self):
            ctk.CTk.__init__(self)
            try:
                self.TkdndVersion = TkinterDnD._require(self)
            except Exception as e:
                print(f"[DND] root falhou: {e}")
            self._init_common()

        def _init_common(self):
            ctk.set_appearance_mode("dark")
            ctk.set_default_color_theme("blue")
            self.title(f"{APP_NAME} v{APP_VERSION}")
            self.geometry("1500x980")
            self.minsize(1300, 900)
            self.conn = load_conexao()
            self._build()
            self.protocol("WM_DELETE_WINDOW", self._on_close)

        def _build(self):
            header = ctk.CTkFrame(self, fg_color="#1e293b",
                                   corner_radius=0, height=72)
            header.pack(fill="x")
            header.pack_propagate(False)
            ctk.CTkLabel(header, text=f"  {APP_NAME}",
                         font=FONT_BOLD,
                         text_color="#e11d48").pack(side="left", padx=15)
            ctk.CTkLabel(header, text=f"v{APP_VERSION}",
                         font=FONT_NORMAL,
                         text_color="#94a3b8").pack(side="left")
            ctk.CTkButton(header, text="Conexao",
                          width=170, height=BTN_HEIGHT,
                          font=FONT_NORMAL,
                          fg_color="#3b82f6",
                          command=self._open_conn
                          ).pack(side="right", padx=15)
            ctk.CTkLabel(
                header,
                text=("dlib: " + ("OK" if HAS_FR else "OFF") +
                      "  |  requests: " + ("OK" if HAS_REQUESTS else "OFF") +
                      "  |  dnd: " + ("OK" if DND_AVAILABLE else "OFF") +
                      "  |  numpy: " + np.__version__),
                font=FONT_NORMAL,
                text_color="#94a3b8").pack(side="right", padx=15)

            self.tab = MainTab(self, self.conn)
            self.tab.pack(fill="both", expand=True, padx=8, pady=8)

            self.status = ctk.CTkLabel(self, text="Pronto",
                                         font=FONT_NORMAL,
                                         text_color="#94a3b8", anchor="w")
            self.status.pack(fill="x", padx=8, pady=2)

        def _open_conn(self):
            ConnectionWindow(self, on_change=self._on_conn)

        def _on_conn(self, conn):
            self.conn = conn
            self.tab.atualizar_conexao(conn)

        def _on_close(self):
            try:
                self.tab._search_cancel = True
                self.tab._age_cancel = True
            except Exception:
                pass
            self.destroy()
else:
    class MainApplication(ctk.CTk):
        def __init__(self):
            super().__init__()
            self._init_common()

        def _init_common(self):
            ctk.set_appearance_mode("dark")
            ctk.set_default_color_theme("blue")
            self.title(f"{APP_NAME} v{APP_VERSION}")
            self.geometry("1500x980")
            self.minsize(1300, 900)
            self.conn = load_conexao()
            self._build()
            self.protocol("WM_DELETE_WINDOW", self._on_close)

        def _build(self):
            header = ctk.CTkFrame(self, fg_color="#1e293b",
                                   corner_radius=0, height=72)
            header.pack(fill="x")
            header.pack_propagate(False)
            ctk.CTkLabel(header, text=f"  {APP_NAME}",
                         font=FONT_BOLD,
                         text_color="#e11d48").pack(side="left", padx=15)
            ctk.CTkLabel(header, text=f"v{APP_VERSION}",
                         font=FONT_NORMAL,
                         text_color="#94a3b8").pack(side="left")
            ctk.CTkButton(header, text="Conexao",
                          width=170, height=BTN_HEIGHT,
                          font=FONT_NORMAL,
                          fg_color="#3b82f6",
                          command=self._open_conn
                          ).pack(side="right", padx=15)
            ctk.CTkLabel(
                header,
                text=("dlib: " + ("OK" if HAS_FR else "OFF") +
                      "  |  requests: " + ("OK" if HAS_REQUESTS else "OFF") +
                      "  |  dnd: " + ("OK" if DND_AVAILABLE else "OFF") +
                      "  |  numpy: " + np.__version__),
                font=FONT_NORMAL,
                text_color="#94a3b8").pack(side="right", padx=15)

            self.tab = MainTab(self, self.conn)
            self.tab.pack(fill="both", expand=True, padx=8, pady=8)

            self.status = ctk.CTkLabel(self, text="Pronto",
                                         font=FONT_NORMAL,
                                         text_color="#94a3b8", anchor="w")
            self.status.pack(fill="x", padx=8, pady=2)

        def _open_conn(self):
            ConnectionWindow(self, on_change=self._on_conn)

        def _on_conn(self, conn):
            self.conn = conn
            self.tab.atualizar_conexao(conn)

        def _on_close(self):
            try:
                self.tab._search_cancel = True
                self.tab._age_cancel = True
            except Exception:
                pass
            self.destroy()


if __name__ == "__main__":
    app = MainApplication()
    app.mainloop()