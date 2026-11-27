"""
QR Opener + OCR PIN + CAPTCHA Manual/Otomatis (.pyw - tanpa console)
=====================================================================
CAPTCHA: manual (default) atau otomatis lewat OCR (tanpa API).
Semua pemrosesan lokal — tidak ada panggilan API eksternal.

Install:
    python -m pip install opencv-python pillow rapidocr onnxruntime zxing-cpp websocket-client pystray
"""

import base64
import hashlib
import json
import os
import queue
import re
import socket
import subprocess
import sys
import threading
import time
import traceback
import urllib.request
import webbrowser
from datetime import datetime, timedelta, timezone
from io import BytesIO

try:
    import cv2
    import numpy as np
    from PIL import Image, ImageGrab
except ImportError as _e:
    import ctypes as _ct
    _ct.windll.user32.MessageBoxW(
        0,
        f"Library belum terpasang: {_e.name}\n\nJalankan di Command Prompt:\n"
        "python -m pip install opencv-python pillow rapidocr onnxruntime zxing-cpp websocket-client pystray",
        "QR Opener", 0x10)
    raise SystemExit(1)

import tkinter as tk
from tkinter import messagebox
from PIL import ImageTk

import ctypes
from ctypes import wintypes

try:
    ctypes.windll.shcore.SetProcessDpiAwareness(1)
except Exception:
    pass

# ---------------------------------------------------------------- konfigurasi
BASE_DIR = os.path.dirname(os.path.abspath(sys.argv[0])) if getattr(sys, "frozen", False) \
    else os.path.dirname(os.path.abspath(__file__))
LOG_FILE = os.path.join(BASE_DIR, "qr_opener.log")
URL_PATTERN = re.compile(r"^(https?://|www\.)", re.IGNORECASE)
LOCK_PORT = 48653
POLL_MS = 500
DEFAULT_DELAY_SEC = 4
BROWSERS = {
    "chrome.exe", "msedge.exe", "firefox.exe", "brave.exe",
    "opera.exe", "vivaldi.exe", "iexplore.exe", "browser.exe",
}

WIB = timezone(timedelta(hours=7))
CONFIG_FILE = os.path.join(BASE_DIR, "qr_opener_config.json")

PIN_RE = re.compile(r"(?<![A-Za-z])(?:[Pp][Ii][Nn]|IN)(?![A-Za-z])[^\d]{0,12}(\d(?:[ \-]?\d){5})(?!\d)")

detector = cv2.QRCodeDetector()

# ---------------------------------------------------------------- utilitas
def log(msg):
    try:
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {msg}\n")
    except Exception:
        pass

def single_instance():
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.bind(("127.0.0.1", LOCK_PORT))
    except OSError:
        try:
            ctypes.windll.user32.MessageBoxW(
                0, "QR Opener sudah berjalan.\n\nAkhiri proses lama di Task Manager.", "QR Opener", 0x40)
        except Exception:
            pass
        sys.exit(0)
    return s

try:
    import zxingcpp
except Exception:
    zxingcpp = None

_aruco_cls = getattr(cv2, "QRCodeDetectorAruco", None)

def _pad(a, n=40):
    val = 255 if a.ndim == 2 else (255, 255, 255)
    return cv2.copyMakeBorder(a, n, n, n, n, cv2.BORDER_CONSTANT, value=val)

def _variants(rgb):
    yield rgb
    yield _pad(rgb)
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    for ch in (rgb[:, :, 0], gray):
        _, th = cv2.threshold(ch, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
        yield _pad(th)
    yield _pad(cv2.resize(rgb, None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC))
    yield _pad(cv2.resize(rgb, None, fx=0.5, fy=0.5, interpolation=cv2.INTER_AREA))

def _decode_once(img):
    texts = []
    if zxingcpp is not None:
        try:
            texts = [r.text for r in zxingcpp.read_barcodes(img) if r.text]
        except Exception:
            pass
    if texts:
        return texts
    bgr = img if img.ndim == 3 else cv2.cvtColor(img, cv2.COLOR_GRAY2BGR)
    detectors = [detector] + ([_aruco_cls()] if _aruco_cls else [])
    for det in detectors:
        try:
            ok, decoded, _, _ = det.detectAndDecodeMulti(bgr)
            if ok:
                texts = [d for d in decoded if d]
        except Exception:
            pass
        if not texts:
            try:
                data, _, _ = det.detectAndDecode(bgr)
                if data:
                    texts = [data]
            except Exception:
                pass
        if texts:
            return texts
    return []

def decode_qr(pil_image):
    rgb = np.array(pil_image.convert("RGB"))
    for v in _variants(rgb):
        texts = _decode_once(v)
        if texts:
            return list(dict.fromkeys(texts))
    return []

# ---------------------------------------------------------------- OCR PIN
_ocr_lock = threading.Lock()
_ocr_runner = None
_engine = None
_engine_new = False

def _get_engine():
    """Kembalikan (engine RapidOCR, apakah versi baru 'rapidocr')."""
    global _engine, _engine_new
    with _ocr_lock:
        if _engine is None:
            try:
                from rapidocr import RapidOCR
                _engine, _engine_new = RapidOCR(), True
            except ImportError:
                from rapidocr_onnxruntime import RapidOCR
                _engine, _engine_new = RapidOCR(), False
        return _engine, _engine_new

def get_ocr():
    global _ocr_runner
    if _ocr_runner is not None:
        return _ocr_runner
    eng, new = _get_engine()
    if new:
        def run(bgr):
            res = eng(bgr)
            txts = getattr(res, "txts", None)
            if not txts:
                return []
            boxes = getattr(res, "boxes", None)
            ok = boxes is not None and len(boxes) == len(txts)
            return [(str(t), _bbox(boxes[i]) if ok else (0, 0, 0, 0)) for i, t in enumerate(txts)]
    else:
        def run(bgr):
            res, _ = eng(bgr)
            return [(str(r[1]), _bbox(r[0])) for r in res] if res else []
    _ocr_runner = run
    return run

def _bbox(box):
    xs = [float(pt[0]) for pt in box]
    ys = [float(pt[1]) for pt in box]
    return (min(xs), min(ys), max(xs), max(ys))

def ocr_items(pil_image):
    bgr = cv2.cvtColor(np.array(pil_image.convert("RGB")), cv2.COLOR_RGB2BGR)
    return get_ocr()(bgr)

def ocr_texts(pil_image):
    return [t for t, _ in ocr_items(pil_image)]

def find_pin(texts, allow_unlabeled=False):
    full = " ".join(texts)
    m = PIN_RE.search(full)
    if m:
        return re.sub(r"\D", "", m.group(1))
    if allow_unlabeled:
        nums = set(re.findall(r"(?<!\d)\d{6}(?!\d)", full))
        if len(nums) == 1:
            return nums.pop()
    return None

# ---------------------------------------------------------------- Auto CAPTCHA (OCR)
_CONFUSE_DIGIT = {"O": "0", "Q": "0", "D": "0", "I": "1", "L": "1", "l": "1", "o": "0",
                  "Z": "2", "z": "2", "S": "5", "s": "5", "B": "8", "G": "6", "g": "9", "T": "7"}

def _pad_white(a, n=24):
    val = 255 if a.ndim == 2 else (255, 255, 255)
    return cv2.copyMakeBorder(a, n, n, n, n, cv2.BORDER_CONSTANT, value=val)

def _to_pil(gray):
    return Image.fromarray(_pad_white(gray))

def preprocess_captcha(png_bytes):
    """Beberapa varian gambar captcha (semua diberi margin putih)."""
    out = []
    try:
        pil = Image.open(BytesIO(png_bytes)).convert("RGB")
    except Exception:
        return out
    arr = np.array(pil)
    out.append(Image.fromarray(_pad_white(arr)))
    gray = cv2.cvtColor(arr, cv2.COLOR_RGB2GRAY)

    for scale in (3, 4):
        big = cv2.resize(gray, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
        out.append(_to_pil(big))

        blur = cv2.medianBlur(big, 3)
        _, otsu = cv2.threshold(blur, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
        if otsu.mean() < 127:            # pastikan teks gelap di latar terang
            otsu = 255 - otsu
        out.append(_to_pil(otsu))

        # buang garis/titik tipis (noise): open lalu close
        k = np.ones((2, 2), np.uint8)
        clean = cv2.morphologyEx(otsu, cv2.MORPH_OPEN, k)
        clean = cv2.morphologyEx(clean, cv2.MORPH_CLOSE, k)
        out.append(_to_pil(clean))

        ad = cv2.adaptiveThreshold(blur, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
                                   cv2.THRESH_BINARY, 31, 10)
        out.append(_to_pil(ad))

    den = cv2.fastNlMeansDenoising(cv2.resize(gray, None, fx=3, fy=3,
                                              interpolation=cv2.INTER_CUBIC), None, 10, 7, 21)
    _, th = cv2.threshold(den, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    out.append(_to_pil(th))

    for ch in range(3):                  # captcha berwarna: isolasi tiap channel
        c = cv2.resize(arr[:, :, ch], None, fx=3, fy=3, interpolation=cv2.INTER_CUBIC)
        _, t = cv2.threshold(c, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
        if t.mean() < 127:
            t = 255 - t
        out.append(_to_pil(t))
    return out


def _ocr_candidates(bgr):
    """[(teks, bobot)] — mode recognition-only (utama) + deteksi+recognition (cadangan)."""
    res = []
    try:
        eng, new = _get_engine()
        if new:
            r = eng(bgr, use_det=False, use_cls=False, use_rec=True)
            txts = getattr(r, "txts", None) or ()
            scs = getattr(r, "scores", None) or ()
            res += [(str(t), float(s)) for t, s in zip(txts, scs)]
        else:
            r, _ = eng(bgr, use_det=False, use_cls=False, use_rec=True)
            res += [(str(x[0]), float(x[1])) for x in (r or [])]
    except Exception:
        pass
    try:
        items = get_ocr()(bgr)
        if items:
            res.append(("".join(t for t, _ in items), 0.5))
    except Exception:
        pass
    return res


def _clean_captcha(text, cfg):
    charset = str(cfg.get("captcha_charset") or "alnum")
    if charset == "digits":
        text = "".join(_CONFUSE_DIGIT.get(c, c) for c in text)
        text = re.sub(r"\D", "", text)
    elif charset == "letters":
        text = re.sub(r"[^A-Za-z]", "", text)
    else:
        text = re.sub(r"[^A-Za-z0-9]", "", text)
    case = str(cfg.get("captcha_case") or "")
    if case == "upper":
        text = text.upper()
    elif case == "lower":
        text = text.lower()
    return text


def _vote(cands, want_len=0):
    """Voting per posisi karakter, dibobot skor OCR.
    Return (kode, jumlah kandidat yang persis sama dengan kode)."""
    if want_len:
        cands = [c for c in cands if len(c[0]) == want_len]
    if not cands:
        return None, 0
    by_len = {}
    for t, w in cands:
        by_len[len(t)] = by_len.get(len(t), 0) + w
    L = max(by_len, key=by_len.get)
    group = [(t, w) for t, w in cands if len(t) == L]
    code = ""
    for i in range(L):
        score = {}
        for t, w in group:
            score[t[i]] = score.get(t[i], 0) + w
        code += max(score, key=score.get)
    return code, sum(1 for t, _ in group if t == code)


def auto_read_captcha(png_bytes, cfg=None):
    """Baca captcha lewat OCR lintas varian.
    Return: (kode_terbaik, jumlah_kandidat_setuju) atau (None, 0)."""
    cfg = cfg or {}
    try:
        get_ocr()
    except Exception:
        return None, 0

    want_len = int(cfg.get("captcha_len") or 0)
    cands = []
    for variant in preprocess_captcha(png_bytes):
        try:
            bgr = cv2.cvtColor(np.array(variant.convert("RGB")), cv2.COLOR_RGB2BGR)
        except Exception:
            continue
        for text, conf in _ocr_candidates(bgr):
            t = _clean_captcha(text, cfg)
            if 3 <= len(t) <= 10:
                cands.append((t, max(conf, 0.05)))
    log(f"Kandidat OCR captcha: {[c[0] for c in cands][:20]}")
    return _vote(cands, want_len)

# ---------------------------------------------------------------- Teks SIAK
NIK_LABEL_RE = re.compile(r"(?i)\bNIK\b[^\d]{0,10}(\d{16})(?!\d)")
NIK_ANY_RE = re.compile(r"(?<!\d)(\d{16})(?!\d)")
NAMA_RE = re.compile(r"(?i:nama(?:\s+lengkap)?)\s*[:\-]?\s*((?:[A-Z][A-Z'.\-]*(?![a-z])\s*)+)")
NAMA_STOP = {"NIK", "NO", "KK", "TEMPAT", "TGL", "TANGGAL", "JENIS", "ALAMAT", "PIN", "IKD"}
NAMA_LABEL_RE = re.compile(r"(?i)\s*nama\s*lengkap\s*:?\s*")
NAMA_VALID_RE = re.compile(r"[A-Za-z][A-Za-z .'\-,]*")

def find_name_by_layout(items):
    for i, (t, (x0, y0, x1, y1)) in enumerate(items):
        if not NAMA_LABEL_RE.fullmatch(t):
            continue
        h = max(1.0, y1 - y0)
        below, right = None, None
        for j, (t2, (a0, b0, a1, b1)) in enumerate(items):
            if j == i:
                continue
            val = t2.strip().lstrip(":").strip()
            if not val or not NAMA_VALID_RE.fullmatch(val) or NAMA_LABEL_RE.fullmatch(t2):
                continue
            if b0 >= y1 - h * 0.3 and (b0 - y1) <= h * 3 and (min(x1, a1) - max(x0, a0) > 0 or abs(a0 - x0) < h * 2):
                d = b0 - y1
                if below is None or d < below[0]:
                    below = (d, val)
            elif abs((b0 + b1) / 2 - (y0 + y1) / 2) < h * 0.6 and a0 >= x1 - 5:
                d = a0 - x1
                if right is None or d < right[0]:
                    right = (d, val)
        found = below or right
        if found:
            return re.sub(r"\s+", " ", found[1]).strip()
    return ""

def find_identity(texts, items=None):
    full = " ".join(texts)
    nik = ""
    m = NIK_LABEL_RE.search(full) or NIK_ANY_RE.search(full)
    if m:
        nik = m.group(1)
    nama = find_name_by_layout(items) if items else ""
    m = None if nama else NAMA_RE.search(full)
    if m:
        words = []
        for w in re.sub(r"\s+", " ", m.group(1)).strip().split(" "):
            if w.strip(".").upper() in NAMA_STOP:
                break
            words.append(w)
        nama = " ".join(words).strip()
    return nik, nama

COPY_APLIKASI_PREFIX = "siakterpusat-client"
COPY_BLOKIR = {"explorer.exe", "searchhost.exe", "startmenuexperiencehost.exe", "shellexperiencehost.exe",
               "snippingtool.exe", "screenclippinghost.exe", "applicationframehost.exe"}
DESKTOP_CLASSES = {"progman", "workerw", "shell_traywnd", "shell_secondarytraywnd"}

def copy_allowed(proc, win_class="", extra=()):
    proc = (proc or "").lower()
    if (win_class or "").lower() in DESKTOP_CLASSES or proc in COPY_BLOKIR:
        return False
    if proc.startswith(COPY_APLIKASI_PREFIX) and proc.endswith(".exe"):
        return True
    return proc in {str(x).lower() for x in (extra or [])}

PAGE_LABELS = {"nik", "nama", "nama lengkap", "tempat/tgl lahir", "tempat tgl lahir", "jenis kelamin",
               "email", "alamat", "agama", "status pendaftaran", "link aktivasi", "kode aktivasi",
               "kode aktivasi/ pin", "kode aktivasi/pin"}
NIK_LABELS = {"nik", "no nik", "no. nik", "nomor nik"}
NAMA_LABELS = {"nama", "nama lengkap", "nama lgkp", "nama pemohon"}

def _norm(c):
    return re.sub(r"[\s_]+", " ", str(c or "").lower()).strip()

def _label_value(line):
    if "\t" in line:
        parts = [p.strip() for p in line.split("\t") if p.strip()]
        return (parts[0], parts[1]) if len(parts) > 1 else ((parts[0] if parts else ""), "")
    m = re.match(r"^([^:]{1,40}?)\s*:\s*(.*)$", line)
    if m:
        return m.group(1).strip(), m.group(2).strip()
    return line.strip(), ""

def _nik_in(text):
    d = re.search(r"(?<!\d)(\d{16})(?!\d)", str(text or "").replace(" ", ""))
    return d.group(1) if d else ""

def _nama_ok(v):
    v = re.sub(r"\s+", " ", str(v or "")).strip().lstrip(":").strip()
    return v if v and NAMA_VALID_RE.fullmatch(v) and v.lower().rstrip(":") not in PAGE_LABELS else ""

def _parse_tabel(lines):
    for i, ln in enumerate(lines):
        cells = [_norm(c) for c in ln.split("\t")]
        ci = next((k for k, c in enumerate(cells) if c in NIK_LABELS), None)
        cn = next((k for k, c in enumerate(cells) if c in NAMA_LABELS), None)
        if ci is None or cn is None or ci == cn:
            continue
        hasil, jumlah = ("", ""), 0
        for row in lines[i + 1:]:
            rc = row.split("\t")
            if len(rc) <= max(ci, cn):
                continue
            nik = _nik_in(rc[ci])
            if nik:
                jumlah += 1
                if not hasil[0]:
                    hasil = (nik, _nama_ok(rc[cn]))
        if hasil[0]:
            return hasil
    return "", ""

def parse_page_text(text):
    lines = [ln.strip() for ln in str(text or "").replace("\r", "").split("\n") if ln.strip()]
    nik, nama = _parse_tabel(lines)
    for i, ln in enumerate(lines):
        label, value = _label_value(ln)
        lab = _norm(label)
        nxt = lines[i + 1] if i + 1 < len(lines) else ""
        if not nik and lab in NIK_LABELS:
            nik = _nik_in(value) or _nik_in(nxt)
        if not nama and lab in NAMA_LABELS:
            nama = _nama_ok(value) or _nama_ok(nxt)
    pin = find_pin([re.sub(r"\s+", " ", ln) for ln in lines])
    return nik, nama, pin or ""

ISSUED_RE = re.compile(r"(?i)dikeluarkan\s+pada\s*:?\s*(\d{1,2}[-/]\d{1,2}[-/]\d{4}\s+\d{1,2}:\d{2}(?::\d{2})?)")

def parse_issued(text):
    m = ISSUED_RE.search(re.sub(r"\s+", " ", str(text or "")))
    return m.group(1) if m else ""

def local_ip():
    for target in (("10.255.255.255", 1), ("8.8.8.8", 80)):
        try:
            sk = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sk.settimeout(1)
            sk.connect(target)
            ip = sk.getsockname()[0]
            sk.close()
            if ip and not ip.startswith("127."):
                return ip
        except Exception:
            pass
    try:
        return socket.gethostbyname(socket.gethostname())
    except Exception:
        return ""

SHEET_URL_BAWAAN = "https://script.google.com/macros/s/AKfycbwC57eyj9AUXQdqEDbxbuv_6wRHPGDXPa9jkUwFRD9G1TJfqRnqLykUYwMcZIINuXwNmQ/exec"
TOKEN_BAWAAN = "GANTI-DENGAN-TOKEN-RAHASIA"

DEFAULT_CFG = {
    "sheet_url": "",
    "token": "",
    "keterangan": "",
    "captcha_selector": "img.captchaImage",
    "ingat_keterangan": False,
    "copy_proses_tambahan": [],
    "scan_tanggal": "",
    "scan_jumlah": 0,
    "auto_captcha": False,
    "captcha_min_agree": 2,
    "captcha_charset": "alnum",   # "alnum" | "digits" | "letters"
    "captcha_case": "",           # "" | "upper" | "lower"
    "captcha_len": 0,             # 0 = bebas; isi 4/5/6 bila panjang CAPTCHA tetap
}

def _load_raw_config():
    cfg = dict(DEFAULT_CFG)
    try:
        if os.path.exists(CONFIG_FILE):
            with open(CONFIG_FILE, encoding="utf-8") as f:
                saved = json.load(f)
            cfg.update(saved)
            cfg.pop("browser_path", None)
            cfg.pop("copy_proses", None)
            if any(k not in saved for k in DEFAULT_CFG):
                with open(CONFIG_FILE, "w", encoding="utf-8") as f:
                    json.dump(cfg, f, indent=2, ensure_ascii=False)
        else:
            with open(CONFIG_FILE, "w", encoding="utf-8") as f:
                json.dump(cfg, f, indent=2, ensure_ascii=False)
    except Exception:
        log(traceback.format_exc())
    return cfg

def load_config():
    cfg = _load_raw_config()
    if not str(cfg.get("sheet_url") or "").strip():
        cfg["sheet_url"] = SHEET_URL_BAWAAN
    if not str(cfg.get("token") or "").strip():
        cfg["token"] = TOKEN_BAWAAN
    return cfg

def save_config_value(key, value):
    try:
        cfg = _load_raw_config()
        cfg[key] = value
        with open(CONFIG_FILE, "w", encoding="utf-8") as f:
            json.dump(cfg, f, indent=2, ensure_ascii=False)
    except Exception:
        log(traceback.format_exc())

def save_config_values(**kv):
    try:
        cfg = _load_raw_config()
        cfg.update(kv)
        with open(CONFIG_FILE, "w", encoding="utf-8") as f:
            json.dump(cfg, f, indent=2, ensure_ascii=False)
    except Exception:
        log(traceback.format_exc())

def post_sheet(cfg, payload):
    body = dict(payload, token=cfg.get("token", ""))
    req = urllib.request.Request(
        cfg["sheet_url"],
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=25) as r:
        return json.loads(r.read().decode("utf-8"))

# ---------------------------------------------------------------- keyboard (SendInput)
user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32

user32.GetForegroundWindow.restype = wintypes.HWND
user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
kernel32.OpenProcess.restype = wintypes.HANDLE
kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
kernel32.QueryFullProcessImageNameW.argtypes = [
    wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)
]

INPUT_KEYBOARD = 1
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004
VK_RETURN = 0x0D

class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD), ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_void_p),
    ]

class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_void_p),
    ]

class _INPUT_UNION(ctypes.Union):
    _fields_ = [("ki", KEYBDINPUT), ("mi", MOUSEINPUT)]

class INPUT(ctypes.Structure):
    _anonymous_ = ("u",)
    _fields_ = [("type", wintypes.DWORD), ("u", _INPUT_UNION)]

def _send(*inputs):
    arr = (INPUT * len(inputs))(*inputs)
    user32.SendInput(len(inputs), arr, ctypes.sizeof(INPUT))

def _key(vk=0, scan=0, flags=0):
    return INPUT(type=INPUT_KEYBOARD, ki=KEYBDINPUT(vk, scan, flags, 0, None))

def type_text(text, delay=0.05):
    for ch in text:
        code = ord(ch)
        _send(_key(0, code, KEYEVENTF_UNICODE), _key(0, code, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP))
        time.sleep(delay)

VK_CONTROL, VK_SHIFT, VK_MENU, VK_LWIN, VK_RWIN = 0x11, 0x10, 0x12, 0x5B, 0x5C

def wait_modifiers_released(timeout=2.0):
    end = time.time() + timeout
    while time.time() < end:
        if not any(user32.GetAsyncKeyState(k) & 0x8000 for k in (VK_CONTROL, VK_SHIFT, VK_MENU, VK_LWIN, VK_RWIN)):
            return True
        time.sleep(0.03)
    return False

def send_combo(mod_vk, key_vk):
    _send(_key(mod_vk), _key(key_vk), _key(key_vk, 0, KEYEVENTF_KEYUP), _key(mod_vk, 0, KEYEVENTF_KEYUP))

def press_enter():
    _send(_key(VK_RETURN), _key(VK_RETURN, 0, KEYEVENTF_KEYUP))

user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]

def foreground_class():
    try:
        buf = ctypes.create_unicode_buffer(256)
        user32.GetClassNameW(user32.GetForegroundWindow(), buf, 256)
        return buf.value.lower()
    except Exception:
        return ""

def foreground_process():
    try:
        hwnd = user32.GetForegroundWindow()
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        h = kernel32.OpenProcess(0x1000, False, pid.value)
        if not h:
            return ""
        buf = ctypes.create_unicode_buffer(520)
        size = wintypes.DWORD(520)
        ok = kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size))
        kernel32.CloseHandle(h)
        return os.path.basename(buf.value).lower() if ok else ""
    except Exception:
        return ""

def is_browser_foreground():
    return foreground_process() in BROWSERS

# ---------------------------------------------------------------- browser terkontrol (CDP)
try:
    import websocket
except Exception:
    websocket = None

CDP_PORT = 9222
PROFILE_DIR = os.path.join(BASE_DIR, "browser_profile")
PIN_SELECTOR = "#PIN"
CAPTCHA_SELECTOR = "#CAPTCHA, input#captcha, input[name*='captcha' i], input[id*='captcha' i], textarea[name*='captcha' i], input[name*='verify' i], input[id*='verify' i]"
DEFAULT_CAPTCHA_IMG = "img.captchaImage"

CAPTCHA_FIND_JS = r"""
(function(sel, inputSel){
  var input = inputSel ? document.querySelector(inputSel) : document.querySelector("#CAPTCHA, input#captcha, input[name*='captcha' i], input[id*='captcha' i], textarea[name*='captcha' i], input[name*='verify' i], input[id*='verify' i]"); if(!input) return null;
  var img = null;
  if (sel) img = document.querySelector(sel);
  function big(e){var r=e.getBoundingClientRect(); return r.width>=40 && r.height>=14;}
  if(!img){
    var cands = Array.prototype.slice.call(document.querySelectorAll('img,canvas,svg')).filter(big);
    img = cands.filter(function(e){
      return /captcha/i.test((e.id||'')+' '+(e.getAttribute('class')||'')+' '+(e.getAttribute('src')||'')+' '+(e.getAttribute('alt')||''));
    })[0];
    if(!img){
      var ir=input.getBoundingClientRect(), best=null, bd=1e9;
      cands.forEach(function(e){
        var r=e.getBoundingClientRect();
        if(r.width < r.height*1.5) return;
        var d=Math.abs(r.top-ir.top)+Math.abs(r.left-ir.left)*0.5;
        if(d<bd){bd=d;best=e;}
      });
      if(best && bd<400) img=best;
    }
  }
  if(!img) return null;
  if(img.tagName==='IMG' && (!img.complete || img.naturalWidth===0)) return 'loading';
  img.scrollIntoView({block:'center'});
  var r=img.getBoundingClientRect();
  return {x:r.left+window.pageXOffset, y:r.top+window.pageYOffset, w:r.width, h:r.height};
})(__SEL__)
"""

CAPTCHA_DATA_JS = r"""
(function(sel){
  var docs = [{d: document, x: 0, y: 0}];
  Array.prototype.forEach.call(document.querySelectorAll('iframe'), function(f){
    try{ if(f.contentDocument){ var fr=f.getBoundingClientRect(); docs.push({d: f.contentDocument, x: fr.left, y: fr.top}); } }catch(e){}
  });
  var img = null, ox = 0, oy = 0;
  docs.forEach(function(o){
    if(img) return;
    var list = [];
    try{ list = o.d.querySelectorAll(sel); }catch(e){}
    for(var i=0;i<list.length;i++){
      var r = list[i].getBoundingClientRect();
      if(r.width>0 && r.height>0){ img = list[i]; ox = o.x; oy = o.y; break; }
    }
  });
  if(!img) return null;
  try{ img.scrollIntoView({block:'center'}); }catch(e){}
  if(img.tagName==='IMG' && !img.complete) return 'loading';
  var r = img.getBoundingClientRect();
  var out = {src: img.currentSrc || img.src || '', data: '',
             x: r.left + ox + window.pageXOffset, y: r.top + oy + window.pageYOffset, w: r.width, h: r.height};
  try{
    var w = img.naturalWidth || img.width, h = img.naturalHeight || img.height;
    if(w>0 && h>0){
      var c = document.createElement('canvas'); c.width = w; c.height = h;
      c.getContext('2d').drawImage(img, 0, 0, w, h);
      out.data = c.toDataURL('image/png');
    }
  }catch(e){ out.data = ''; }
  return out;
})(__SEL__)
"""

CAPTCHA_DIAG_JS = r"""
(function(sel){
  var o = {url: location.href.slice(0, 90), ready: document.readyState, match: 0, visible: 0,
           iframes: document.querySelectorAll('iframe').length, imgs: []};
  try{
    var l = document.querySelectorAll(sel); o.match = l.length;
    Array.prototype.forEach.call(l, function(e){ var r=e.getBoundingClientRect(); if(r.width>0&&r.height>0) o.visible++; });
  }catch(e){ o.match = -1; }
  Array.prototype.slice.call(document.images).slice(0, 10).forEach(function(i){
    var r = i.getBoundingClientRect();
    o.imgs.push((i.id?'#'+i.id:'') + (i.className?'.'+String(i.className).split(' ').join('.'):'') + ' ' +
      Math.round(r.width)+'x'+Math.round(r.height) + ' complete='+i.complete + ' natural='+i.naturalWidth +
      ' src=' + (i.getAttribute('src')||'').slice(0, 70));
  });
  return o;
})(__SEL__)
"""

def captcha_src(cdp, sel):
    return cdp.js("(function(s){var i=document.querySelector(s);return i?(i.currentSrc||i.src||''):''})(%s)"
                  % json.dumps(sel)) or ""

def _shot_png(cdp, box):
    shot = cdp.call("Page.captureScreenshot", format="png", clip={
        "x": box["x"], "y": box["y"], "width": box["w"], "height": box["h"], "scale": 1})
    return base64.b64decode(shot["data"])

def grab_captcha(cdp, sel, tries=25):
    for i in range(tries):
        r = cdp.js(CAPTCHA_DATA_JS.replace("__SEL__", json.dumps(sel)))
        if isinstance(r, dict):
            data = r.get("data") or ""
            if data.startswith("data:image"):
                return base64.b64decode(data.split(",", 1)[1]), r.get("src", "")
            if r.get("w", 0) > 0 and r.get("h", 0) > 0:
                time.sleep(0.3)
                return _shot_png(cdp, r), r.get("src", "")
        elif r is None and i >= 8:
            box = cdp.js(CAPTCHA_FIND_JS.replace("__SEL__", json.dumps("") + ", " + json.dumps(CAPTCHA_SELECTOR)))
            if isinstance(box, dict):
                time.sleep(0.3)
                return _shot_png(cdp, box), ""
        time.sleep(0.6)
    return None, ""

CHROMIUM_EXES = {"chrome.exe", "msedge.exe", "brave.exe", "vivaldi.exe", "chromium.exe", "opera.exe", "browser.exe"}

def default_browser_exe():
    try:
        import winreg
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\Shell\Associations\UrlAssociations\https\UserChoice",
        ) as k:
            prog_id = winreg.QueryValueEx(k, "ProgId")[0]
        with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, prog_id + r"\shell\open\command") as k:
            cmd = winreg.QueryValueEx(k, "")[0]
        m = re.match(r'\s*"([^"]+)"', cmd) or re.match(r"\s*(\S+)", cmd)
        return os.path.expandvars(m.group(1)) if m else ""
    except Exception:
        return ""

def find_browser(cfg=None):
    exe = default_browser_exe()
    if exe and os.path.basename(exe).lower() in CHROMIUM_EXES and os.path.exists(exe):
        return exe
    log(f"Browser default bukan Chromium / tak terdeteksi: dibuka biasa.")
    return ""

def cdp_targets():
    with urllib.request.urlopen(f"http://127.0.0.1:{CDP_PORT}/json", timeout=2) as r:
        return [t for t in json.loads(r.read().decode("utf-8")) if t.get("type") == "page"]

def launch_controlled_browser(url, cfg):
    exe = find_browser(cfg)
    if not exe:
        return None
    try:
        old = {t["id"] for t in cdp_targets()}
    except Exception:
        old = set()
    try:
        os.makedirs(PROFILE_DIR, exist_ok=True)
        subprocess.Popen([
            exe, f"--remote-debugging-port={CDP_PORT}", "--remote-allow-origins=*",
            f"--user-data-dir={PROFILE_DIR}", "--no-first-run",
            "--no-default-browser-check", url,
        ])
        return old
    except Exception:
        log(traceback.format_exc())
        return None

class CDP:
    def __init__(self, ws_url):
        self.ws = websocket.create_connection(ws_url, timeout=30, suppress_origin=True)
        self.n = 0

    def call(self, method, **params):
        self.n += 1
        self.ws.send(json.dumps({"id": self.n, "method": method, "params": params}))
        while True:
            msg = json.loads(self.ws.recv())
            if msg.get("id") == self.n:
                if "error" in msg:
                    raise RuntimeError(f"{method}: {msg['error']}")
                return msg.get("result", {})

    def js(self, expr):
        r = self.call("Runtime.evaluate", expression=expr, returnByValue=True, awaitPromise=True)
        return r.get("result", {}).get("value")

    def wait_js(self, expr, timeout):
        end = time.time() + timeout
        while time.time() < end:
            try:
                if self.js(expr):
                    return True
            except Exception:
                pass
            time.sleep(0.5)
        return False

    def type_into(self, selector, text):
        ok = self.js(
            "(function(){var e=document.querySelector(%s); if(!e) return false;"
            "e.scrollIntoView({block:'center'}); e.focus(); if(e.select) e.select(); return true;})()"
            % json.dumps(selector)
        )
        if not ok:
            raise RuntimeError("elemen tidak ditemukan: " + selector)
        self.call("Input.insertText", text=text)

    def press_enter(self):
        for t in ("keyDown", "keyUp"):
            self.call("Input.dispatchKeyEvent", type=t, key="Enter", code="Enter",
                      windowsVirtualKeyCode=13, nativeVirtualKeyCode=13,
                      text="\r" if t == "keyDown" else "")

    def close(self):
        try:
            self.ws.close()
        except Exception:
            pass

def save_captcha_image(png_bytes):
    try:
        with open(os.path.join(BASE_DIR, "captcha_last.png"), "wb") as f:
            f.write(png_bytes)
    except Exception:
        pass

def short_err(e):
    msg = f"{type(e).__name__}: {e}"
    return msg.replace("\n", " ")[:80]

# ---------------------------------------------------------------- tampilan
BG = "#f4f4f5"
BTN = "#e4e4e7"
BTN_HOVER = "#d4d4d8"
FG = "#18181b"
FG_DIM = "#71717a"
FONT_SMALL = ("Segoe UI", 8)
FONT_BTN = ("Segoe UI", 9)
FONT_PIN = ("Consolas", 12, "bold")
STATUS_MAX = 34

class Tooltip:
    def __init__(self, widget, text):
        self.widget, self.text, self.tip = widget, text, None
        widget.bind("<Enter>", self.show, add="+")
        widget.bind("<Leave>", self.hide, add="+")
        widget.bind("<ButtonPress>", self.hide, add="+")

    def show(self, _e=None):
        text = self.text() if callable(self.text) else self.text
        if self.tip or not text:
            return
        x = self.widget.winfo_rootx()
        y = self.widget.winfo_rooty() - 26
        self.tip = tk.Toplevel(self.widget)
        self.tip.wm_overrideredirect(True)
        self.tip.attributes("-topmost", True)
        self.tip.wm_geometry(f"+{x}+{y}")
        tk.Label(self.tip, text=text, bg="#27272a", fg="#ffffff", font=FONT_SMALL, padx=6, pady=2).pack()

    def hide(self, _e=None):
        if self.tip:
            self.tip.destroy()
            self.tip = None

# ---------------------------------------------------------------- aplikasi
class App:
    def __init__(self):
        self.lock = single_instance()
        self.paused = False
        self.last_hash = None
        self.pin = None
        self.msgs = queue.Queue()

        self.root = tk.Tk()
        self.root.title("QR Opener")
        try:
            self.root.attributes("-toolwindow", True)
        except tk.TclError:
            pass
        self.root.resizable(False, False)
        self.root.configure(bg=BG)
        self.root.protocol("WM_DELETE_WINDOW", self.quit)

        self.auto_type = tk.BooleanVar(value=True)
        self.press_enter_var = tk.BooleanVar(value=False)
        self.allow_unlabeled = tk.BooleanVar(value=False)
        self.save_sheet = tk.BooleanVar(value=True)
        self.copy_var = tk.BooleanVar(value=True)
        _cfg0 = load_config()

        self.scan_gen = 0
        self.recent = []
        self.claimed_tabs = set()
        self.pin_tip = "PIN untuk QR terakhir"
        self._busy = False
        self.cdp_var = tk.BooleanVar(value=True)

        self.ket_var = tk.StringVar(value=str(_cfg0.get("keterangan", "")) if _cfg0.get("ingat_keterangan") else "")
        _hari = datetime.now(WIB).strftime("%Y-%m-%d")
        self.scan_var = tk.StringVar(
            value="Scan: %d" % (int(_cfg0.get("scan_jumlah") or 0) if _cfg0.get("scan_tanggal") == _hari else 0))
        self.action_btns = []
        self.hidden = False
        self.tray = None
        self.topmost_var = tk.BooleanVar(value=True)
        self.rescan_var = tk.BooleanVar(value=True)
        self.delay_var = tk.IntVar(value=DEFAULT_DELAY_SEC)
        self.opts_visible = False
        self.full_status = ""
        self.auto_captcha_var = tk.BooleanVar(value=bool(_cfg0.get("auto_captcha")))

        top = tk.Frame(self.root, bg=BG)
        top.pack(fill="x", padx=8, pady=(6, 2))
        self.status = tk.StringVar(value="Memantau clipboard")
        self.status_lbl = tk.Label(top, textvariable=self.status, bg=BG, fg=FG_DIM,
                                   font=FONT_SMALL, anchor="w", width=28)
        self.status_lbl.pack(side="left")
        Tooltip(self.status_lbl, lambda: self.full_status)
        self.pin_var = tk.StringVar(value="------")
        self.cap_var = tk.StringVar(value="-----")
        self.cap_tip = "Jawaban CAPTCHA yang dimasukkan (otomatis/manual)"
        cap_lbl = tk.Label(top, textvariable=self.cap_var, bg=BG, fg="#be185d", font=FONT_PIN)
        cap_lbl.pack(side="right", padx=(6, 0))
        Tooltip(cap_lbl, lambda: self.cap_tip)
        pin_lbl = tk.Label(top, textvariable=self.pin_var, bg=BG, fg=FG, font=FONT_PIN)
        pin_lbl.pack(side="right")
        Tooltip(pin_lbl, lambda: self.pin_tip)

        krow = tk.Frame(self.root, bg=BG)
        krow.pack(fill="x", padx=8, pady=(0, 2))
        tk.Label(krow, text="Ket", bg=BG, fg=FG_DIM, font=FONT_SMALL).pack(side="left")
        self.ket_entry = tk.Entry(krow, textvariable=self.ket_var, font=FONT_SMALL, relief="flat",
                                  bg="#ffffff", fg=FG, highlightthickness=1,
                                  highlightbackground=BTN, highlightcolor="#a1a1aa")
        self.ket_entry.pack(side="left", fill="x", expand=True, padx=(4, 0), ipady=2)
        scan_lbl = tk.Label(krow, textvariable=self.scan_var, bg=BG, fg=FG_DIM, font=FONT_SMALL)
        scan_lbl.pack(side="right", padx=(8, 0))
        self.ket_entry.bind("<FocusOut>", lambda e: self.save_ket(), add="+")
        self.ket_entry.bind("<Return>", lambda e: (self.save_ket(), self.root.focus_set()), add="+")
        self.ket_var.trace_add("write", lambda *a: self.update_ket_state())

        bar = tk.Frame(self.root, bg=BG)
        bar.pack(fill="x", padx=6, pady=(2, 6))

        def mk(text, cmd, tip, action=True):
            b = tk.Button(bar, text=text, command=cmd, bg=BTN, fg=FG,
                          activebackground=BTN_HOVER, activeforeground=FG,
                          relief="flat", bd=0, padx=7, pady=2, font=FONT_BTN, cursor="hand2")
            b.pack(side="left", padx=1)
            b.bind("<Enter>", lambda e: b["state"] == "normal" and b.config(bg=BTN_HOVER), add="+")
            b.bind("<Leave>", lambda e: b.config(bg=BTN), add="+")
            Tooltip(b, tip)
            if action:
                self.action_btns.append(b)
            return b

        mk("Layar", self.scan_screen, "Scan QR di seluruh layar (Ctrl+Alt+Q)")
        mk("Clip", self.scan_clipboard, "Scan gambar di clipboard")
        mk("Cari", self.find_pin_now, "Cari PIN di layar (OCR)")
        mk("Ketik", self.type_pin_now, "Ketik PIN ke jendela aktif (3 detik)")
        self.pause_btn = mk("Jeda", self.toggle_pause, "Jeda / lanjutkan pantau clipboard")
        mk("\u2699", self.toggle_options, "Opsi", action=False)
        mk("\u2212", self.toggle_hide, "Sembunyikan (Ctrl+Alt+H)", action=False)
        mk("\u2715", self.quit, "Keluar", action=False)

        self.opts_frame = tk.Frame(self.root, bg=BG)

        def chk(text, var, cmd=None):
            c = tk.Checkbutton(self.opts_frame, text=text, variable=var, bg=BG, fg=FG,
                           activebackground=BG, selectcolor="#ffffff", font=FONT_SMALL,
                           anchor="w", bd=0, highlightthickness=0)
            if cmd: c.config(command=cmd)
            c.pack(fill="x")

        chk("Ketik PIN otomatis di browser", self.auto_type)
        chk("Tekan Enter setelah PIN", self.press_enter_var)
        chk("Terima 6 digit tanpa label PIN", self.allow_unlabeled)
        chk("Simpan ke Spreadsheet", self.save_sheet)
        chk("Salin teks SIAK dulu (Ctrl+A, Ctrl+C)", self.copy_var)
        chk("Isi form + captcha (browser terkontrol)", self.cdp_var)
        chk("Baca CAPTCHA otomatis (OCR, tanpa API)", self.auto_captcha_var,
            cmd=lambda: save_config_value("auto_captcha", self.auto_captcha_var.get()))

        tk.Frame(self.opts_frame, height=1, bg=BTN).pack(fill="x", pady=2)

        tk.Label(self.opts_frame, text="Jika auto-captcha mati/gagal, dialog muncul untuk isi manual.",
                 bg=BG, fg=FG_DIM, font=FONT_SMALL, anchor="w").pack(fill="x", pady=(2, 4))
        tk.Button(self.opts_frame, text="Update program", command=self.run_update, bg=BTN, fg=FG,
                  activebackground=BTN_HOVER, relief="flat", bd=0, font=FONT_SMALL,
                  cursor="hand2").pack(fill="x", pady=(0, 2))

        row = tk.Frame(self.opts_frame, bg=BG)
        row.pack(fill="x", pady=(2, 0))
        tk.Label(row, text="Jeda sebelum ketik (detik)", bg=BG, fg=FG,
                 font=FONT_SMALL).pack(side="left")
        tk.Spinbox(row, from_=1, to=30, width=3, textvariable=self.delay_var,
                   font=FONT_SMALL).pack(side="left", padx=4)

        self.apply_topmost()
        self.root.update_idletasks()
        w, h = self.root.winfo_reqwidth(), self.root.winfo_reqheight()
        sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        self.root.geometry(f"+{max(0, sw - w - 24)}+{max(0, sh - h - 90)}")

        load_config()
        log("Program mulai.")
        threading.Thread(target=self._preload_ocr, daemon=True).start()
        threading.Thread(target=self._hotkey_loop, daemon=True).start()
        self.root.after(POLL_MS, self.poll)
        self.update_ket_state()
        self.root.after(300, self.ket_entry.focus_force)
        self._start_tray()

    def say(self, text, gen=None):
        self.msgs.put(("status", (text, gen)))

    def set_pin(self, pin, tip="", gen=None):
        self.msgs.put(("pin", (pin, tip, gen)))

    def set_cap(self, code, tip="", gen=None):
        self.msgs.put(("cap", (code, tip, gen)))

    def _drain(self):
        try:
            while True:
                kind, val = self.msgs.get_nowait()
                if kind in ("status", "pin", "cap", "captcha") and val[-1] is not None and val[-1] != self.scan_gen:
                    if kind == "captcha":
                        val[2].set()
                    continue
                if kind == "status":
                    self.show_status(val[0])
                elif kind == "pin":
                    self.pin = val[0]
                    self.pin_var.set(val[0])
                    self.pin_tip = val[1] or "PIN dari pencarian manual"
                elif kind == "cap":
                    self.cap_var.set(val[0])
                    self.cap_tip = val[1]
                elif kind == "captcha":
                    initial = val[4] if len(val) > 4 else ""
                    self._show_captcha_prompt(val[0], val[3], val[1], val[2], initial)
                elif kind == "hotkey":
                    self.scan_screen()
                elif kind == "toggle":
                    self.toggle_hide()
                elif kind == "update":
                    self.run_update()
                elif kind == "quit":
                    self.quit()
        except queue.Empty:
            pass

    def _hotkey_loop(self):
        try:
            if not user32.RegisterHotKey(None, 1, 0x0001 | 0x0002, 0x51):
                log("Hotkey Ctrl+Alt+Q gagal didaftarkan.")
                return
            user32.RegisterHotKey(None, 2, 0x0001 | 0x0002, 0x48)
            msg = wintypes.MSG()
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) != 0:
                if msg.message == 0x0312:
                    self.msgs.put(("hotkey" if msg.wParam == 1 else "toggle", None))
        except Exception:
            log(traceback.format_exc())

    def _preload_ocr(self):
        try:
            get_ocr()
            log("OCR siap.")
        except Exception:
            log("OCR tidak tersedia:\n" + traceback.format_exc())
            self.say("OCR belum terpasang (QR tetap jalan).")

    def save_ket(self):
        save_config_value("keterangan", self.ket_var.get().strip())

    def ket_ok(self):
        return bool(self.ket_var.get().strip())

    def update_ket_state(self):
        ok = self.ket_ok()
        for b in self.action_btns:
            b.config(state="normal" if ok else "disabled", cursor="hand2" if ok else "arrow")
        self.ket_entry.config(highlightbackground=BTN if ok else "#f87171",
                              highlightcolor="#a1a1aa" if ok else "#ef4444")
        if not ok:
            self.show_status("Isi Ket dulu")
        elif self.full_status.startswith("Isi Ket"):
            self.show_status("Memantau clipboard")

    def current(self, opts):
        return opts.get("gen") == self.scan_gen

    def say_g(self, opts, text):
        self.say(text, opts.get("gen"))

    def cap_g(self, opts, code, tip=""):
        self.set_cap(code, tip, opts.get("gen"))

    def request_captcha(self, png, opts, initial=""):
        result = {"code": None}
        done = threading.Event()
        self.msgs.put(("captcha", (png, result, done, opts.get("gen"), initial)))
        while not done.wait(0.1):
            pass
        return result["code"]

    def _show_captcha_prompt(self, png, gen, result, done, initial=""):
        if gen != self.scan_gen:
            done.set()
            return

        dlg = tk.Toplevel(self.root)
        dlg.title("Isi CAPTCHA")
        dlg.transient(self.root)
        dlg.attributes("-topmost", True)
        dlg.resizable(False, False)
        tk.Label(dlg, text="Ketik karakter yang terlihat pada gambar:", font=FONT_SMALL).pack(padx=12, pady=(10, 4))

        try:
            image = Image.open(BytesIO(png)).convert("RGB")
        except Exception:
            log("Gagal menampilkan gambar CAPTCHA:\n" + traceback.format_exc())
            done.set()
            dlg.destroy()
            self.say("Gambar CAPTCHA gagal ditampilkan.")
            return

        max_scale = min(6.0, 560 / image.width, 320 / image.height)
        scale = min(3.0, max_scale)
        resampling_modes = getattr(Image, "Resampling", Image)
        image_label = tk.Label(dlg)
        image_label.pack(padx=12, pady=4)

        def render_image():
            resampling = resampling_modes.NEAREST if scale >= 1 else resampling_modes.LANCZOS
            resized = image.resize((
                max(1, round(image.width * scale)),
                max(1, round(image.height * scale)),
            ), resampling)
            photo = ImageTk.PhotoImage(resized)
            image_label.configure(image=photo)
            image_label.image = photo
            zoom_label.config(text=f"{scale:.1f}x")

        zoom_row = tk.Frame(dlg)
        zoom_row.pack(pady=(0, 2))
        tk.Button(zoom_row, text="\u2212", width=3,
                  command=lambda: change_zoom(1 / 1.25)).pack(side="left", padx=2)
        zoom_label = tk.Label(zoom_row, font=FONT_SMALL, width=5)
        zoom_label.pack(side="left")
        tk.Button(zoom_row, text="+", width=3,
                  command=lambda: change_zoom(1.25)).pack(side="left", padx=2)
        tk.Button(zoom_row, text="1:1", command=lambda: set_zoom(1.0)).pack(side="left", padx=2)

        def set_zoom(value):
            nonlocal scale
            scale = min(max_scale, max(0.25, value))
            render_image()

        def change_zoom(factor):
            set_zoom(scale * factor)

        render_image()

        entry = tk.Entry(dlg, font=("Segoe UI", 12), justify="center")
        entry.pack(fill="x", padx=12, pady=4)
        if initial:
            entry.insert(0, initial)
            entry.select_range(0, "end")

        hint = tk.StringVar(
            value=("Saran OCR (bisa dibenahi). Tekan Enter untuk lanjut." if initial
                   else "Gunakan tombol +/\u2212 untuk memperbesar atau memperkecil gambar."))
        tk.Label(dlg, textvariable=hint, font=FONT_SMALL).pack(padx=12, pady=(0, 2))

        def finish(code=None):
            if done.is_set():
                return
            result["code"] = code
            done.set()
            if dlg.winfo_exists():
                dlg.destroy()

        def submit(_event=None):
            code = entry.get().strip()
            if code:
                finish(code)
            else:
                hint.set("Jawaban masih kosong. Ketik karakter CAPTCHA terlebih dahulu.")
                entry.focus_set()

        def check_scan():
            if done.is_set() or not dlg.winfo_exists():
                return
            if gen != self.scan_gen:
                finish()
                return
            dlg.after(200, check_scan)

        buttons = tk.Frame(dlg)
        buttons.pack(pady=(4, 10))
        tk.Button(buttons, text="Lanjut", command=submit).pack(side="left", padx=4)
        tk.Button(buttons, text="Batal", command=lambda: finish()).pack(side="left", padx=4)
        dlg.bind("<Return>", submit)
        dlg.bind("<Escape>", lambda _event: finish())
        dlg.protocol("WM_DELETE_WINDOW", lambda: finish())
        dlg.after(100, entry.focus_set)
        dlg.after(200, check_scan)
        dlg.grab_set()

    @staticmethod
    def qr_tail(url):
        return "..." + str(url).split("#")[0].rstrip("/")[-10:]

    def cek_basi(self, url, pin, nik, issued):
        if not pin:
            return ""
        now = time.time()
        for e in reversed(self.recent):
            if e["url"] == url or e["pin"] != pin or now - e["t"] > 86400:
                continue
            return "PIN sama dengan QR sebelumnya"
        return ""

    def copy_page_text(self):
        if not self.copy_var.get():
            return None
        proc, wcls = foreground_process(), foreground_class()
        if not copy_allowed(proc, wcls, load_config().get("copy_proses_tambahan")):
            log(f"Salin teks dilewati: aplikasi aktif '{proc or '?'}' bukan SIAKTerpusat-Client.")
            return None
        try:
            wait_modifiers_released()
            seq0 = user32.GetClipboardSequenceNumber()
            send_combo(VK_CONTROL, 0x41)
            time.sleep(0.2)
            send_combo(VK_CONTROL, 0x43)
            end = time.time() + 2.0
            while time.time() < end and user32.GetClipboardSequenceNumber() == seq0:
                time.sleep(0.05)
            if user32.GetClipboardSequenceNumber() == seq0:
                log("Salin teks: clipboard tidak berubah.")
                return None
            return self.root.clipboard_get()
        except Exception:
            log(traceback.format_exc())
            return None

    def bump_scan(self):
        cfg = load_config()
        hari = datetime.now(WIB).strftime("%Y-%m-%d")
        n = (int(cfg.get("scan_jumlah") or 0) + 1) if cfg.get("scan_tanggal") == hari else 1
        save_config_values(scan_tanggal=hari, scan_jumlah=n)
        self.scan_var.set(f"Scan: {n}")

    def run_update(self):
        bat = os.path.join(BASE_DIR, "update.bat")
        if not os.path.exists(bat):
            self.show_status("update.bat tak ada")
            return
        if not messagebox.askyesno("Update", "Program akan ditutup lalu diperbarui. Lanjutkan?", parent=self.root):
            return
        try:
            os.startfile(bat)
        except Exception:
            log(traceback.format_exc())
            self.show_status("Gagal membuka update.bat")
            return
        self.quit()

    def _restore(self):
        if not self.hidden:
            self.root.deiconify()
            self.apply_topmost()

    def toggle_hide(self):
        if self.hidden:
            self.hidden = False
            self.root.deiconify()
            self.apply_topmost()
        else:
            self.hidden = True
            self.root.withdraw()
            self.notify("QR Opener disembunyikan. Munculkan: Ctrl+Alt+H.")

    def notify(self, text):
        try:
            if self.tray is not None and self.hidden:
                self.tray.notify(text, "QR Opener")
        except Exception:
            pass

    def _start_tray(self):
        try:
            import pystray
        except Exception:
            log("pystray tidak terpasang: tanpa ikon tray.")
            return
        try:
            img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
            from PIL import ImageDraw
            d = ImageDraw.Draw(img)
            d.rounded_rectangle([2, 2, 61, 61], radius=14, fill=(255, 214, 231, 255), outline=(255, 120, 170, 255), width=3)
            for (x, y) in ((10, 10), (38, 10), (10, 38)):
                d.rectangle([x, y, x + 15, y + 15], fill=(74, 52, 98, 255))
                d.rectangle([x + 4, y + 4, x + 11, y + 11], fill=(255, 255, 255, 255))
            d.ellipse([34, 34, 54, 54], fill=(255, 226, 120, 255), outline=(255, 170, 60, 255))
            menu = pystray.Menu(
                pystray.MenuItem("Tampilkan / Sembunyikan", lambda: self.msgs.put(("toggle", None)), default=True),
                pystray.MenuItem("Scan Layar", lambda: self.msgs.put(("hotkey", None))),
                pystray.MenuItem("Update program", lambda: self.msgs.put(("update", None))),
                pystray.MenuItem("Keluar", lambda: self.msgs.put(("quit", None))),
            )
            self.tray = pystray.Icon("qr_opener", img, "QR Opener", menu)
            threading.Thread(target=self.tray.run, daemon=True).start()
        except Exception:
            log(traceback.format_exc())
            self.tray = None

    def apply_topmost(self):
        self.root.attributes("-topmost", bool(self.topmost_var.get()))

    def show_status(self, text):
        self.full_status = text
        self.status.set(text if len(text) <= STATUS_MAX else text[:STATUS_MAX - 1] + "\u2026")

    def set_status(self, text):
        self.show_status(text)
        self.root.update_idletasks()

    def toggle_options(self):
        if self.opts_visible:
            self.opts_frame.pack_forget()
        else:
            self.opts_frame.pack(fill="x", padx=10, pady=(0, 8))
        self.opts_visible = not self.opts_visible
        self.root.geometry("")
        self.root.update_idletasks()
        x, y = self.root.winfo_x(), self.root.winfo_y()
        h = self.root.winfo_reqheight()
        sh = self.root.winfo_screenheight()
        if y + h > sh - 50:
            self.root.geometry(f"+{x}+{max(0, sh - h - 50)}")

    def process_image(self, img, desktop=None, silent_if_none=False, decoded=None, page_text=None):
        texts = decoded if decoded is not None else decode_qr(img)
        if not texts:
            self.set_status("QR tak terbaca (tertutup?)")
            if not silent_if_none:
                log("QR tidak ditemukan.")
            return False
        self.set_status(f"QR ditemukan ({len(texts)})")

        urls, others = [], []
        for text in texts:
            log("QR terbaca" + (" (URL)" if URL_PATTERN.match(text) else " (teks)"))
            if URL_PATTERN.match(text):
                urls.append(text if text.lower().startswith("http") else "https://" + text)
            else:
                others.append(text)

        if urls:
            self._busy = True
            try:
                return self._proses_url(img, desktop, page_text, urls, others)
            finally:
                self._busy = False
        return self._tampilkan_teks(others)

    def _proses_url(self, img, desktop, page_text, urls, others):
        self.bump_scan()
        self.scan_gen += 1
        gen, qr_url = self.scan_gen, urls[0]
        self.pin = None
        self.pin_var.set("------")
        self.cap_var.set("-----")
        self.pin_tip = "PIN untuk QR " + self.qr_tail(qr_url)

        if page_text is None:
            page_text = self.copy_page_text()
        nik_t, nama_t, pin_t = parse_page_text(page_text) if page_text else ("", "", "")
        issued = parse_issued(page_text)
        basi = self.cek_basi(qr_url, pin_t, nik_t, issued)
        for _ in range(3):
            if not (basi and page_text):
                break
            self.set_status("PIN lama? menunggu data baru...")
            end = time.time() + 1.2
            while time.time() < end:
                self.root.update()
                time.sleep(0.05)
            again = self.copy_page_text()
            if again:
                page_text = again
                nik_t, nama_t, pin_t = parse_page_text(again)
                issued = parse_issued(again)
            basi = self.cek_basi(qr_url, pin_t, nik_t, issued)
        if basi:
            log(f"{basi}: data teks dianggap lama dan tidak dipakai.")
            self.set_status("PIN lama diabaikan (bukan milik QR ini)")
            nik_t = nama_t = pin_t = ""
        if page_text and not basi:
            ok = lambda v: "ok" if v else "-"
            self.set_status(f"Teks: NIK {ok(nik_t)}, Nama {ok(nama_t)}, PIN {ok(pin_t)}")
            log(f"Teks halaman disalin ({len(page_text)} karakter): NIK {ok(nik_t)}, Nama {ok(nama_t)}, PIN {ok(pin_t)}")

        if desktop is None and not basi and not (nik_t and nama_t and pin_t):
            try:
                desktop = ImageGrab.grab(all_screens=True)
            except Exception:
                log(traceback.format_exc())

        opts = dict(
            auto=self.auto_type.get(),
            enter=self.press_enter_var.get(),
            unlabeled=self.allow_unlabeled.get(),
            save=self.save_sheet.get(),
            cdp=bool(self.cdp_var.get() and websocket is not None),
            keterangan=self.ket_var.get().strip(),
            nik=nik_t, nama=nama_t, pin_teks=pin_t,
            gen=gen, qr_url=qr_url, issued=issued, basi=basi,
            t_start=datetime.now(WIB),
            delay=max(1, int(self.delay_var.get() or DEFAULT_DELAY_SEC)),
            auto_captcha=bool(self.auto_captcha_var.get()),
        )
        opened = time.time()
        cdp_old = launch_controlled_browser(urls[0], load_config()) if opts["cdp"] else None
        opts["cdp_old"] = cdp_old
        for u in (urls[1:] if cdp_old is not None else urls):
            webbrowser.open(u)
        threading.Thread(target=self.pin_worker, args=(desktop, img, opened, opts), daemon=True).start()
        return self._tampilkan_teks(others)

    def _tampilkan_teks(self, others):
        for text in others:
            self.root.clipboard_clear()
            self.root.clipboard_append(text)
            self.root.update()
            messagebox.showinfo("QR Code", f"Isi QR (sudah disalin ke clipboard):\n\n{text}", parent=self.root)
        return True

    def pin_worker(self, desktop, shot, opened, opts):
        try:
            nik, nama, pin = opts.get("nik", ""), opts.get("nama", ""), opts.get("pin_teks", "")
            if opts.get("basi"):
                nik = nama = pin = ""
            elif not (nik and nama and pin):
                self.say_g(opts, "Membaca teks layar (OCR)...")
                all_items, pin_o = [], None
                for im in (desktop, shot):
                    if im is None:
                        continue
                    items = ocr_items(im)
                    all_items.extend(items)
                    pin_o = find_pin([t for t, _ in items], opts["unlabeled"])
                    if pin_o or pin:
                        break
                nik_o, nama_o = find_identity([t for t, _ in all_items], all_items)
                nik, nama, pin = nik or nik_o, nama or nama_o, pin or (pin_o or "")
                basi = self.cek_basi(opts["qr_url"], pin, nik, opts.get("issued", ""))
                if basi:
                    log(f"{basi} (hasil OCR): tidak dipakai.")
                    opts["basi"] = basi
                    nik = nama = pin = ""

            parts = []
            if pin:
                self.recent.append({"url": opts["qr_url"], "pin": pin, "nik": nik,
                                    "issued": opts.get("issued", ""), "t": time.time()})
                del self.recent[:-50]
                self.set_pin(pin, "PIN untuk QR " + self.qr_tail(opts["qr_url"]), opts.get("gen"))
                log("PIN 6 digit ditemukan.")
                if opts.get("cdp_old") is not None:
                    parts.append(self._fill_form_cdp(pin, opts))
                else:
                    parts.append(self._type_when_ready(pin, opened, opts))
            elif opts.get("basi"):
                parts.append("PIN lama diabaikan")
            else:
                log("PIN tidak ditemukan.")
                parts.append("PIN tidak ditemukan")
            if opts["save"]:
                parts.append(self._save_row(opts["t_start"], nik, nama, pin, opts["keterangan"]))
            self.say_g(opts, " \u00b7 ".join(parts))
            self.notify(" \u00b7 ".join(parts))
        except Exception:
            log(traceback.format_exc())
            self.say_g(opts, "Gagal membaca PIN (cek qr_opener.log).")

    def _type_when_ready(self, pin, opened, opts):
        if not opts["auto"]:
            return "PIN terdeteksi"
        wait = opened + opts["delay"] - time.time()
        if wait > 0:
            time.sleep(wait)
        deadline = time.time() + 15
        while time.time() < deadline and self.current(opts) and not is_browser_foreground():
            time.sleep(0.4)
        if not self.current(opts):
            log("PIN tidak diketik: sudah ada scan yang lebih baru.")
            return "dibatalkan (ada scan baru)"
        if not is_browser_foreground():
            log("PIN tidak diketik: browser tidak di depan.")
            return "browser tidak aktif"
        type_text(pin)
        if opts["enter"]:
            time.sleep(0.2)
            press_enter()
        log("PIN diketik ke browser.")
        return "PIN diketik"

    def _fill_form_cdp(self, pin, opts):
        if not opts["auto"]:
            return "PIN terdeteksi"
        cfg = load_config()
        old = opts.get("cdp_old") or set()
        cdp = None
        try:
            target, end = None, time.time() + 25
            base = str(opts.get("qr_url") or "").split("#")[0]
            while target is None and time.time() < end and self.current(opts):
                try:
                    tabs = [t for t in cdp_targets() if t["id"] not in self.claimed_tabs]
                    fresh = [t for t in tabs if t["id"] not in old]
                    match = [t for t in tabs if base and t.get("url", "").split("#")[0] == base]
                    pick = [t for t in match if t in fresh] or match or fresh
                    target = pick[0] if pick else None
                except Exception:
                    pass
                if target is None:
                    time.sleep(0.5)
            if not self.current(opts):
                return "dibatalkan (ada scan baru)"
            if target is None:
                return "browser kontrol tak terhubung"
            self.claimed_tabs.add(target["id"])
            cdp = CDP(target["webSocketDebuggerUrl"])
            try:
                cdp.call("Page.bringToFront")
            except Exception:
                pass

            self.say_g(opts, "Menunggu form aktivasi...")
            if not cdp.wait_js(f"!!document.querySelector({json.dumps(PIN_SELECTOR)})", 45):
                return "kolom PIN tak ditemukan"
            has_captcha = cdp.wait_js(f"!!document.querySelector({json.dumps(CAPTCHA_SELECTOR)})", 3)
            sel = cfg.get("captcha_selector") or DEFAULT_CAPTCHA_IMG

            png, src = (None, "")
            if has_captcha:
                self.say_g(opts, "Mengambil gambar captcha...")
                png, src = grab_captcha(cdp, sel)
                if png:
                    save_captcha_image(png)
                    log(f"Gambar captcha diambil ({len(png)} byte) -> captcha_last.png")

            if not self.current(opts):
                return "dibatalkan (ada scan baru)"
            cdp.type_into(PIN_SELECTOR, pin)
            log("PIN diisi lewat browser terkontrol.")

            if not has_captcha:
                return "PIN terisi (tak ada captcha)"
            if not png:
                summary = self.captcha_diagnose(cdp, sel)
                return "PIN terisi, captcha tak ketemu (" + summary + ")"

            auto_captcha = bool(opts.get("auto_captcha"))
            min_agree = int(cfg.get("captcha_min_agree", 2) or 2)
            min_len = int(cfg.get("captcha_len") or 0) or 4

            code = None
            used_auto = False
            while self.current(opts):
                code = None
                used_auto = False

                if auto_captcha:
                    self.say_g(opts, "Membaca CAPTCHA otomatis (OCR)...")
                    auto_code, agree = auto_read_captcha(png, cfg)

                    if auto_code and agree >= min_agree and len(auto_code) >= min_len:
                        code = auto_code
                        used_auto = True
                        log(f"CAPTCHA auto-submit: {auto_code} ({agree} kandidat sepakat)")
                    elif auto_code:
                        self.say_g(opts, f"Auto: '{auto_code}' — konfirmasi/benahi")
                        code = self.request_captcha(png, opts, initial=auto_code)
                    else:
                        self.say_g(opts, "Auto-baca gagal, isi manual...")
                        code = self.request_captcha(png, opts)
                else:
                    self.say_g(opts, "Silakan isi CAPTCHA...")
                    code = self.request_captcha(png, opts)

                if not code:
                    return "PIN terisi, captcha dibatalkan"

                now_src = captcha_src(cdp, sel)
                if not src or not now_src or now_src == src:
                    break

                self.say_g(opts, "Captcha berganti, ambil ulang...")
                png, src = grab_captcha(cdp, sel)
                if not png:
                    return "PIN terisi, gambar captcha tak ketemu"
                save_captcha_image(png)

            if not self.current(opts):
                return "PIN terisi, captcha dibatalkan (ada scan baru)"
            if not code:
                return "PIN terisi, captcha kosong"

            self.cap_g(opts, code, "CAPTCHA " + ("otomatis" if used_auto else "manual"))
            log(f"Jawaban CAPTCHA ({'otomatis' if used_auto else 'manual'}): {code}")

            cdp.type_into(CAPTCHA_SELECTOR, code)
            log("Captcha diisi.")
            if opts["enter"]:
                time.sleep(0.2)
                cdp.press_enter()
            return "PIN + captcha terisi"
        except Exception:
            log(traceback.format_exc())
            return "gagal isi form (cek log)"
        finally:
            if cdp:
                cdp.close()

    def captcha_diagnose(self, cdp, sel):
        info = {}
        try:
            info = cdp.js(CAPTCHA_DIAG_JS.replace("__SEL__", json.dumps(sel))) or {}
        except Exception as e:
            info = {"error": short_err(e)}
        try:
            shot = cdp.call("Page.captureScreenshot", format="png")
            with open(os.path.join(BASE_DIR, "halaman_debug.png"), "wb") as f:
                f.write(base64.b64decode(shot["data"]))
        except Exception:
            pass
        lines = [f"selector: {sel}", f"waktu: {time.strftime('%Y-%m-%d %H:%M:%S')}"]
        for k in ("url", "ready", "match", "visible", "iframes", "error"):
            if k in info:
                lines.append(f"{k}: {info[k]}")
        lines.append("gambar di halaman:")
        lines += ["  " + x for x in (info.get("imgs") or ["(tidak ada)"])]
        try:
            with open(os.path.join(BASE_DIR, "diagnosa_captcha.txt"), "w", encoding="utf-8") as f:
                f.write("\n".join(lines) + "\n")
        except Exception:
            pass
        log("Diagnosa captcha: " + " | ".join(lines))
        return f"cocok={info.get('match', '?')}, img={len(info.get('imgs') or [])}, lihat diagnosa_captcha.txt"

    def _save_row(self, t_start, nik, nama, pin, keterangan=""):
        try:
            cfg = load_config()
            if not cfg.get("sheet_url"):
                return "URL sheet belum diisi"
            if not (pin or nik):
                return "tak ada data, tidak disimpan"
            t_end = datetime.now(WIB)
            res = post_sheet(cfg, {
                "tanggal": t_start.strftime("%Y-%m-%d"),
                "jam_mulai": t_start.strftime("%H:%M:%S"),
                "jam_selesai": t_end.strftime("%H:%M:%S"),
                "nik": nik,
                "nama": nama,
                "pin": pin or "",
                "ip": local_ip(),
                "keterangan": keterangan,
            })
            if res.get("ok"):
                if res.get("updated"):
                    log(f"Baris spreadsheet diperbarui (no {res.get('no')}, scan ke-{res.get('scan')}).")
                    return f"diperbarui #{res.get('no', '?')} (scan ke-{res.get('scan', '?')})"
                log(f"Tersimpan ke spreadsheet (no {res.get('no')}).")
                return f"tersimpan #{res.get('no', '?')}"
            log("Spreadsheet menolak: " + str(res.get("error")))
            return "gagal simpan: " + str(res.get("error", ""))
        except Exception:
            log(traceback.format_exc())
            return "gagal simpan"

    def scan_screen(self):
        if not self.ket_ok():
            self.show_status("Isi Ket dulu")
            return
        self.root.withdraw()
        self.root.after(350, self._do_scan_screen)

    def _do_scan_screen(self):
        try:
            img = ImageGrab.grab(all_screens=True)
        except Exception:
            log(traceback.format_exc())
            img = None
        decoded = page_text = None
        if img is not None:
            decoded = decode_qr(img)
            if any(URL_PATTERN.match(t) for t in decoded):
                page_text = self.copy_page_text()
        self._restore()
        if img is not None:
            self.set_status("Memindai layar...")
            self.process_image(img, desktop=img, decoded=decoded, page_text=page_text)

    def scan_clipboard(self):
        clip = ImageGrab.grabclipboard()
        if isinstance(clip, Image.Image):
            self.last_hash = hashlib.md5(clip.tobytes()).hexdigest()
            self.process_image(clip)
        else:
            self.set_status("Clipboard tidak berisi gambar.")

    def find_pin_now(self):
        if not self.ket_ok():
            self.show_status("Isi Ket dulu")
            return
        self.root.withdraw()
        self.root.after(350, self._do_find_pin)

    def _do_find_pin(self):
        try:
            img = ImageGrab.grab(all_screens=True)
        except Exception:
            log(traceback.format_exc())
            img = None
        self._restore()
        if img is None:
            return
        unlabeled = self.allow_unlabeled.get()

        def work():
            try:
                self.say("Membaca teks layar (OCR)...")
                pin = find_pin(ocr_texts(img), unlabeled)
                if pin:
                    self.set_pin(pin)
                    self.say("PIN ditemukan.")
                else:
                    self.say("PIN tidak ditemukan di layar.")
            except Exception:
                log(traceback.format_exc())
                self.say("Gagal OCR (cek qr_opener.log).")

        threading.Thread(target=work, daemon=True).start()

    def type_pin_now(self):
        if not self.pin:
            self.set_status("Belum ada PIN. Klik 'Cari PIN di Layar'.")
            return
        pin = self.pin
        enter = self.press_enter_var.get()
        self.set_status("Klik kolom PIN... mengetik dalam 3 detik")

        def work():
            time.sleep(3)
            type_text(pin)
            if enter:
                time.sleep(0.2)
                press_enter()
            self.say("PIN sudah diketik.")

        threading.Thread(target=work, daemon=True).start()

    def toggle_pause(self):
        self.paused = not self.paused
        if self.paused:
            self.pause_btn.config(text="Lanjut")
            self.set_status("Pemantauan dijeda.")
        else:
            self.pause_btn.config(text="Jeda")
            self.set_status("Memantau clipboard")

    def poll(self):
        try:
            self._drain()
            if self.topmost_var.get():
                self.root.attributes("-topmost", True)
            if not self.paused and self.ket_ok() and not self._busy:
                clip = ImageGrab.grabclipboard()
                if isinstance(clip, Image.Image):
                    h = hashlib.md5(clip.tobytes()).hexdigest()
                    if h != self.last_hash:
                        self.last_hash = h
                        found = self.process_image(clip, silent_if_none=True)
                        if not found and self.rescan_var.get():
                            self.scan_screen()
        except Exception:
            log(traceback.format_exc())
        self.root.after(POLL_MS, self.poll)

    def quit(self):
        log("Program keluar.")
        self.save_ket()
        try:
            if self.tray is not None:
                self.tray.stop()
        except Exception:
            pass
        try:
            self.root.destroy()
        finally:
            os._exit(0)

    def run(self):
        self.root.mainloop()

if __name__ == "__main__":
    try:
        App().run()
    except SystemExit:
        raise
    except Exception:
        log(traceback.format_exc())
        try:
            ctypes.windll.user32.MessageBoxW(0, "QR Opener gagal dimulai.\n\nDetail ada di qr_opener.log", "QR Opener", 0x10)
        except Exception:
            pass
