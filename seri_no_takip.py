import os
import re
import csv
import shutil
import sqlite3
import datetime
import zipfile
import xml.etree.ElementTree as ET
import tkinter as tk
from tkinter import ttk, messagebox, filedialog

# Windows Yüksek Çözünürlük (Per-Monitor DPI) Ayarı
try:
    import ctypes
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except Exception:
    try:
        import ctypes
        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass

# Opsiyonel Kütüphaneler (Görsel ve Sürükle-Bırak)
try:
    from PIL import Image, ImageTk, ImageGrab
    HAS_PIL = True
except ImportError:
    ImageGrab = None
    HAS_PIL = False

try:
    from tkinterdnd2 import DND_FILES, TkinterDnD
    HAS_DND = True
except ImportError:
    HAS_DND = False

# Taşınabilir Dosya Dizinleri
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE_DIR, "data")
os.makedirs(DATA_DIR, exist_ok=True)

DB_FILE = os.path.join(DATA_DIR, "serial_master.db")
BACKUP_DIR = os.path.join(DATA_DIR, "backups")
IMAGE_DIR = os.path.join(DATA_DIR, "product_images")
os.makedirs(IMAGE_DIR, exist_ok=True)

ALPHABET_POOL = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"

VERSION_DESCRIPTIONS = {
    "1.0": "Temel Donanım Mimarisi / İlk Seri Üretim",
    "1.1": "Mekanik ve Gövde İyileştirmesi",
    "1.2": "Elektronik Revizyonu ve Güncellenmiş Kart",
    "2.0": "Yeni Nesil Modüler Konfigürasyon"
}

SUPPORTED_IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif")


def format_part_with_code(part_name, part_code):
    clean_name = (part_name or "").strip()
    clean_code = (part_code or "").strip()
    if not clean_code or clean_code == "-":
        return clean_name or "-"
    if f"[{clean_code}]" in clean_name:
        return clean_name
    return f"{clean_name} [{clean_code}]" if clean_name else f"[{clean_code}]"


def strip_trailing_code(display_name, part_code):
    txt = (display_name or "").strip()
    code = (part_code or "").strip()
    if code and code != "-" and txt.endswith(f"[{code}]"):
        txt = txt[:-(len(code) + 2)].strip()
    return txt


def increment_serial_string(sn_str, step=1):
    if not sn_str:
        return ""
    m = re.search(r"(\d+)$", sn_str.strip())
    if not m:
        return sn_str.strip()
    num_str = m.group(1)
    new_num = str(int(num_str) + step).zfill(len(num_str))
    return sn_str[:m.start(1)] + new_num


class SerialEngine:
    @staticmethod
    def advance_alpha_counter(letter_char, num_val, digits=2, steps=0):
        digits = max(1, min(6, int(digits)))
        max_num = (10 ** digits) - 1
        l_char = (letter_char or "A").strip().upper()
        if l_char not in ALPHABET_POOL:
            l_char = "A"
        l_idx = ALPHABET_POOL.index(l_char)

        safe_num = max(1, min(max_num, int(num_val)))
        global_idx = (l_idx * max_num) + (safe_num - 1) + int(steps)
        if global_idx < 0:
            global_idx = 0

        new_l_idx = (global_idx // max_num) % len(ALPHABET_POOL)
        new_num = (global_idx % max_num) + 1
        new_letter = ALPHABET_POOL[new_l_idx]
        formatted = f"{new_letter}{str(new_num).zfill(digits)}"
        return new_letter, new_num, formatted

    @staticmethod
    def format_id_value(prefix_or_pattern, counter_val, digits=2, use_alpha=False, alpha_letter="A", alpha_steps=0, dir_sign=1):
        digits = max(1, min(6, int(digits)))
        raw_tpl = (prefix_or_pattern or "").strip()
        step_delta = int(alpha_steps) * (1 if dir_sign >= 0 else -1)

        if use_alpha:
            _, new_n, alpha_part = SerialEngine.advance_alpha_counter(
                alpha_letter, counter_val, digits=digits, steps=step_delta
            )
            num_token_val = new_n
        else:
            val = max(0, int(counter_val))
            alpha_part = str(val).zfill(digits)
            num_token_val = val

        has_token = bool(re.search(r"\[(HARF_SAYAC|SAYAC):\d+\]|\[YIL\]|\[YIL4\]|\[AY\]", raw_tpl))
        if has_token:
            now = datetime.datetime.now()
            res = raw_tpl.replace("[YIL]", now.strftime("%y"))
            res = res.replace("[YIL4]", now.strftime("%Y"))
            res = res.replace("[AY]", now.strftime("%m"))

            def repl_alpha(m):
                d = max(1, min(6, int(m.group(1))))
                _, _, fmt = SerialEngine.advance_alpha_counter(alpha_letter, counter_val, digits=d, steps=step_delta)
                return fmt

            def repl_num(m):
                d = max(1, min(6, int(m.group(1))))
                if use_alpha:
                    return str(num_token_val).zfill(d)
                return str(max(0, int(counter_val))).zfill(d)

            res = re.sub(r"\[HARF_SAYAC:(\d+)\]", repl_alpha, res)
            res = re.sub(r"\[SAYAC:(\d+)\]", repl_num, res)
            return res

        return f"{raw_tpl}{alpha_part}"

    @staticmethod
    def parse_pattern(pattern, counter_val, parent_sn="", device_id="", version="", alpha_letter="A", alpha_steps=0):
        now = datetime.datetime.now()
        res = (pattern or "").replace("[YIL]", now.strftime("%y"))
        res = res.replace("[YIL4]", now.strftime("%Y"))
        res = res.replace("[AY]", now.strftime("%m"))
        res = res.replace("[ANA_SN]", parent_sn or "")
        res = res.replace("[VER]", str(version or ""))

        dev_str = str(device_id) if device_id and device_id != "-" else ""
        res = res.replace("[HAB_ID]", dev_str)

        def replace_alpha_counter(match):
            digits = int(match.group(1))
            _, _, formatted = SerialEngine.advance_alpha_counter(
                alpha_letter, counter_val, digits=digits, steps=alpha_steps
            )
            return formatted

        res = re.sub(r"\[HARF_SAYAC:(\d+)\]", replace_alpha_counter, res)

        def replace_counter(match):
            digits = int(match.group(1))
            return str(counter_val).zfill(digits)

        return re.sub(r"\[SAYAC:(\d+)\]", replace_counter, res)


class Database:
    def __init__(self, db_path=DB_FILE):
        self.db_path = db_path
        self.init_db()
        self.auto_backup()

    def get_connection(self):
        return sqlite3.connect(self.db_path)

    def init_db(self):
        with self.get_connection() as conn:
            cursor = conn.cursor()

            cursor.execute("""
                CREATE TABLE IF NOT EXISTS id_pools (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    pool_code TEXT UNIQUE,
                    name TEXT,
                    pattern TEXT,
                    counter INTEGER,
                    direction TEXT DEFAULT 'Artan (+)',
                    min_val INTEGER DEFAULT 1,
                    max_val INTEGER DEFAULT 99999,
                    alloc_mode TEXT DEFAULT 'Düz Sıralı',
                    block_stride INTEGER DEFAULT 10,
                    digits INTEGER DEFAULT 2,
                    use_alpha INTEGER DEFAULT 1,
                    alpha_letter TEXT DEFAULT 'A'
                )
            """)

            cursor.execute("""
                CREATE TABLE IF NOT EXISTS products (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    code TEXT UNIQUE,
                    name TEXT,
                    pattern TEXT,
                    counter INTEGER,
                    id_pool_code TEXT DEFAULT 'YOK',
                    active_version TEXT DEFAULT '',
                    alpha_letter TEXT DEFAULT 'A',
                    image_path TEXT DEFAULT ''
                )
            """)

            cursor.execute("""
                CREATE TABLE IF NOT EXISTS sub_components (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    product_code TEXT,
                    name TEXT,
                    part_code TEXT DEFAULT '-',
                    pattern TEXT,
                    counter INTEGER,
                    qty_per_set INTEGER DEFAULT 1,
                    alpha_letter TEXT DEFAULT 'A',
                    FOREIGN KEY(product_code) REFERENCES products(code) ON DELETE CASCADE
                )
            """)

            cursor.execute("""
                CREATE TABLE IF NOT EXISTS master_log (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    created_at TEXT,
                    work_order TEXT,
                    operator TEXT,
                    level TEXT,
                    version TEXT DEFAULT '',
                    product_code TEXT DEFAULT '-',
                    part_name TEXT,
                    serial_no TEXT UNIQUE,
                    parent_sn TEXT,
                    device_id TEXT DEFAULT '-',
                    notes TEXT DEFAULT ''
                )
            """)

            cursor.execute("""
                CREATE TABLE IF NOT EXISTS deleted_log (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    deleted_at TEXT,
                    operator TEXT,
                    delete_mode TEXT,
                    created_at TEXT,
                    work_order TEXT,
                    level TEXT,
                    version TEXT,
                    product_code TEXT,
                    part_name TEXT,
                    serial_no TEXT,
                    parent_sn TEXT,
                    device_id TEXT,
                    notes TEXT
                )
            """)

            cursor.execute("SELECT COUNT(*) FROM id_pools")
            if cursor.fetchone()[0] == 0:
                default_pools = [
                    ("ID_POOL_MAIN", "Ana Cihaz ID Havuzu", "CAN-[YIL]-", 1, "Artan (+)", 1, 99999, "Düz Sıralı", 1, 3, 0, "A"),
                ]
                for p_code, p_name, p_pat, p_cnt, p_dir, p_min, p_max, p_mod, p_str, p_dig, p_ua, p_al in default_pools:
                    cursor.execute("""
                        INSERT INTO id_pools (pool_code, name, pattern, counter, direction, min_val, max_val, alloc_mode, block_stride, digits, use_alpha, alpha_letter)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """, (p_code, p_name, p_pat, p_cnt, p_dir, p_min, p_max, p_mod, p_str, p_dig, p_ua, p_al))

            cursor.execute("SELECT COUNT(*) FROM products")
            if cursor.fetchone()[0] == 0:
                defaults = [
                    ("SYS_CTRL", "Endüstriyel Kontrol Seti", "SYS[VER]-A[SAYAC:3]-M", 1, "YOK", "", "A", "", [
                        ("Ana Mekanik Gövde", "CHASSIS", "SYS-ARM-C-[HARF_SAYAC:2]", 1, 1, "A"),
                        ("Operatör Arayüz Paneli", "HMI", "SYS-ARM-HMI-[SAYAC:3]", 1, 1, "A"),
                        ("Yedek Güç Ünitesi", "UPS", "SYS-ARM-UPS-[SAYAC:3]", 1, 1, "A"),
                        ("Kablo Yönetim Modülü", "CAB", "SYS-ARM-CAB-[SAYAC:3]", 1, 1, "A")
                    ]),
                    ("GATEWAY", "Modüler Endüstriyel Ağ Geçidi", "IND-GW-[YIL].[SAYAC:4]", 1, "YOK", "", "A", "", [
                        ("Ana İşlemci Kartı", "PCB-MCU", "[ANA_SN]-MCU[SAYAC:2]", 1, 1, "A"),
                        ("Güç ve Dağıtım Kartı", "PCB-PWR", "PCB-PWR-[SAYAC:3]", 1, 2, "A")
                    ])
                ]
                for p_code, p_name, p_pattern, p_cnt, p_pool, p_ver, p_alpha, p_img, subs in defaults:
                    cursor.execute(
                        "INSERT INTO products (code, name, pattern, counter, id_pool_code, active_version, alpha_letter, image_path) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                        (p_code, p_name, p_pattern, p_cnt, p_pool, p_ver, p_alpha, p_img)
                    )
                    for s_name, s_pcode, s_pattern, s_cnt, s_qty, s_alpha in subs:
                        cursor.execute(
                            "INSERT INTO sub_components (product_code, name, part_code, pattern, counter, qty_per_set, alpha_letter) VALUES (?, ?, ?, ?, ?, ?, ?)",
                            (p_code, s_name, s_pcode, s_pattern, s_cnt, s_qty, s_alpha)
                        )
            conn.commit()

    def auto_backup(self, tag=None):
        if not os.path.exists(self.db_path):
            return
        os.makedirs(BACKUP_DIR, exist_ok=True)
        stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        dest = os.path.join(BACKUP_DIR, f"serial_master_{tag or 'auto'}_{stamp}.db")
        try:
            shutil.copy2(self.db_path, dest)
        except Exception:
            pass

    def get_id_pools(self):
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                SELECT pool_code, name, pattern, counter, direction, min_val, max_val,
                       alloc_mode, block_stride, COALESCE(digits, 2), COALESCE(use_alpha, 0), COALESCE(alpha_letter, 'A')
                FROM id_pools ORDER BY id ASC
            """)
            return cursor.fetchall()

    def get_id_pool(self, pool_code):
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                SELECT pool_code, name, pattern, counter, direction, min_val, max_val,
                       alloc_mode, block_stride, COALESCE(digits, 2), COALESCE(use_alpha, 0), COALESCE(alpha_letter, 'A')
                FROM id_pools WHERE pool_code = ?
            """, (pool_code,))
            return cursor.fetchone()

    def update_id_pool(self, pool_code, name, pattern, counter, direction, alloc_mode, block_stride, digits, use_alpha, alpha_letter):
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                UPDATE id_pools
                SET name = ?, pattern = ?, counter = ?, direction = ?, alloc_mode = ?,
                    block_stride = ?, digits = ?, use_alpha = ?, alpha_letter = ?
                WHERE pool_code = ?
            """, (name, pattern, counter, direction, alloc_mode, block_stride, digits, use_alpha, alpha_letter, pool_code))
            conn.commit()

    def add_id_pool(self, pool_code, name, pattern, counter, direction, alloc_mode, block_stride, digits=2, use_alpha=0, alpha_letter="A"):
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                INSERT INTO id_pools (pool_code, name, pattern, counter, direction, min_val, max_val, alloc_mode, block_stride, digits, use_alpha, alpha_letter)
                VALUES (?, ?, ?, ?, ?, 1, 99999, ?, ?, ?, ?, ?)
            """, (pool_code, name, pattern, counter, direction, alloc_mode, block_stride, digits, use_alpha, alpha_letter))
            conn.commit()

    def delete_id_pool(self, pool_code):
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("DELETE FROM id_pools WHERE pool_code = ?", (pool_code,))
            cursor.execute("UPDATE products SET id_pool_code = 'YOK' WHERE id_pool_code = ?", (pool_code,))
            conn.commit()

    def get_products(self):
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                SELECT code, name, pattern, counter, id_pool_code, active_version,
                       COALESCE(alpha_letter, 'A'), COALESCE(image_path, '')
                FROM products ORDER BY id ASC
            """)
            return cursor.fetchall()

    def get_product(self, code):
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                SELECT code, name, pattern, counter, id_pool_code, active_version,
                       COALESCE(alpha_letter, 'A'), COALESCE(image_path, '')
                FROM products WHERE code = ?
            """, (code,))
            return cursor.fetchone()

    def update_product_details(self, old_code, new_code, new_name, pattern, counter, id_pool_code, active_version, alpha_letter="A"):
        clean_old = (old_code or "").strip()
        clean_new = (new_code or clean_old).strip().upper()
        clean_name = (new_name or clean_new).strip()

        with self.get_connection() as conn:
            cursor = conn.cursor()
            if clean_new != clean_old:
                cursor.execute("SELECT COUNT(*) FROM products WHERE code = ?", (clean_new,))
                if cursor.fetchone()[0] > 0:
                    raise sqlite3.IntegrityError(f"'{clean_new}' ürün kodu zaten mevcut.")

            cursor.execute("""
                UPDATE products
                SET code = ?, name = ?, pattern = ?, counter = ?, id_pool_code = ?, active_version = ?, alpha_letter = ?
                WHERE code = ?
            """, (clean_new, clean_name, pattern, counter, id_pool_code, active_version, alpha_letter, clean_old))

            if clean_new != clean_old:
                cursor.execute("UPDATE sub_components SET product_code = ? WHERE product_code = ?", (clean_new, clean_old))

            conn.commit()
        self.auto_backup()
        return clean_new

    def update_product_image(self, code, image_path):
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("UPDATE products SET image_path = ? WHERE code = ?", (image_path or "", code))
            conn.commit()

    def get_subs(self, product_code):
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                SELECT id, name, part_code, pattern, counter, qty_per_set, COALESCE(alpha_letter, 'A')
                FROM sub_components WHERE product_code = ? ORDER BY id ASC
            """, (product_code,))
            return cursor.fetchall()

    def update_sub_item(self, sub_id, name, part_code, pattern, counter, qty, alpha_letter="A"):
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                UPDATE sub_components SET name = ?, part_code = ?, pattern = ?, counter = ?, qty_per_set = ?, alpha_letter = ?
                WHERE id = ?
            """, (name, part_code, pattern, counter, qty, alpha_letter, sub_id))
            conn.commit()

    def add_sub(self, product_code, name, part_code="MOD", pattern="[ANA_SN]-PCB[SAYAC:2]", counter=1, qty=1, alpha_letter="A"):
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                INSERT INTO sub_components (product_code, name, part_code, pattern, counter, qty_per_set, alpha_letter)
                VALUES (?, ?, ?, ?, ?, ?, ?)
            """, (product_code, name, part_code, pattern, counter, qty, alpha_letter))
            conn.commit()

    def delete_sub(self, sub_id):
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("DELETE FROM sub_components WHERE id = ?", (sub_id,))
            conn.commit()

    def add_product(self, code, name, pattern, id_pool_code="YOK", active_version="", alpha_letter="A", image_path=""):
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                INSERT INTO products (code, name, pattern, counter, id_pool_code, active_version, alpha_letter, image_path)
                VALUES (?, ?, ?, 1, ?, ?, ?, ?)
            """, (code, name, pattern, id_pool_code, active_version, alpha_letter, image_path))
            conn.commit()

    def delete_product(self, code):
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("DELETE FROM products WHERE code = ?", (code,))
            cursor.execute("DELETE FROM sub_components WHERE product_code = ?", (code,))
            conn.commit()

    def check_serial_collision(self, serial_no):
        if not serial_no:
            return None
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT part_name, serial_no, work_order, created_at FROM master_log WHERE serial_no = ? LIMIT 1", (serial_no,))
            return cursor.fetchone()

    def check_device_id_collision(self, device_id):
        if not device_id or device_id == "-":
            return None
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT part_name, serial_no, work_order, created_at FROM master_log WHERE device_id = ? LIMIT 1", (device_id,))
            return cursor.fetchone()

    def insert_batch(self, batch_records, updated_p_code, new_p_counter, new_p_alpha, updated_subs, pool_code=None, new_pool_counter=None, new_pool_alpha=None):
        with self.get_connection() as conn:
            cursor = conn.cursor()
            for r in batch_records:
                cursor.execute("""
                    INSERT INTO master_log (created_at, work_order, operator, level, version, product_code, part_name, serial_no, parent_sn, device_id, notes)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """, (
                    r["created_at"], r["work_order"], r["operator"], r["level"],
                    r["version"], r["product_code"], r["part_name"], r["serial_no"],
                    r["parent_sn"], r["device_id"], r.get("notes", "")
                ))

            cursor.execute("UPDATE products SET counter = ?, alpha_letter = ? WHERE code = ?", (new_p_counter, new_p_alpha, updated_p_code))
            for s_id, s_cnt, s_alpha in updated_subs:
                cursor.execute("UPDATE sub_components SET counter = ?, alpha_letter = ? WHERE id = ?", (s_cnt, s_alpha, s_id))

            if pool_code and pool_code != "YOK" and new_pool_counter is not None:
                if new_pool_alpha is not None:
                    cursor.execute("UPDATE id_pools SET counter = ?, alpha_letter = ? WHERE pool_code = ?", (new_pool_counter, new_pool_alpha, pool_code))
                else:
                    cursor.execute("UPDATE id_pools SET counter = ? WHERE pool_code = ?", (new_pool_counter, pool_code))

            conn.commit()
        self.auto_backup()

    def insert_direct_legacy_records(self, records):
        inserted_count = 0
        with self.get_connection() as conn:
            cursor = conn.cursor()
            for r in records:
                try:
                    cursor.execute("""
                        INSERT OR IGNORE INTO master_log (created_at, work_order, operator, level, version, product_code, part_name, serial_no, parent_sn, device_id, notes)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """, (
                        r["created_at"], r["work_order"], r["operator"], r["level"],
                        r.get("version", ""), r["product_code"], r["part_name"],
                        r["serial_no"], r["parent_sn"], r["device_id"], r.get("notes", "")
                    ))
                    if cursor.rowcount > 0:
                        inserted_count += 1
                except Exception:
                    continue
            conn.commit()
        self.auto_backup()
        return inserted_count

    def update_master_record(self, old_serial_no, updated):
        clean_old = (old_serial_no or "").strip()
        clean_new_sn = (updated.get("serial_no") or "").strip()
        if not clean_new_sn:
            raise ValueError("Seri numarası boş bırakılamaz.")

        with self.get_connection() as conn:
            cursor = conn.cursor()
            if clean_new_sn != clean_old:
                cursor.execute("SELECT COUNT(*) FROM master_log WHERE serial_no = ?", (clean_new_sn,))
                if cursor.fetchone()[0] > 0:
                    raise sqlite3.IntegrityError(f"'{clean_new_sn}' seri numarası zaten kütükte kayıtlı.")

            cursor.execute("""
                UPDATE master_log
                SET created_at = ?, work_order = ?, level = ?, version = ?, product_code = ?,
                    part_name = ?, serial_no = ?, parent_sn = ?, device_id = ?, notes = ?
                WHERE serial_no = ?
            """, (
                updated.get("created_at", "").strip(),
                updated.get("work_order", "").strip(),
                updated.get("level", "").strip(),
                updated.get("version", "").strip(),
                updated.get("product_code", "-").strip() or "-",
                updated.get("part_name", "").strip(),
                clean_new_sn,
                updated.get("parent_sn", "-").strip() or "-",
                updated.get("device_id", "-").strip() or "-",
                updated.get("notes", "").strip(),
                clean_old
            ))

            if clean_new_sn != clean_old:
                cursor.execute("UPDATE master_log SET parent_sn = ? WHERE parent_sn = ?", (clean_new_sn, clean_old))

            conn.commit()
        self.auto_backup()

    def preview_deletion_impact(self, serial_list, cascade_children=False):
        target_set = {s.strip() for s in (serial_list or []) if s and s.strip() and s.strip() != "-"}
        if not target_set:
            return {"total": 0, "main_sets": 0, "sub_parts": 0, "serials": []}

        with self.get_connection() as conn:
            cursor = conn.cursor()
            all_to_delete = set(target_set)
            if cascade_children:
                placeholders = ",".join(["?"] * len(target_set))
                cursor.execute(f"""
                    SELECT serial_no FROM master_log
                    WHERE parent_sn IN ({placeholders}) AND parent_sn IS NOT NULL
                      AND TRIM(parent_sn) != '' AND TRIM(parent_sn) != '-'
                """, list(target_set))
                for (child_sn,) in cursor.fetchall():
                    if child_sn and child_sn.strip():
                        all_to_delete.add(child_sn.strip())

            if not all_to_delete:
                return {"total": 0, "main_sets": 0, "sub_parts": 0, "serials": []}

            placeholders_all = ",".join(["?"] * len(all_to_delete))
            cursor.execute(f"SELECT serial_no, level FROM master_log WHERE serial_no IN ({placeholders_all})", list(all_to_delete))
            rows = cursor.fetchall()
            main_cnt = sum(1 for _, lvl in rows if "Ana Set" in (lvl or ""))
            sub_cnt = len(rows) - main_cnt
            return {
                "total": len(rows),
                "main_sets": main_cnt,
                "sub_parts": sub_cnt,
                "serials": [sn for sn, _ in rows]
            }

    def delete_serials_with_policy(self, serial_list, cascade_children=False, operator="Admin", delete_mode="Tekli/Seçili"):
        if not serial_list:
            return 0

        deleted_now = datetime.datetime.now().strftime("%d.%m.%Y %H:%M:%S")
        target_set = {s.strip() for s in serial_list if s and s.strip() and s.strip() != "-"}
        if not target_set:
            return 0

        with self.get_connection() as conn:
            cursor = conn.cursor()
            all_to_delete = set(target_set)
            if cascade_children:
                placeholders = ",".join(["?"] * len(target_set))
                cursor.execute(f"""
                    SELECT serial_no FROM master_log
                    WHERE parent_sn IN ({placeholders}) AND parent_sn IS NOT NULL
                      AND TRIM(parent_sn) != '' AND TRIM(parent_sn) != '-'
                """, list(target_set))
                for (child_sn,) in cursor.fetchall():
                    if child_sn and child_sn.strip():
                        all_to_delete.add(child_sn.strip())

            if not all_to_delete:
                return 0

            placeholders_all = ",".join(["?"] * len(all_to_delete))
            cursor.execute(f"""
                SELECT created_at, work_order, level, version, product_code, part_name,
                       serial_no, parent_sn, device_id, COALESCE(notes, '')
                FROM master_log WHERE serial_no IN ({placeholders_all})
            """, list(all_to_delete))
            rows_to_archive = cursor.fetchall()

            if not rows_to_archive:
                return 0

            self.auto_backup(tag="presil")

            for r in rows_to_archive:
                cursor.execute("""
                    INSERT INTO deleted_log (
                        deleted_at, operator, delete_mode, created_at, work_order,
                        level, version, product_code, part_name, serial_no,
                        parent_sn, device_id, notes
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """, (deleted_now, operator, delete_mode, *r))

            cursor.execute(f"DELETE FROM master_log WHERE serial_no IN ({placeholders_all})", list(all_to_delete))
            deleted_total = cursor.rowcount

            if not cascade_children:
                placeholders_parents = ",".join(["?"] * len(target_set))
                cursor.execute(f"UPDATE master_log SET parent_sn = '-' WHERE parent_sn IN ({placeholders_parents})", list(target_set))

            conn.commit()

        self.auto_backup()
        return deleted_total

    def get_deleted_records(self, limit=200):
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                SELECT id, deleted_at, operator, delete_mode, created_at, work_order,
                       level, version, product_code, part_name, serial_no, parent_sn,
                       device_id, COALESCE(notes, '')
                FROM deleted_log ORDER BY id DESC LIMIT ?
            """, (int(limit),))
            return cursor.fetchall()

    def restore_deleted_serials(self, deleted_ids):
        if not deleted_ids:
            return 0
        restored = 0
        with self.get_connection() as conn:
            cursor = conn.cursor()
            placeholders = ",".join(["?"] * len(deleted_ids))
            cursor.execute(f"""
                SELECT created_at, work_order, level, version, product_code, part_name,
                       serial_no, parent_sn, device_id, COALESCE(notes, '')
                FROM deleted_log WHERE id IN ({placeholders})
            """, list(deleted_ids))
            rows = cursor.fetchall()
            for r in rows:
                cursor.execute("""
                    INSERT OR IGNORE INTO master_log (
                        created_at, work_order, operator, level, version,
                        product_code, part_name, serial_no, parent_sn, device_id, notes
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """, (r[0], r[1], "Admin (Geri Yüklendi)", r[2], r[3], r[4], r[5], r[6], r[7], r[8], r[9]))
                if cursor.rowcount > 0:
                    restored += 1
            conn.commit()
        if restored > 0:
            self.auto_backup()
        return restored

    def query_master_log(self, search_text="", level_filter="", version_filter=""):
        with self.get_connection() as conn:
            cursor = conn.cursor()
            query = "SELECT created_at, work_order, level, version, product_code, part_name, serial_no, parent_sn, device_id, COALESCE(notes, '') FROM master_log WHERE 1=1"
            params = []
            if search_text:
                q = f"%{search_text}%"
                query += " AND (serial_no LIKE ? OR product_code LIKE ? OR part_name LIKE ? OR version LIKE ? OR work_order LIKE ? OR parent_sn LIKE ? OR device_id LIKE ? OR notes LIKE ?)"
                params.extend([q, q, q, q, q, q, q, q])
            if level_filter and level_filter != "Tüm Seviyeler":
                query += " AND level LIKE ?"
                params.append(f"%{level_filter}%")
            if version_filter and version_filter != "Tüm Versiyonlar":
                query += " AND version = ?"
                params.append(version_filter)
            query += " ORDER BY id DESC"
            cursor.execute(query, params)
            return cursor.fetchall()

    def get_existing_versions(self):
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT DISTINCT version FROM master_log WHERE version IS NOT NULL AND version != '' ORDER BY version ASC")
            return [row[0] for row in cursor.fetchall()]

    def clear_master_log(self, operator="Admin"):
        deleted_now = datetime.datetime.now().strftime("%d.%m.%Y %H:%M:%S")
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT created_at, work_order, level, version, product_code, part_name, serial_no, parent_sn, device_id, COALESCE(notes, '') FROM master_log")
            all_rows = cursor.fetchall()
            if all_rows:
                self.auto_backup(tag="preclear")
            for r in all_rows:
                cursor.execute("""
                    INSERT INTO deleted_log (
                        deleted_at, operator, delete_mode, created_at, work_order,
                        level, version, product_code, part_name, serial_no,
                        parent_sn, device_id, notes
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """, (deleted_now, operator, "Tüm Kütüğü Temizle", *r))
            cursor.execute("DELETE FROM master_log")
            conn.commit()
        self.auto_backup()


class UniversalExcelReader:
    @staticmethod
    def read_all_sheets(filepath):
        ext = os.path.splitext(filepath)[1].lower()
        if ext in [".csv", ".tsv", ".txt"]:
            return UniversalExcelReader._read_csv_file(filepath)
        if ext in [".xlsx", ".xlsm"]:
            try:
                import openpyxl
                return UniversalExcelReader._read_with_openpyxl(filepath)
            except ImportError:
                pass
            try:
                return UniversalExcelReader._read_xlsx_native_xml(filepath)
            except Exception:
                return UniversalExcelReader._read_html_table(filepath)
        return UniversalExcelReader._read_html_table(filepath)

    @staticmethod
    def _read_with_openpyxl(filepath):
        import openpyxl
        wb = openpyxl.load_workbook(filepath, data_only=True)
        sheets_data = {}
        for sheetname in wb.sheetnames:
            ws = wb[sheetname]
            sheet_rows = []
            for row in ws.iter_rows(values_only=True):
                if any(c is not None and str(c).strip() != "" for c in row):
                    sheet_rows.append([str(c).strip() if c is not None else "" for c in row])
            if sheet_rows:
                sheets_data[sheetname] = sheet_rows
        return sheets_data

    @staticmethod
    def _read_xlsx_native_xml(filepath):
        sheets_data = {}
        with zipfile.ZipFile(filepath, "r") as z:
            shared_strings = []
            if "xl/sharedStrings.xml" in z.namelist():
                tree = ET.fromstring(z.read("xl/sharedStrings.xml"))
                for si in tree.findall(".//{*}si"):
                    parts = [t.text for t in si.findall(".//{*}t") if t.text]
                    shared_strings.append("".join(parts))

            wb_tree = ET.fromstring(z.read("xl/workbook.xml"))
            sheets_meta = []
            for sheet in wb_tree.findall(".//{*}sheet"):
                s_name = sheet.attrib.get("name", "Sayfa")
                r_id = sheet.attrib.get("{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id")
                sheets_meta.append((s_name, r_id))

            rel_map = {}
            if "xl/_rels/workbook.xml.rels" in z.namelist():
                rels_tree = ET.fromstring(z.read("xl/_rels/workbook.xml.rels"))
                for rel in rels_tree.findall(".//{*}Relationship"):
                    rel_map[rel.attrib.get("Id")] = rel.attrib.get("Target")

            for s_name, r_id in sheets_meta:
                target = rel_map.get(r_id, "")
                if not target:
                    continue
                if not target.startswith("xl/"):
                    target = "xl/" + target.lstrip("/")
                if target in z.namelist():
                    sheet_tree = ET.fromstring(z.read(target))
                    rows_list = []
                    for row_el in sheet_tree.findall(".//{*}row"):
                        row_cells = {}
                        max_idx = 0
                        for c_el in row_el.findall("{*}c"):
                            ref = c_el.attrib.get("r", "")
                            col_letters = "".join(filter(str.isalpha, ref))
                            col_idx = 0
                            for ch in col_letters:
                                col_idx = col_idx * 26 + (ord(ch.upper()) - ord("A") + 1)
                            col_idx -= 1
                            t_type = c_el.attrib.get("t")
                            v_el = c_el.find("{*}v")
                            val = ""
                            if t_type == "s" and v_el is not None and v_el.text:
                                s_idx = int(v_el.text)
                                if s_idx < len(shared_strings):
                                    val = shared_strings[s_idx]
                            elif t_type == "inlineStr":
                                t_el = c_el.find(".//{*}t")
                                val = t_el.text if (t_el is not None and t_el.text) else ""
                            elif v_el is not None and v_el.text:
                                val = v_el.text
                            row_cells[col_idx] = val.strip()
                            if col_idx > max_idx:
                                max_idx = col_idx
                        if row_cells:
                            row_vals = [row_cells.get(i, "") for i in range(max_idx + 1)]
                            if any(v != "" for v in row_vals):
                                rows_list.append(row_vals)
                    if rows_list:
                        sheets_data[s_name] = rows_list
        return sheets_data

    @staticmethod
    def _read_csv_file(filepath):
        encodings = ["utf-8-sig", "windows-1254", "iso-8859-9", "cp1254", "utf-8"]
        content = None
        for enc in encodings:
            try:
                with open(filepath, "r", encoding=enc) as f:
                    content = f.read()
                    break
            except UnicodeDecodeError:
                continue
        if content is None:
            raise ValueError("Dosya kodlaması okunamadı.")
        first_line = content.splitlines()[0] if content.splitlines() else ""
        delimiter = ";" if ";" in first_line else ("\t" if "\t" in first_line else ",")
        rows = []
        for row in csv.reader(content.splitlines(), delimiter=delimiter):
            if any(c.strip() != "" for c in row):
                rows.append([c.strip() for c in row])
        return {"CSV_Verisi": rows}

    @staticmethod
    def _read_html_table(filepath):
        encodings = ["utf-8-sig", "windows-1254", "iso-8859-9", "cp1254", "utf-8"]
        content = ""
        for enc in encodings:
            try:
                with open(filepath, "r", encoding=enc) as f:
                    content = f.read()
                    break
            except Exception:
                continue
        rows = []
        for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", content, re.IGNORECASE | re.DOTALL):
            tds = re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", tr, re.IGNORECASE | re.DOTALL)
            row = [re.sub(r"<[^>]+>", "", td).strip() for td in tds]
            if any(c != "" for c in row):
                rows.append(row)
        if rows:
            return {"Tablo_Verisi": rows}
        raise ValueError("Excel dosyası açılamadı.")

    @staticmethod
    def extract_version_and_code(sheet_name, title, sn_val):
        version = ""
        m_ver_sn = re.search(r'(?:V|VER|REV)?(\d+\.\d+)', sn_val, re.IGNORECASE)
        if m_ver_sn:
            version = m_ver_sn.group(1)
        else:
            m_ver_sh = re.search(r'(\d+\.\d+)', sheet_name)
            if m_ver_sh:
                version = m_ver_sh.group(1)

        p_code = "-"
        m_sub = re.search(r'-([A-Za-z]+)\d+', sn_val)
        if m_sub:
            p_code = m_sub.group(1).upper()
        else:
            matches = re.findall(r'\(([A-Za-z0-9\s\-]+)\)', title)
            blacklist = ['MODÜL', 'BİRİM', 'KART', 'GENEL', 'KONTROL']
            found = [m.strip().upper() for m in matches if m.strip().upper() not in blacklist and len(m.strip()) <= 6]
            if found:
                p_code = found[-1]
            else:
                m_dash = re.search(r'-([A-Za-z]+)', sn_val)
                if m_dash:
                    p_code = m_dash.group(1).upper()
        return version, p_code

    @staticmethod
    def parse_imported_patterns(sheets_data):
        all_records = []
        for sheet_name, rows in sheets_data.items():
            if len(rows) < 2:
                continue

            first_row_str = " ".join([str(c) for c in rows[0]])
            is_horizontal_set = ('SET' in first_row_str.upper() and 'BİRİM' in first_row_str.upper()) or ('MODEL' in sheet_name.upper())

            if is_horizontal_set:
                unit_blocks = []
                for col_idx, cell_val in enumerate(rows[0]):
                    txt = str(cell_val or '').strip()
                    if txt and ('SET' in txt.upper() or 'BİRİM' in txt.upper()):
                        sn_col = None
                        date_col = None
                        for check_col in range(col_idx, min(col_idx + 12, len(rows[1]) if len(rows) > 1 else 0)):
                            val_check = str(rows[1][check_col] if check_col < len(rows[1]) else '').strip()
                            if len(val_check) >= 4 and any(ch.isdigit() for ch in val_check):
                                sn_col = check_col
                                break
                        if sn_col is not None and sn_col + 1 < len(rows[1]):
                            date_col = sn_col + 1
                        unit_blocks.append({
                            'title': txt,
                            'sn_col': sn_col if sn_col is not None else col_idx,
                            'date_col': date_col if date_col is not None else col_idx + 1
                        })

                for r_idx in range(1, len(rows)):
                    row = rows[r_idx]
                    parent_sn = None
                    for b_idx, b in enumerate(unit_blocks):
                        sn_c = b['sn_col']
                        if sn_c >= len(row):
                            continue
                        sn_val = str(row[sn_c] or '').strip()
                        if not sn_val or len(sn_val) < 3:
                            continue
                        dt_val = str(row[b['date_col']] if b['date_col'] < len(row) else '').strip()
                        if not dt_val or dt_val.lower() in ['none', '-']:
                            dt_val = ""
                        elif " 00:00:00" in dt_val:
                            dt_val = dt_val.replace(" 00:00:00", "")
                        version_val, p_code = UniversalExcelReader.extract_version_and_code(sheet_name, b['title'], sn_val)
                        if b_idx == 0:
                            parent_sn = sn_val
                            all_records.append({
                                'created_at': dt_val, 'work_order': sheet_name, 'operator': 'Excel Aktarım',
                                'level': 'Ana Set (L0)', 'version': version_val, 'product_code': p_code,
                                'part_name': b['title'], 'serial_no': sn_val, 'parent_sn': '-', 'device_id': '-',
                                'notes': 'Aktarım'
                            })
                        else:
                            all_records.append({
                                'created_at': dt_val, 'work_order': sheet_name, 'operator': 'Excel Aktarım',
                                'level': 'Alt Parça (L1)', 'version': version_val, 'product_code': p_code,
                                'part_name': b['title'], 'serial_no': sn_val, 'parent_sn': parent_sn or '-', 'device_id': '-',
                                'notes': 'Aktarım'
                            })
            else:
                col_extracts = []
                max_cols = max([len(r) for r in rows])
                for c_idx in range(max_cols):
                    header_row = None
                    for r_idx in range(min(5, len(rows))):
                        if c_idx < len(rows[r_idx]):
                            v = str(rows[r_idx][c_idx] or '').strip().upper()
                            if 'SERİ NO' in v or 'SERI NO' in v or 'SERIAL' in v:
                                header_row = r_idx
                                break

                    if header_row is not None:
                        part_title = sheet_name
                        for look_r in range(header_row - 1, -1, -1):
                            cand = str(rows[look_r][c_idx] or '').strip()
                            if cand and 'ONAY' not in cand.upper() and 'TARİH' not in cand.upper():
                                part_title = cand
                                break

                        date_c_idx = None
                        for dc in range(c_idx + 1, min(c_idx + 3, max_cols)):
                            if dc < len(rows[header_row]):
                                h_txt = str(rows[header_row][dc] or '').upper()
                                if 'TARİH' in h_txt or 'DATE' in h_txt:
                                    date_c_idx = dc
                                    break

                        col_extracts.append({
                            'c_idx': c_idx, 'start_row': header_row + 1,
                            'part_name': part_title, 'date_c_idx': date_c_idx
                        })

                for ext in col_extracts:
                    c_idx = ext['c_idx']
                    start_r = ext['start_row']
                    p_name = ext['part_name']
                    dc_idx = ext['date_c_idx']

                    for r_idx in range(start_r, len(rows)):
                        if c_idx >= len(rows[r_idx]):
                            continue
                        sn_val = str(rows[r_idx][c_idx] or '').strip()
                        if not sn_val or sn_val.lower() in ['none', 'null', '-']:
                            continue
                        if len(sn_val) >= 3 and any(ch.isdigit() for ch in sn_val):
                            dt_val = ""
                            if dc_idx is not None and dc_idx < len(rows[r_idx]):
                                raw_dt = str(rows[r_idx][dc_idx] or '').strip()
                                if raw_dt and raw_dt.lower() not in ['none', '-']:
                                    dt_val = raw_dt.replace(" 00:00:00", "")

                            version_val, p_code = UniversalExcelReader.extract_version_and_code(sheet_name, p_name, sn_val)
                            all_records.append({
                                'created_at': dt_val, 'work_order': sheet_name, 'operator': 'Excel Aktarım',
                                'level': 'Ana Set (L0)' if 'SET' in p_name.upper() else 'Alt Parça (L1)',
                                'version': version_val, 'product_code': p_code,
                                'part_name': p_name, 'serial_no': sn_val, 'parent_sn': '-', 'device_id': '-',
                                'notes': 'Aktarım'
                            })
        return all_records


BaseWindow = TkinterDnD.Tk if HAS_DND else tk.Tk


class IndustrialSerialManagerApp(BaseWindow):
    def __init__(self):
        super().__init__()
        self.title("Endüstriyel Seri Numarası & As-Built Yönetim Portalı")
        self.geometry("1520x880")
        self.minsize(1200, 750)

        self.style = ttk.Style(self)
        try:
            self.style.theme_use("clam")
        except Exception:
            pass

        self.configure(bg="#0f172a")
        self.style.configure(".", font=("Segoe UI", 10), background="#f8fafc", foreground="#0f172a")
        self.style.configure("TNotebook", background="#0f172a", borderwidth=0)
        self.style.configure("TNotebook.Tab", font=("Segoe UI", 10, "bold"), padding=[16, 9], background="#334155", foreground="#ffffff")
        self.style.map("TNotebook.Tab", background=[("selected", "#2563eb")], foreground=[("selected", "#ffffff")])
        self.style.configure("Treeview.Heading", font=("Segoe UI", 10, "bold"), background="#e2e8f0", foreground="#1e293b", relief="raised", padding=[6, 6])
        self.style.configure("Treeview", font=("Segoe UI", 9), rowheight=30, background="#ffffff", fieldbackground="#ffffff")
        self.style.map("Treeview", background=[("selected", "#2563eb")], foreground=[("selected", "#ffffff")])

        self.db = Database()
        self.current_product_code = None
        self.current_pool_code = None
        self.current_product_image_tk = None
        self.current_image_full_path = ""
        self.zoom_image_tk = None
        self.last_batch_records = []
        self.sub_entry_widgets = []
        self.sort_directions = {}

        self.setup_ui()
        self.load_id_pools_to_dropdowns()
        self.load_products_to_dropdowns()
        self.refresh_master_table()

    def setup_ui(self):
        top_bar = tk.Frame(self, bg="#0f172a", height=60, padx=20, pady=10)
        top_bar.pack(side=tk.TOP, fill=tk.X)

        tk.Label(top_bar, text="Seri Numarası Takibi", font=("Segoe UI", 14, "bold"), fg="#38bdf8", bg="#0f172a").pack(side=tk.LEFT)
        tk.Label(top_bar, text="  Endüstriyel Ürün & As-Built Kütük Portalı (AS9100 Uyumlu)", font=("Segoe UI", 11), fg="#94a3b8", bg="#0f172a").pack(side=tk.LEFT)

        tk.Button(
            top_bar, text="📁 Veri Klasörünü Aç", font=("Segoe UI", 9, "bold"),
            bg="#1e293b", fg="#f8fafc", activebackground="#334155", activeforeground="#ffffff",
            relief=tk.FLAT, padx=12, pady=5, cursor="hand2", command=self.open_data_folder
        ).pack(side=tk.RIGHT)

        self.notebook = ttk.Notebook(self)
        self.notebook.pack(fill=tk.BOTH, expand=True, padx=16, pady=(8, 14))

        self.tab1 = tk.Frame(self.notebook, bg="#f8fafc")
        self.tab2 = tk.Frame(self.notebook, bg="#f8fafc")
        self.tab3 = tk.Frame(self.notebook, bg="#f8fafc")
        self.tab4 = tk.Frame(self.notebook, bg="#f8fafc")

        self.notebook.add(self.tab1, text="  1. Üretim Masası (Seri No Üret)  ")
        self.notebook.add(self.tab2, text="  2. Ürün & BOM Şablonları  ")
        self.notebook.add(self.tab3, text="  3. Master Kütük (Ağaç & Arama)  ")
        self.notebook.add(self.tab4, text="  4. Haberleşme / Cihaz ID Havuzları  ")

        self.setup_tab1()
        self.setup_tab2()
        self.setup_tab3()
        self.setup_tab4()

    def open_data_folder(self):
        try:
            os.startfile(DATA_DIR)
        except Exception as e:
            messagebox.showinfo("Veri Klasörü", f"{DATA_DIR}\n({e})")

    def setup_tab1(self):
        paned = tk.PanedWindow(self.tab1, orient=tk.HORIZONTAL, bg="#cbd5e1", sashwidth=5)
        paned.pack(fill=tk.BOTH, expand=True, padx=12, pady=12)

        left_frame = tk.LabelFrame(paned, text=" Parti & Üretim Emri ", font=("Segoe UI", 10, "bold"), padx=14, pady=14, bg="#ffffff")
        paned.add(left_frame, width=440)

        tk.Label(left_frame, text="Üretilecek Ürün / Set:", font=("Segoe UI", 10, "bold"), bg="#ffffff").pack(anchor=tk.W, pady=(0, 2))
        self.combo_prod_tab1 = ttk.Combobox(left_frame, state="readonly", font=("Segoe UI", 10))
        self.combo_prod_tab1.pack(fill=tk.X, pady=(0, 8))
        self.combo_prod_tab1.bind("<<ComboboxSelected>>", self.on_tab1_product_change)

        f_mid = tk.Frame(left_frame, bg="#ffffff")
        f_mid.pack(fill=tk.X, pady=(0, 6))

        f_mid_v = tk.Frame(f_mid, bg="#ffffff")
        f_mid_v.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 4))
        tk.Label(f_mid_v, text="Donanım Versiyonu:", font=("Segoe UI", 9, "bold"), fg="#2563eb", bg="#ffffff").pack(anchor=tk.W, pady=(0, 2))
        self.combo_prod_version = ttk.Combobox(f_mid_v, font=("Segoe UI", 9, "bold"), values=["", "1.0", "1.1", "1.2", "2.0"])
        self.combo_prod_version.set("")
        self.combo_prod_version.pack(fill=tk.X)
        self.combo_prod_version.bind("<<ComboboxSelected>>", self.update_version_description)
        self.combo_prod_version.bind("<KeyRelease>", self.update_version_description)

        f_mid_q = tk.Frame(f_mid, bg="#ffffff")
        f_mid_q.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(4, 0))
        tk.Label(f_mid_q, text="Miktar (Set):", font=("Segoe UI", 9, "bold"), bg="#ffffff").pack(anchor=tk.W, pady=(0, 2))
        self.spin_qty = ttk.Spinbox(f_mid_q, from_=1, to=1000, font=("Segoe UI", 9))
        self.spin_qty.delete(0, tk.END)
        self.spin_qty.insert(0, "1")
        self.spin_qty.pack(fill=tk.X)

        self.lbl_ver_desc = tk.Label(left_frame, text="", font=("Segoe UI", 8, "italic"), fg="#0891b2", bg="#ffffff", anchor=tk.W)
        self.lbl_ver_desc.pack(fill=tk.X, pady=(0, 6))

        tk.Label(left_frame, text="İş Emri No:", font=("Segoe UI", 10, "bold"), bg="#ffffff").pack(anchor=tk.W, pady=(0, 2))
        self.entry_wo = ttk.Entry(left_frame, font=("Segoe UI", 10))
        self.entry_wo.pack(fill=tk.X, pady=(0, 8))

        tk.Label(left_frame, text="Açıklama / Proje Notu:", font=("Segoe UI", 9, "bold"), fg="#0f766e", bg="#ffffff").pack(anchor=tk.W, pady=(0, 2))
        self.entry_batch_note = ttk.Entry(left_frame, font=("Segoe UI", 9))
        self.entry_batch_note.pack(fill=tk.X, pady=(0, 10))

        prev_box = tk.LabelFrame(left_frame, text=" Canlı Durum & Cihaz ID Özeti ", font=("Segoe UI", 9, "bold"), bg="#f1f5f9", padx=10, pady=8)
        prev_box.pack(fill=tk.X, pady=(0, 12))

        self.lbl_t1_format = tk.Label(prev_box, text="Seri Maskesi: -", font=("Consolas", 9), fg="#0f172a", bg="#f1f5f9", anchor=tk.W)
        self.lbl_t1_format.pack(fill=tk.X)
        self.lbl_t1_next = tk.Label(prev_box, text="Sıradaki Seri: -", font=("Consolas", 10, "bold"), fg="#2563eb", bg="#f1f5f9", anchor=tk.W)
        self.lbl_t1_next.pack(fill=tk.X, pady=(0, 4))

        self.lbl_t1_pool_name = tk.Label(prev_box, text="Bağlı ID Havuzu: -", font=("Segoe UI", 9, "bold"), fg="#0891b2", bg="#f1f5f9", anchor=tk.W)
        self.lbl_t1_pool_name.pack(fill=tk.X)
        self.lbl_t1_pool_mode = tk.Label(prev_box, text="Tahsis Modu: -", font=("Segoe UI", 9), fg="#475569", bg="#f1f5f9", anchor=tk.W)
        self.lbl_t1_pool_mode.pack(fill=tk.X)
        self.lbl_t1_pool_next = tk.Label(prev_box, text="Sıradaki Cihaz ID: -", font=("Consolas", 9, "bold"), fg="#0f172a", bg="#f1f5f9", anchor=tk.W)
        self.lbl_t1_pool_next.pack(fill=tk.X)

        tk.Button(
            left_frame, text="⚡ Seri Numaralarını Üret & Kütüğe Yaz", font=("Segoe UI", 11, "bold"),
            bg="#2563eb", fg="#ffffff", activebackground="#1d4ed8", activeforeground="#ffffff",
            relief=tk.FLAT, pady=11, cursor="hand2", command=self.generate_batch
        ).pack(fill=tk.X, pady=(4, 0))

        right_frame = tk.LabelFrame(paned, text=" Son Üretilen Parti Çıktısı ", font=("Segoe UI", 10, "bold"), padx=12, pady=12, bg="#ffffff")
        paned.add(right_frame)

        btn_bar = tk.Frame(right_frame, bg="#ffffff")
        btn_bar.pack(fill=tk.X, pady=(0, 8))

        tk.Button(
            btn_bar, text="Excel'e (.csv) Aktar", font=("Segoe UI", 9, "bold"), bg="#16a34a", fg="#ffffff",
            relief=tk.FLAT, padx=12, pady=6, cursor="hand2", command=self.export_batch_csv
        ).pack(side=tk.LEFT, padx=(0, 6))
        tk.Button(
            btn_bar, text="Panoya Kopyala", font=("Segoe UI", 9), bg="#e2e8f0", relief=tk.FLAT, padx=12, pady=6,
            cursor="hand2", command=self.copy_batch_clipboard
        ).pack(side=tk.LEFT)

        cols = ("level", "version", "product_code", "part_name", "serial_no", "device_id", "parent_sn", "notes")
        self.tree_batch = ttk.Treeview(right_frame, columns=cols, show="headings", selectmode="browse")
        self.tree_batch.heading("level", text="Hiyerarşi")
        self.tree_batch.heading("version", text="Versiyon")
        self.tree_batch.heading("product_code", text="Ürün Kodu")
        self.tree_batch.heading("part_name", text="Parça / Modül Adı")
        self.tree_batch.heading("serial_no", text="Seri Numarası")
        self.tree_batch.heading("device_id", text="Cihaz ID")
        self.tree_batch.heading("parent_sn", text="Bağlı Olduğu Ana Seri No")
        self.tree_batch.heading("notes", text="Açıklama / Proje Notu")

        self.tree_batch.column("level", width=90, anchor=tk.CENTER)
        self.tree_batch.column("version", width=70, anchor=tk.CENTER)
        self.tree_batch.column("product_code", width=85, anchor=tk.CENTER)
        self.tree_batch.column("part_name", width=190)
        self.tree_batch.column("serial_no", width=190)
        self.tree_batch.column("device_id", width=105, anchor=tk.CENTER)
        self.tree_batch.column("parent_sn", width=180)
        self.tree_batch.column("notes", width=200)

        scroll_b = ttk.Scrollbar(right_frame, orient=tk.VERTICAL, command=self.tree_batch.yview)
        self.tree_batch.configure(yscrollcommand=scroll_b.set)
        scroll_b.pack(side=tk.RIGHT, fill=tk.Y)
        self.tree_batch.pack(fill=tk.BOTH, expand=True)

    def update_version_description(self, event=None):
        ver = self.combo_prod_version.get().strip()
        if not ver:
            self.lbl_ver_desc.config(text="")
            return
        desc = VERSION_DESCRIPTIONS.get(ver, "Özel Donanım Revizyonu")
        self.lbl_ver_desc.config(text=f"* {ver}: {desc}")

    def setup_tab2(self):
        paned = tk.PanedWindow(self.tab2, orient=tk.HORIZONTAL, bg="#cbd5e1", sashwidth=5)
        paned.pack(fill=tk.BOTH, expand=True, padx=12, pady=12)

        left_frame = tk.LabelFrame(paned, text=" 1. Ürün Kartı, Görseli & Seri Şablonu ", font=("Segoe UI", 10, "bold"), padx=14, pady=12, bg="#ffffff")
        paned.add(left_frame, width=495)

        top_ctrl = tk.Frame(left_frame, bg="#ffffff")
        top_ctrl.pack(fill=tk.X, pady=(0, 6))
        tk.Button(
            top_ctrl, text="+ Yeni Ürün", font=("Segoe UI", 9, "bold"), bg="#e2e8f0", relief=tk.FLAT,
            padx=8, pady=4, cursor="hand2", command=self.open_new_product_dialog
        ).pack(side=tk.LEFT, padx=(0, 6))
        tk.Button(
            top_ctrl, text="Ürünü Sil", font=("Segoe UI", 9), bg="#fee2e2", fg="#b91c1c", relief=tk.FLAT,
            padx=8, pady=4, cursor="hand2", command=self.delete_current_product
        ).pack(side=tk.LEFT)

        tk.Label(left_frame, text="Seçili Ürün:", font=("Segoe UI", 10, "bold"), bg="#ffffff").pack(anchor=tk.W, pady=(2, 2))
        self.combo_prod_tab2 = ttk.Combobox(left_frame, state="readonly", font=("Segoe UI", 10))
        self.combo_prod_tab2.pack(fill=tk.X, pady=(0, 6))
        self.combo_prod_tab2.bind("<<ComboboxSelected>>", self.on_tab2_product_change)

        f_pname = tk.Frame(left_frame, bg="#ffffff")
        f_pname.pack(fill=tk.X, pady=(0, 8))
        tk.Label(f_pname, text="Ürün Adı (Düzenlenebilir):", font=("Segoe UI", 9, "bold"), fg="#0f172a", bg="#ffffff").pack(anchor=tk.W, pady=(0, 2))
        self.entry_prod_name = ttk.Entry(f_pname, font=("Segoe UI", 10, "bold"))
        self.entry_prod_name.pack(fill=tk.X)

        img_box = tk.LabelFrame(
            left_frame, text=" Ürün Görseli (Tıkla: Büyüt • Ctrl+V: Yapıştır • Sürükle-Bırak) ",
            font=("Segoe UI", 9, "bold"), bg="#ffffff", padx=8, pady=6
        )
        img_box.pack(fill=tk.X, pady=(0, 8))

        self.lbl_prod_image = tk.Label(
            img_box,
            text="Görsel Tanımlı Değil\n(Dosya seçin, Ctrl+V ile yapıştırın veya sürükleyin)",
            font=("Segoe UI", 8, "italic"),
            fg="#64748b", bg="#ffffff", width=40, height=5, relief=tk.SOLID, borderwidth=1,
            takefocus=True, cursor="hand2"
        )
        self.lbl_prod_image.pack(fill=tk.X, pady=(0, 6))

        self.lbl_prod_image.bind("<Button-1>", self.on_product_image_click)
        self.lbl_prod_image.bind("<Control-v>", lambda e: self.paste_product_image())
        self.lbl_prod_image.bind("<Control-V>", lambda e: self.paste_product_image())

        if HAS_DND:
            try:
                self.lbl_prod_image.drop_target_register(DND_FILES)
                self.lbl_prod_image.dnd_bind("<<Drop>>", self.on_drop_product_image)
            except Exception:
                pass

        f_pcode_under_img = tk.Frame(img_box, bg="#ffffff")
        f_pcode_under_img.pack(fill=tk.X, pady=(0, 6))
        tk.Label(f_pcode_under_img, text="Ürün Kodu:", font=("Segoe UI", 9, "bold"), fg="#0891b2", bg="#ffffff").pack(side=tk.LEFT, padx=(0, 6))
        self.entry_prod_code = ttk.Entry(f_pcode_under_img, width=20, font=("Consolas", 10, "bold"))
        self.entry_prod_code.pack(side=tk.LEFT, fill=tk.X, expand=True)

        img_btn_row = tk.Frame(img_box, bg="#ffffff")
        img_btn_row.pack(fill=tk.X)

        tk.Button(
            img_btn_row, text="🖼️ Görsel Seç", font=("Segoe UI", 8, "bold"),
            bg="#0284c7", fg="#ffffff", relief=tk.FLAT, padx=8, pady=3,
            cursor="hand2", command=self.select_product_image
        ).pack(side=tk.LEFT, padx=(0, 5))

        tk.Button(
            img_btn_row, text="📋 Yapıştır", font=("Segoe UI", 8, "bold"),
            bg="#7c3aed", fg="#ffffff", relief=tk.FLAT, padx=8, pady=3,
            cursor="hand2", command=self.paste_product_image
        ).pack(side=tk.LEFT, padx=(0, 5))

        tk.Button(
            img_btn_row, text="🔍 Büyük Gör", font=("Segoe UI", 8, "bold"),
            bg="#0f172a", fg="#ffffff", relief=tk.FLAT, padx=8, pady=3,
            cursor="hand2", command=self.open_large_image_modal
        ).pack(side=tk.LEFT, padx=(0, 5))

        tk.Button(
            img_btn_row, text="Kaldır", font=("Segoe UI", 8),
            bg="#fee2e2", fg="#b91c1c", relief=tk.FLAT, padx=8, pady=3,
            cursor="hand2", command=self.remove_product_image
        ).pack(side=tk.LEFT)

        f_pat = tk.Frame(left_frame, bg="#ffffff")
        f_pat.pack(fill=tk.X, pady=(0, 2))

        tk.Label(f_pat, text="Ana Set Seri Maskesi:", font=("Segoe UI", 10, "bold"), bg="#ffffff").pack(side=tk.LEFT)
        tk.Label(f_pat, text="Aktif Versiyon:", font=("Segoe UI", 9, "bold"), fg="#2563eb", bg="#ffffff").pack(side=tk.RIGHT, padx=(0, 42))
        self.entry_pattern_ver = ttk.Entry(f_pat, width=8, font=("Segoe UI", 9, "bold"))
        self.entry_pattern_ver.pack(side=tk.RIGHT)

        self.entry_pattern = ttk.Entry(left_frame, font=("Consolas", 10))
        self.entry_pattern.pack(fill=tk.X, pady=(0, 4))
        self.entry_pattern.bind("<KeyRelease>", lambda e: self.update_tab2_preview())

        token_frame = tk.Frame(left_frame, bg="#ffffff")
        token_frame.pack(fill=tk.X, pady=(0, 6))
        for tok in ["[SAYAC:3]", "[HARF_SAYAC:2]", "[VER]", "[HAB_ID]", "[YIL]"]:
            tk.Button(
                token_frame, text=tok, font=("Consolas", 8), bg="#e2e8f0", relief=tk.FLAT, padx=4, pady=2,
                cursor="hand2", command=lambda t=tok: self.insert_token(t)
            ).pack(side=tk.LEFT, padx=2, pady=2)

        f_cnt_row = tk.Frame(left_frame, bg="#ffffff")
        f_cnt_row.pack(fill=tk.X, pady=(0, 6))

        f_c1 = tk.Frame(f_cnt_row, bg="#ffffff")
        f_c1.pack(side=tk.LEFT, padx=(0, 12))
        tk.Label(f_c1, text="Sıradaki Sayı:", font=("Segoe UI", 9, "bold"), bg="#ffffff").pack(anchor=tk.W)
        self.entry_counter = ttk.Entry(f_c1, width=12, font=("Consolas", 10))
        self.entry_counter.pack(anchor=tk.W)
        self.entry_counter.bind("<KeyRelease>", lambda e: self.update_tab2_preview())

        f_c2 = tk.Frame(f_cnt_row, bg="#ffffff")
        f_c2.pack(side=tk.LEFT)
        tk.Label(f_c2, text="Harf Sayacı:", font=("Segoe UI", 9, "bold"), fg="#7c3aed", bg="#ffffff").pack(anchor=tk.W)
        self.combo_prod_alpha = ttk.Combobox(f_c2, state="readonly", width=6, font=("Consolas", 10, "bold"), values=list(ALPHABET_POOL))
        self.combo_prod_alpha.set("A")
        self.combo_prod_alpha.pack(anchor=tk.W)
        self.combo_prod_alpha.bind("<<ComboboxSelected>>", lambda e: self.update_tab2_preview())

        tk.Label(left_frame, text="Bağlı Cihaz ID Havuzu (4. Sekme):", font=("Segoe UI", 9, "bold"), fg="#0891b2", bg="#ffffff").pack(anchor=tk.W, pady=(2, 2))
        self.combo_product_pool = ttk.Combobox(left_frame, state="readonly", font=("Segoe UI", 10))
        self.combo_product_pool.pack(fill=tk.X, pady=(0, 6))
        self.combo_product_pool.bind("<<ComboboxSelected>>", lambda e: self.update_tab2_preview())

        tk.Label(left_frame, text="Önizleme (İlk 2 Adet Set):", font=("Segoe UI", 9, "bold"), bg="#ffffff").pack(anchor=tk.W, pady=(0, 2))
        self.lbl_t2_preview = tk.Label(
            left_frame, text="-\n-", font=("Consolas", 9, "bold"), fg="#2563eb", bg="#f1f5f9",
            justify=tk.LEFT, anchor=tk.W, padx=10, pady=6, relief=tk.GROOVE
        )
        self.lbl_t2_preview.pack(fill=tk.X, pady=(0, 8))

        tk.Button(
            left_frame, text="💾 Ürün Kartını & Şablonu Kaydet", font=("Segoe UI", 10, "bold"),
            bg="#16a34a", fg="#ffffff", relief=tk.FLAT, pady=9, cursor="hand2", command=self.save_current_product_details
        ).pack(fill=tk.X)

        right_frame = tk.LabelFrame(paned, text=" 2. Alt Bileşenler (BOM Ağacı & Parçalar) ", font=("Segoe UI", 10, "bold"), padx=12, pady=12, bg="#ffffff")
        paned.add(right_frame)

        sub_top = tk.Frame(right_frame, bg="#ffffff")
        sub_top.pack(fill=tk.X, pady=(0, 8))
        tk.Button(
            sub_top, text="+ Yeni Alt Parça Ekle", font=("Segoe UI", 9, "bold"), bg="#2563eb", fg="#ffffff",
            relief=tk.FLAT, padx=12, pady=5, cursor="hand2", command=self.add_new_sub_item
        ).pack(side=tk.LEFT)

        tk.Button(
            sub_top, text="💾 Alt Parçaları Kaydet", font=("Segoe UI", 9, "bold"), bg="#16a34a", fg="#ffffff",
            relief=tk.FLAT, padx=12, pady=5, cursor="hand2", command=self.save_all_sub_items
        ).pack(side=tk.RIGHT)

        self.sub_scroll_canvas = tk.Canvas(right_frame, bg="#ffffff", highlightthickness=0)
        self.sub_scroll_frame = tk.Frame(self.sub_scroll_canvas, bg="#ffffff")
        sb = ttk.Scrollbar(right_frame, orient=tk.VERTICAL, command=self.sub_scroll_canvas.yview)
        self.sub_scroll_canvas.configure(yscrollcommand=sb.set)

        sb.pack(side=tk.RIGHT, fill=tk.Y)
        self.sub_scroll_canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        self.sub_canvas_win = self.sub_scroll_canvas.create_window((0, 0), window=self.sub_scroll_frame, anchor="nw")
        self.sub_scroll_frame.bind("<Configure>", lambda e: self.sub_scroll_canvas.configure(scrollregion=self.sub_scroll_canvas.bbox("all")))
        self.sub_scroll_canvas.bind("<Configure>", lambda e: self.sub_scroll_canvas.itemconfig(self.sub_canvas_win, width=e.width))

    def on_product_image_click(self, event=None):
        self.lbl_prod_image.focus_set()
        if self.current_image_full_path and os.path.exists(self.current_image_full_path):
            self.open_large_image_modal()

    def open_large_image_modal(self):
        if not self.current_image_full_path or not os.path.exists(self.current_image_full_path):
            messagebox.showinfo("Görsel Yok", "Bu ürün için tanımlı bir görsel bulunmuyor.")
            return

        prod_name = self.entry_prod_name.get().strip() or self.current_product_code or "Ürün"
        prod_code = self.entry_prod_code.get().strip() or self.current_product_code or "-"

        win = tk.Toplevel(self)
        win.title(f"Ürün Görseli — {prod_name} [{prod_code}]")
        win.configure(bg="#ffffff")
        win.geometry("940x720")
        win.grab_set()

        header = tk.Frame(win, bg="#f8fafc", padx=14, pady=8, highlightthickness=1, highlightbackground="#e2e8f0")
        header.pack(side=tk.TOP, fill=tk.X)
        tk.Label(header, text=f"Ürün: {prod_name}", font=("Segoe UI", 11, "bold"), fg="#0f172a", bg="#f8fafc").pack(side=tk.LEFT)
        tk.Label(header, text=f"  |  Kod: {prod_code}", font=("Consolas", 10, "bold"), fg="#0891b2", bg="#f8fafc").pack(side=tk.LEFT)
        tk.Button(
            header, text="Kapat (Esc)", font=("Segoe UI", 9, "bold"), bg="#e2e8f0",
            relief=tk.FLAT, padx=10, pady=3, cursor="hand2", command=win.destroy
        ).pack(side=tk.RIGHT)
        win.bind("<Escape>", lambda e: win.destroy())

        body = tk.Frame(win, bg="#ffffff", padx=16, pady=16)
        body.pack(fill=tk.BOTH, expand=True)

        max_w, max_h = 890, 610
        try:
            if HAS_PIL:
                with Image.open(self.current_image_full_path) as img:
                    img = img.convert("RGB")
                    img.thumbnail((max_w, max_h), Image.Resampling.LANCZOS)
                    big_tk = ImageTk.PhotoImage(img)
            else:
                raw_img = tk.PhotoImage(file=self.current_image_full_path)
                w, h = raw_img.width(), raw_img.height()
                scale = max(1, int(max(w / max_w, h / max_h)) + (1 if (w > max_w or h > max_h) else 0))
                big_tk = raw_img.subsample(scale, scale) if scale > 1 else raw_img

            self.zoom_image_tk = big_tk
            lbl_big = tk.Label(body, image=self.zoom_image_tk, bg="#ffffff", borderwidth=0)
            lbl_big.pack(expand=True)
        except Exception as e:
            tk.Label(body, text=f"Büyük görsel açılamadı:\n{e}", font=("Segoe UI", 10), fg="#b91c1c", bg="#ffffff").pack(expand=True)

    def _save_image_file_for_product(self, src_path):
        ext = os.path.splitext(src_path)[1].lower()
        if ext not in SUPPORTED_IMAGE_EXTS:
            ext = ".png"
        safe_code = re.sub(r"[^A-Za-z0-9_-]", "_", self.current_product_code)
        dest_name = f"{safe_code}_img{ext}"
        dest_path = os.path.join(IMAGE_DIR, dest_name)
        shutil.copy2(src_path, dest_path)
        self.db.update_product_image(self.current_product_code, dest_name)
        self.render_product_image(dest_name)

    def _save_pil_image_for_product(self, pil_img):
        safe_code = re.sub(r"[^A-Za-z0-9_-]", "_", self.current_product_code)
        dest_name = f"{safe_code}_img.png"
        dest_path = os.path.join(IMAGE_DIR, dest_name)
        pil_img.convert("RGB").save(dest_path, format="PNG")
        self.db.update_product_image(self.current_product_code, dest_name)
        self.render_product_image(dest_name)

    def on_drop_product_image(self, event):
        if not self.current_product_code:
            return
        raw_data = (event.data or "").strip()
        if not raw_data:
            return
        paths = self.tk.splitlist(raw_data)
        if not paths:
            return
        cand_path = paths[0].strip().strip("{}").strip('"')
        if os.path.isfile(cand_path) and os.path.splitext(cand_path)[1].lower() in SUPPORTED_IMAGE_EXTS:
            try:
                self._save_image_file_for_product(cand_path)
            except Exception as e:
                messagebox.showerror("Görsel Hatası", f"Görsel kaydedilemedi:\n{e}")
        else:
            messagebox.showwarning("Uyarı", "Lütfen geçerli bir görsel dosyası sürükleyin.")

    def paste_product_image(self):
        if not self.current_product_code:
            return
        try:
            if HAS_PIL and ImageGrab is not None:
                clip_obj = ImageGrab.grabclipboard()
                if isinstance(clip_obj, Image.Image):
                    self._save_pil_image_for_product(clip_obj)
                    return
                if isinstance(clip_obj, list) and clip_obj:
                    first_item = str(clip_obj[0]).strip().strip('"')
                    if os.path.isfile(first_item) and os.path.splitext(first_item)[1].lower() in SUPPORTED_IMAGE_EXTS:
                        self._save_image_file_for_product(first_item)
                        return

            try:
                clip_txt = self.clipboard_get().strip().strip('"')
                if os.path.isfile(clip_txt) and os.path.splitext(clip_txt)[1].lower() in SUPPORTED_IMAGE_EXTS:
                    self._save_image_file_for_product(clip_txt)
                    return
            except tk.TclError:
                pass

            messagebox.showinfo("Pano Bilgisi", "Panoda yapıştırılabilir bir görsel bulunamadı.")
        except Exception as e:
            messagebox.showerror("Hata", f"Panodaki görsel işlenirken hata oluştu:\n{e}")

    def render_product_image(self, image_path):
        self.current_product_image_tk = None
        self.current_image_full_path = ""
        full_path = ""
        if image_path:
            full_path = image_path if os.path.isabs(image_path) else os.path.join(IMAGE_DIR, image_path)

        if not full_path or not os.path.exists(full_path):
            self.lbl_prod_image.config(
                image="",
                text="Görsel Tanımlı Değil\n(Dosya seçin, Ctrl+V ile yapıştırın veya sürükleyin)",
                bg="#ffffff", fg="#64748b", width=40, height=5
            )
            return

        self.current_image_full_path = full_path
        max_w, max_h = 425, 115
        try:
            if HAS_PIL:
                with Image.open(full_path) as img:
                    img = img.convert("RGB")
                    img.thumbnail((max_w, max_h), Image.Resampling.LANCZOS)
                    tk_img = ImageTk.PhotoImage(img)
            else:
                raw_img = tk.PhotoImage(file=full_path)
                w, h = raw_img.width(), raw_img.height()
                scale = max(1, int(max(w / max_w, h / max_h)) + (1 if (w > max_w or h > max_h) else 0))
                tk_img = raw_img.subsample(scale, scale) if scale > 1 else raw_img

            self.current_product_image_tk = tk_img
            self.lbl_prod_image.config(image=self.current_product_image_tk, text="", bg="#ffffff", width=0, height=0)
        except Exception as e:
            self.current_image_full_path = ""
            self.lbl_prod_image.config(image="", text=f"Görsel yüklenemedi:\n{e}", bg="#ffffff", fg="#b91c1c", width=40, height=5)

    def select_product_image(self):
        if not self.current_product_code:
            return
        filetypes = [("Görsel Dosyaları", "*.png;*.jpg;*.jpeg;*.webp;*.bmp;*.gif"), ("Tüm Dosyalar", "*.*")]
        src_path = filedialog.askopenfilename(title="Ürün Görseli Seçin", filetypes=filetypes)
        if src_path:
            try:
                self._save_image_file_for_product(src_path)
            except Exception as e:
                messagebox.showerror("Görsel Hatası", f"Hata:\n{e}")

    def remove_product_image(self):
        if not self.current_product_code:
            return
        self.db.update_product_image(self.current_product_code, "")
        self.render_product_image("")

    def setup_tab3(self):
        main_box = tk.LabelFrame(self.tab3, text=" Merkezi Master Seri No Kütüğü (As-Built Ağacı) ", font=("Segoe UI", 10, "bold"), padx=12, pady=12, bg="#ffffff")
        main_box.pack(fill=tk.BOTH, expand=True, padx=12, pady=12)

        filter_bar = tk.Frame(main_box, bg="#ffffff")
        filter_bar.pack(fill=tk.X, pady=(0, 10))

        tk.Label(filter_bar, text="Canlı Arama:", font=("Segoe UI", 10, "bold"), bg="#ffffff").pack(side=tk.LEFT, padx=(0, 4))
        self.entry_search = ttk.Entry(filter_bar, width=16, font=("Segoe UI", 10))
        self.entry_search.pack(side=tk.LEFT, padx=(0, 6))
        self.entry_search.bind("<KeyRelease>", lambda e: self.refresh_master_table())

        tk.Label(filter_bar, text="Versiyon:", font=("Segoe UI", 9, "bold"), fg="#2563eb", bg="#ffffff").pack(side=tk.LEFT, padx=(0, 4))
        self.combo_filter_ver = ttk.Combobox(filter_bar, state="readonly", width=11, font=("Segoe UI", 9), values=["Tüm Versiyonlar"])
        self.combo_filter_ver.set("Tüm Versiyonlar")
        self.combo_filter_ver.pack(side=tk.LEFT, padx=(0, 6))
        self.combo_filter_ver.bind("<<ComboboxSelected>>", lambda e: self.refresh_master_table())

        tk.Label(filter_bar, text="Seviye:", font=("Segoe UI", 9, "bold"), bg="#ffffff").pack(side=tk.LEFT, padx=(0, 4))
        self.combo_level = ttk.Combobox(filter_bar, state="readonly", width=11, font=("Segoe UI", 9), values=["Tüm Seviyeler", "Ana Set", "Alt Parça"])
        self.combo_level.set("Tüm Seviyeler")
        self.combo_level.pack(side=tk.LEFT, padx=(0, 6))
        self.combo_level.bind("<<ComboboxSelected>>", lambda e: self.refresh_master_table())

        tk.Button(filter_bar, text="Temizle", font=("Segoe UI", 9), bg="#e2e8f0", relief=tk.FLAT, padx=7, pady=4, cursor="hand2", command=self.reset_master_filter).pack(side=tk.LEFT, padx=(0, 6))

        tk.Button(filter_bar, text="▼ Aç", font=("Segoe UI", 9, "bold"), bg="#f1f5f9", fg="#1e293b", relief=tk.GROOVE, padx=6, pady=4, cursor="hand2", command=self.expand_all_master).pack(side=tk.LEFT, padx=2)
        tk.Button(filter_bar, text="▲ Kapat", font=("Segoe UI", 9, "bold"), bg="#f1f5f9", fg="#1e293b", relief=tk.GROOVE, padx=6, pady=4, cursor="hand2", command=self.collapse_all_master).pack(side=tk.LEFT, padx=2)

        tk.Button(
            filter_bar, text="➕ Manuel Giriş / Çoğalt", font=("Segoe UI", 9, "bold"), bg="#3b82f6", fg="#ffffff",
            relief=tk.FLAT, padx=8, pady=5, cursor="hand2", command=self.open_manual_pairing_dialog
        ).pack(side=tk.LEFT, padx=(8, 2))

        tk.Button(
            filter_bar, text="📥 Excel'den Al", font=("Segoe UI", 9, "bold"), bg="#0284c7", fg="#ffffff",
            relief=tk.FLAT, padx=8, pady=5, cursor="hand2", command=self.import_universal_excel
        ).pack(side=tk.LEFT, padx=2)

        tk.Button(
            filter_bar, text="🗑️ Seçileni Sil", font=("Segoe UI", 9, "bold"), bg="#ea580c", fg="#ffffff",
            relief=tk.FLAT, padx=8, pady=5, cursor="hand2", command=self.delete_selected_master_rows
        ).pack(side=tk.LEFT, padx=(8, 2))

        tk.Button(
            filter_bar, text="🧹 Toplu Sil", font=("Segoe UI", 9, "bold"), bg="#b91c1c", fg="#ffffff",
            relief=tk.FLAT, padx=8, pady=5, cursor="hand2", command=self.open_bulk_delete_dialog
        ).pack(side=tk.LEFT, padx=2)

        tk.Button(
            filter_bar, text="♻️ Silinenler / Geri Al", font=("Segoe UI", 9, "bold"), bg="#475569", fg="#ffffff",
            relief=tk.FLAT, padx=8, pady=5, cursor="hand2", command=self.open_deleted_restore_dialog
        ).pack(side=tk.LEFT, padx=2)

        tk.Button(
            filter_bar, text="Excel'e (.csv) Aktar", font=("Segoe UI", 9, "bold"), bg="#16a34a", fg="#ffffff",
            relief=tk.FLAT, padx=9, pady=5, cursor="hand2", command=self.export_master_csv
        ).pack(side=tk.RIGHT, padx=4)

        tk.Button(
            filter_bar, text="Kütüğü Temizle", font=("Segoe UI", 9), bg="#fee2e2", fg="#b91c1c",
            relief=tk.FLAT, padx=7, pady=5, cursor="hand2", command=self.clear_master_records
        ).pack(side=tk.RIGHT)

        self.lbl_master_stat = tk.Label(
            main_box,
            text="0 kayıt listeleniyor  |  İpucu: Çoklu seçim için Ctrl/Shift kullanın, sağ tık ile düzenleyebilirsiniz.",
            font=("Segoe UI", 9), fg="#64748b", bg="#ffffff"
        )
        self.lbl_master_stat.pack(anchor=tk.W, pady=(0, 6))

        m_cols = ("part_name", "version", "product_code", "notes", "device_id", "level", "date", "wo", "parent_sn")
        self.tree_master = ttk.Treeview(main_box, columns=m_cols, show="tree headings", selectmode="extended")

        self.tree_master.heading("#0", text="Seri Numarası (As-Built Ağacı) ⬍", command=lambda: self.sort_master_column("#0"))
        self.tree_master.heading("part_name", text="Parça / Modül Adı ⬍", command=lambda: self.sort_master_column("part_name"))
        self.tree_master.heading("version", text="Versiyon ⬍", command=lambda: self.sort_master_column("version"))
        self.tree_master.heading("product_code", text="Ürün Kodu ⬍", command=lambda: self.sort_master_column("product_code"))
        self.tree_master.heading("notes", text="Açıklama / Proje Notu ⬍", command=lambda: self.sort_master_column("notes"))
        self.tree_master.heading("device_id", text="Cihaz ID ⬍", command=lambda: self.sort_master_column("device_id"))
        self.tree_master.heading("level", text="Seviye ⬍", command=lambda: self.sort_master_column("level"))
        self.tree_master.heading("date", text="Tarih ⬍", command=lambda: self.sort_master_column("date"))
        self.tree_master.heading("wo", text="İş Emri ⬍", command=lambda: self.sort_master_column("wo"))
        self.tree_master.heading("parent_sn", text="Bağlı Olduğu Ana Seri No ⬍", command=lambda: self.sort_master_column("parent_sn"))

        self.tree_master.column("#0", width=240, anchor=tk.W)
        self.tree_master.column("part_name", width=230, anchor=tk.W)
        self.tree_master.column("version", width=75, anchor=tk.CENTER)
        self.tree_master.column("product_code", width=90, anchor=tk.CENTER)
        self.tree_master.column("notes", width=220, anchor=tk.W)
        self.tree_master.column("device_id", width=110, anchor=tk.CENTER)
        self.tree_master.column("level", width=85, anchor=tk.CENTER)
        self.tree_master.column("date", width=105, anchor=tk.CENTER)
        self.tree_master.column("wo", width=85, anchor=tk.CENTER)
        self.tree_master.column("parent_sn", width=170, anchor=tk.W)

        self.tree_master.tag_configure("parent_row", background="#f1f5f9", font=("Segoe UI", 9, "bold"))
        self.tree_master.tag_configure("child_row_odd", background="#ffffff")
        self.tree_master.tag_configure("child_row_even", background="#f8fafc")

        sb_m = ttk.Scrollbar(main_box, orient=tk.VERTICAL, command=self.tree_master.yview)
        self.tree_master.configure(yscrollcommand=sb_m.set)
        sb_m.pack(side=tk.RIGHT, fill=tk.Y)
        self.tree_master.pack(fill=tk.BOTH, expand=True)

        self.tree_master.bind("<Double-1>", self.copy_selected_master_sn)
        self.tree_master.bind("<Button-3>", self.on_master_right_click)
        self.tree_master.bind("<Delete>", lambda e: self.delete_selected_master_rows())

        self.ctx_menu = tk.Menu(self, tearoff=0, font=("Segoe UI", 9))
        self.ctx_menu.add_command(label="✏️ Tüm Alanları Düzenle", command=self.edit_selected_record_all_fields)
        self.ctx_menu.add_command(label="📋 Seri Numarasını Kopyala", command=self.copy_selected_master_sn)
        self.ctx_menu.add_separator()
        self.ctx_menu.add_command(label="🗑️ Seçili Satır(lar)ı Sil", command=self.delete_selected_master_rows)

    def _extract_sn_from_tree_item(self, item_id):
        raw_text = self.tree_master.item(item_id, "text")
        return raw_text.replace("↳", "").strip()

    def _confirm_deletion_with_guard(self, parent_win, impact, title="Silme Onayı", ask_cascade=False):
        total = impact["total"]
        main_cnt = impact["main_sets"]
        sub_cnt = impact["sub_parts"]

        dlg = tk.Toplevel(parent_win)
        dlg.title(title)
        dlg.geometry("490x310")
        dlg.resizable(False, False)
        dlg.grab_set()

        result = {"confirmed": False, "cascade": False}

        tk.Label(dlg, text=title, font=("Segoe UI", 12, "bold"), fg="#b91c1c").pack(anchor=tk.W, padx=18, pady=(14, 6))
        info_txt = (
            f"Silinecek Toplam Kayıt: {total}\n"
            f"• Ana Set (L0): {main_cnt}\n"
            f"• Alt Parça (L1): {sub_cnt}\n\n"
            f"İşlem öncesi otomatik yedek alınacak ve 'deleted_log' tablosuna arşivlenecektir."
        )
        tk.Label(dlg, text=info_txt, font=("Segoe UI", 9), fg="#1e293b", justify=tk.LEFT).pack(anchor=tk.W, padx=18, pady=(0, 8))

        cascade_var = tk.BooleanVar(value=bool(ask_cascade and main_cnt > 0))
        if ask_cascade and main_cnt > 0:
            ttk.Checkbutton(
                dlg, text="Seçili Ana Setlerin bağlı Alt Parçalarını da sil",
                variable=cascade_var
            ).pack(anchor=tk.W, padx=18, pady=(2, 8))

        require_word = total > 5
        e_guard = None
        if require_word:
            tk.Label(dlg, text=f"Onaylamak için aşağıya SİL yazın ({total} kayıt):", font=("Segoe UI", 9, "bold"), fg="#dc2626").pack(anchor=tk.W, padx=18, pady=(2, 2))
            e_guard = ttk.Entry(dlg, width=16, font=("Consolas", 10, "bold"))
            e_guard.pack(anchor=tk.W, padx=18, pady=(0, 8))
            e_guard.focus_set()

        def do_confirm():
            if require_word and e_guard is not None:
                if e_guard.get().strip().upper() != "SİL":
                    messagebox.showwarning("Doğrulama", "Onaylamak için SİL yazmalısınız.", parent=dlg)
                    return
            result["confirmed"] = True
            result["cascade"] = bool(cascade_var.get())
            dlg.destroy()

        btn_f = tk.Frame(dlg, padx=18, pady=8)
        btn_f.pack(side=tk.BOTTOM, fill=tk.X)
        tk.Button(btn_f, text="Vazgeç", font=("Segoe UI", 9, "bold"), bg="#e2e8f0", relief=tk.FLAT, padx=14, pady=7, cursor="hand2", command=dlg.destroy).pack(side=tk.RIGHT, padx=(8, 0))
        tk.Button(btn_f, text="🗑️ Onayla ve Sil", font=("Segoe UI", 10, "bold"), bg="#dc2626", fg="#ffffff", relief=tk.FLAT, padx=14, pady=7, cursor="hand2", command=do_confirm).pack(side=tk.RIGHT)

        self.wait_window(dlg)
        return result

    def delete_selected_master_rows(self):
        sel = self.tree_master.selection()
        if not sel:
            messagebox.showwarning("Uyarı", "Silmek için en az bir satır seçin.")
            return

        serials = []
        has_main_set = False
        for item_id in sel:
            sn = self._extract_sn_from_tree_item(item_id)
            vals = self.tree_master.item(item_id, "values")
            lvl = vals[5] if len(vals) > 5 else ""
            if "Ana Set" in lvl:
                has_main_set = True
            if sn and sn != "-" and sn not in serials:
                serials.append(sn)

        if not serials:
            return

        impact = self.db.preview_deletion_impact(serials, cascade_children=has_main_set)
        guard = self._confirm_deletion_with_guard(self, impact, title="Seçili Kayıtları Sil", ask_cascade=has_main_set)
        if not guard["confirmed"]:
            return

        deleted_cnt = self.db.delete_serials_with_policy(
            serials, cascade_children=guard["cascade"], operator="Admin", delete_mode="Seçili Silme"
        )
        self.refresh_master_table()
        messagebox.showinfo("Silindi", f"Toplam {deleted_cnt} kayıt silindi ve arşivlendi.")

    def open_bulk_delete_dialog(self):
        dlg = tk.Toplevel(self)
        dlg.title("Toplu Kayıt Silme")
        dlg.geometry("510x340")
        dlg.resizable(False, False)
        dlg.grab_set()

        tk.Label(dlg, text="Toplu Silme Kriteri Seçin", font=("Segoe UI", 11, "bold"), fg="#b91c1c").pack(anchor=tk.W, padx=18, pady=(14, 6))
        mode_var = tk.StringVar(value="wo")

        f_wo = tk.Frame(dlg)
        f_wo.pack(fill=tk.X, padx=18, pady=4)
        ttk.Radiobutton(f_wo, text="İş Emri No:", variable=mode_var, value="wo").pack(side=tk.LEFT)
        e_wo = ttk.Entry(f_wo, width=22, font=("Consolas", 10))
        e_wo.pack(side=tk.LEFT, padx=8)

        f_prod = tk.Frame(dlg)
        f_prod.pack(fill=tk.X, padx=18, pady=4)
        ttk.Radiobutton(f_prod, text="Ürün Kodu:", variable=mode_var, value="pcode").pack(side=tk.LEFT)
        e_pcode = ttk.Entry(f_prod, width=22, font=("Consolas", 10))
        e_pcode.pack(side=tk.LEFT, padx=8)

        f_prefix = tk.Frame(dlg)
        f_prefix.pack(fill=tk.X, padx=18, pady=4)
        ttk.Radiobutton(f_prefix, text="Seri No İçerir:", variable=mode_var, value="sn_like").pack(side=tk.LEFT)
        e_sn_like = ttk.Entry(f_prefix, width=20, font=("Consolas", 10))
        e_sn_like.pack(side=tk.LEFT, padx=8)

        cascade_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(dlg, text="Eşleşen Ana Setlerin Alt Parçalarını da sil", variable=cascade_var).pack(anchor=tk.W, padx=18, pady=(10, 4))

        def execute_bulk():
            m = mode_var.get()
            with self.db.get_connection() as conn:
                cursor = conn.cursor()
                if m == "wo":
                    val = e_wo.get().strip()
                    if not val:
                        messagebox.showwarning("Uyarı", "İş emri girin.", parent=dlg)
                        return
                    cursor.execute("SELECT serial_no FROM master_log WHERE work_order = ?", (val,))
                elif m == "pcode":
                    val = e_pcode.get().strip()
                    if not val:
                        messagebox.showwarning("Uyarı", "Ürün kodu girin.", parent=dlg)
                        return
                    cursor.execute("SELECT serial_no FROM master_log WHERE product_code = ?", (val,))
                else:
                    val = e_sn_like.get().strip()
                    if not val:
                        messagebox.showwarning("Uyarı", "Arama metni girin.", parent=dlg)
                        return
                    cursor.execute("SELECT serial_no FROM master_log WHERE serial_no LIKE ?", (f"%{val}%",))
                matched = [row[0] for row in cursor.fetchall() if row[0]]

            if not matched:
                messagebox.showinfo("Sonuç", "Kriterle eşleşen kayıt bulunamadı.", parent=dlg)
                return

            impact = self.db.preview_deletion_impact(matched, cascade_children=cascade_var.get())
            guard = self._confirm_deletion_with_guard(dlg, impact, title="Toplu Silme Onayı", ask_cascade=False)
            if not guard["confirmed"]:
                return

            cnt = self.db.delete_serials_with_policy(
                matched, cascade_children=cascade_var.get(), operator="Admin", delete_mode="Toplu Silme"
            )
            dlg.destroy()
            self.refresh_master_table()
            messagebox.showinfo("Tamamlandı", f"{cnt} kayıt silindi ve arşivlendi.")

        tk.Button(
            dlg, text="🗑️ Eşleşen Kayıtları Toplu Sil", font=("Segoe UI", 10, "bold"),
            bg="#dc2626", fg="#ffffff", relief=tk.FLAT, pady=9, cursor="hand2", command=execute_bulk
        ).pack(fill=tk.X, padx=18, pady=(14, 0))

    def open_deleted_restore_dialog(self):
        dlg = tk.Toplevel(self)
        dlg.title("Silinen Kayıtlar Arşivi (Geri Yükle)")
        dlg.geometry("980x500")
        dlg.grab_set()

        tk.Label(dlg, text="Arşivlenen Silinmiş Kayıtlar (Son 200)", font=("Segoe UI", 11, "bold"), fg="#0f172a").pack(anchor=tk.W, padx=14, pady=(12, 6))

        cols = ("del_id", "deleted_at", "mode", "serial_no", "part_name", "pcode", "ver", "wo", "parent_sn", "notes")
        tv = ttk.Treeview(dlg, columns=cols, show="headings", selectmode="extended")
        headers = [
            ("del_id", "ID", 55), ("deleted_at", "Silinme Zamanı", 130), ("mode", "Kip", 125),
            ("serial_no", "Seri No", 170), ("part_name", "Parça Adı", 170), ("pcode", "Kod", 75),
            ("ver", "Ver", 60), ("wo", "İş Emri", 85), ("parent_sn", "Ana Seri", 140), ("notes", "Not", 140)
        ]
        for col_k, col_t, col_w in headers:
            tv.heading(col_k, text=col_t)
            tv.column(col_k, width=col_w, anchor=tk.W if col_k in ("serial_no", "part_name", "parent_sn", "notes") else tk.CENTER)

        sb = ttk.Scrollbar(dlg, orient=tk.VERTICAL, command=tv.yview)
        tv.configure(yscrollcommand=sb.set)
        sb.pack(side=tk.RIGHT, fill=tk.Y, padx=(0, 14))
        tv.pack(fill=tk.BOTH, expand=True, padx=(14, 0))

        for r in self.db.get_deleted_records(limit=200):
            tv.insert("", tk.END, values=(r[0], r[1], r[3], r[10], r[9], r[8], r[7], r[5], r[11], r[13]))

        def do_restore():
            sel = tv.selection()
            if not sel:
                messagebox.showwarning("Uyarı", "Geri yüklenecek satır seçin.", parent=dlg)
                return
            ids = [tv.item(s_id, "values")[0] for s_id in sel if tv.item(s_id, "values")]
            cnt = self.db.restore_deleted_serials(ids)
            self.refresh_master_table()
            messagebox.showinfo("Geri Yüklendi", f"{cnt} kayıt Master Kütük'e geri yüklendi.", parent=dlg)

        bar = tk.Frame(dlg, padx=14, pady=10)
        bar.pack(side=tk.BOTTOM, fill=tk.X)
        tk.Button(bar, text="Kapat", font=("Segoe UI", 9, "bold"), bg="#e2e8f0", relief=tk.FLAT, padx=12, pady=6, cursor="hand2", command=dlg.destroy).pack(side=tk.RIGHT, padx=(8, 0))
        tk.Button(bar, text="♻️ Seçili Kayıtları Geri Yükle", font=("Segoe UI", 10, "bold"), bg="#16a34a", fg="#ffffff", relief=tk.FLAT, padx=14, pady=6, cursor="hand2", command=do_restore).pack(side=tk.RIGHT)

    def setup_tab4(self):
        paned = tk.PanedWindow(self.tab4, orient=tk.HORIZONTAL, bg="#cbd5e1", sashwidth=5)
        paned.pack(fill=tk.BOTH, expand=True, padx=12, pady=12)

        left_p = tk.LabelFrame(paned, text=" ID Havuzu Şablon & Sayaç Ayarları ", font=("Segoe UI", 10, "bold"), padx=16, pady=14, bg="#ffffff")
        paned.add(left_p, width=540)

        p_top = tk.Frame(left_p, bg="#ffffff")
        p_top.pack(fill=tk.X, pady=(0, 8))
        tk.Button(
            p_top, text="+ Yeni ID Havuzu", font=("Segoe UI", 9, "bold"), bg="#2563eb", fg="#ffffff",
            relief=tk.FLAT, padx=10, pady=5, cursor="hand2", command=self.open_new_pool_dialog
        ).pack(side=tk.LEFT, padx=(0, 8))
        tk.Button(
            p_top, text="Havuzu Sil", font=("Segoe UI", 9), bg="#fee2e2", fg="#b91c1c",
            relief=tk.FLAT, padx=10, pady=5, cursor="hand2", command=self.delete_current_pool
        ).pack(side=tk.LEFT)

        tk.Label(left_p, text="Düzenlenecek Havuz:", font=("Segoe UI", 10, "bold"), bg="#ffffff").pack(anchor=tk.W, pady=(2, 2))
        self.combo_manage_pool = ttk.Combobox(left_p, state="readonly", font=("Segoe UI", 10))
        self.combo_manage_pool.pack(fill=tk.X, pady=(0, 6))
        self.combo_manage_pool.bind("<<ComboboxSelected>>", self.on_manage_pool_select)

        tk.Label(left_p, text="Havuz Adı:", font=("Segoe UI", 9, "bold"), bg="#ffffff").pack(anchor=tk.W, pady=(0, 2))
        self.entry_pool_name = ttk.Entry(left_p, font=("Segoe UI", 10))
        self.entry_pool_name.pack(fill=tk.X, pady=(0, 6))
        self.entry_pool_name.bind("<KeyRelease>", lambda e: self.update_pool_live_preview())

        tk.Label(left_p, text="ID Şablon Maskesi:", font=("Segoe UI", 9, "bold"), fg="#0f172a", bg="#ffffff").pack(anchor=tk.W, pady=(0, 2))
        self.entry_pool_pattern = ttk.Entry(left_p, font=("Consolas", 10))
        self.entry_pool_pattern.pack(fill=tk.X, pady=(0, 4))
        self.entry_pool_pattern.bind("<KeyRelease>", lambda e: self.update_pool_live_preview())

        pool_tok_bar = tk.Frame(left_p, bg="#ffffff")
        pool_tok_bar.pack(fill=tk.X, pady=(0, 6))
        for tok in ["[HARF_SAYAC:2]", "[SAYAC:2]", "[SAYAC:3]", "[YIL]", "[AY]"]:
            tk.Button(
                pool_tok_bar, text=tok, font=("Consolas", 8), bg="#e2e8f0", relief=tk.FLAT, padx=4, pady=2,
                cursor="hand2", command=lambda t=tok: self.insert_pool_token(t)
            ).pack(side=tk.LEFT, padx=2)

        f_p1 = tk.Frame(left_p, bg="#ffffff")
        f_p1.pack(fill=tk.X, pady=(0, 6))

        f_p1_c = tk.Frame(f_p1, bg="#ffffff")
        f_p1_c.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 6))
        tk.Label(f_p1_c, text="Sıradaki Sayaç:", font=("Segoe UI", 9, "bold"), bg="#ffffff").pack(anchor=tk.W)
        self.entry_pool_counter = ttk.Entry(f_p1_c, font=("Consolas", 10))
        self.entry_pool_counter.pack(fill=tk.X)
        self.entry_pool_counter.bind("<KeyRelease>", lambda e: self.update_pool_live_preview())

        f_p1_h = tk.Frame(f_p1, bg="#ffffff")
        f_p1_h.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(6, 0))
        tk.Label(f_p1_h, text="Hane Sayısı (Tavan):", font=("Segoe UI", 9, "bold"), fg="#2563eb", bg="#ffffff").pack(anchor=tk.W)
        self.spin_pool_digits = ttk.Spinbox(f_p1_h, from_=1, to=6, font=("Consolas", 10))
        self.spin_pool_digits.set(2)
        self.spin_pool_digits.pack(fill=tk.X)
        self.spin_pool_digits.bind("<KeyRelease>", lambda e: self.update_pool_live_preview())
        self.spin_pool_digits.bind("<<Increment>>", lambda e: self.update_pool_live_preview())
        self.spin_pool_digits.bind("<<Decrement>>", lambda e: self.update_pool_live_preview())

        f_alpha_box = tk.LabelFrame(left_p, text=" Harf Sayacı (A99 -> B01) ", font=("Segoe UI", 9, "bold"), bg="#f8fafc", padx=10, pady=6)
        f_alpha_box.pack(fill=tk.X, pady=(0, 6))

        self.var_pool_use_alpha = tk.IntVar(value=1)
        chk_alpha = ttk.Checkbutton(
            f_alpha_box, text="Harf Sayacı Kullan",
            variable=self.var_pool_use_alpha, command=self.update_pool_live_preview
        )
        chk_alpha.pack(anchor=tk.W, pady=(0, 4))

        f_al_row = tk.Frame(f_alpha_box, bg="#f8fafc")
        f_al_row.pack(fill=tk.X)
        tk.Label(f_al_row, text="Başlangıç Harfi:", font=("Segoe UI", 9, "bold"), fg="#7c3aed", bg="#f8fafc").pack(side=tk.LEFT)
        self.combo_pool_alpha = ttk.Combobox(f_al_row, state="readonly", width=6, font=("Consolas", 10, "bold"), values=list(ALPHABET_POOL))
        self.combo_pool_alpha.set("A")
        self.combo_pool_alpha.pack(side=tk.LEFT, padx=8)
        self.combo_pool_alpha.bind("<<ComboboxSelected>>", lambda e: self.update_pool_live_preview())

        f_p2 = tk.Frame(left_p, bg="#ffffff")
        f_p2.pack(fill=tk.X, pady=(0, 10))

        f_p2_m = tk.Frame(f_p2, bg="#ffffff")
        f_p2_m.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 4))
        tk.Label(f_p2_m, text="İlerleme:", font=("Segoe UI", 9, "bold"), fg="#0891b2", bg="#ffffff").pack(anchor=tk.W)
        self.combo_pool_mode = ttk.Combobox(f_p2_m, state="readonly", width=15, values=["Düz Sıralı", "Set Adımlı Blok"], font=("Segoe UI", 9))
        self.combo_pool_mode.set("Düz Sıralı")
        self.combo_pool_mode.pack(fill=tk.X)
        self.combo_pool_mode.bind("<<ComboboxSelected>>", lambda e: self.update_pool_live_preview())

        f_p2_s = tk.Frame(f_p2, bg="#ffffff")
        f_p2_s.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(4, 4))
        tk.Label(f_p2_s, text="Set Adımı:", font=("Segoe UI", 9, "bold"), fg="#0891b2", bg="#ffffff").pack(anchor=tk.W)
        self.spin_pool_stride = ttk.Spinbox(f_p2_s, from_=1, to=500, width=6, font=("Segoe UI", 9))
        self.spin_pool_stride.set(1)
        self.spin_pool_stride.pack(fill=tk.X)
        self.spin_pool_stride.bind("<KeyRelease>", lambda e: self.update_pool_live_preview())
        self.spin_pool_stride.bind("<<Increment>>", lambda e: self.update_pool_live_preview())
        self.spin_pool_stride.bind("<<Decrement>>", lambda e: self.update_pool_live_preview())

        f_p2_d = tk.Frame(f_p2, bg="#ffffff")
        f_p2_d.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(4, 0))
        tk.Label(f_p2_d, text="Yön:", font=("Segoe UI", 9, "bold"), bg="#ffffff").pack(anchor=tk.W)
        self.combo_pool_dir = ttk.Combobox(f_p2_d, state="readonly", width=11, values=["Artan (+)", "Azalan (-)"])
        self.combo_pool_dir.set("Artan (+)")
        self.combo_pool_dir.pack(fill=tk.X)
        self.combo_pool_dir.bind("<<ComboboxSelected>>", lambda e: self.update_pool_live_preview())

        tk.Button(
            left_p, text="💾 Havuz Ayarlarını Kaydet", font=("Segoe UI", 10, "bold"),
            bg="#16a34a", fg="#ffffff", relief=tk.FLAT, pady=10, cursor="hand2", command=self.save_pool_changes
        ).pack(fill=tk.X)

        right_p = tk.LabelFrame(paned, text=" Canlı ID Önizlemesi & Rehber ", font=("Segoe UI", 10, "bold"), padx=16, pady=16, bg="#ffffff")
        paned.add(right_p)

        tk.Label(right_p, text="Sıradaki 5 Değerin Önizlemesi:", font=("Segoe UI", 10, "bold"), fg="#2563eb", bg="#ffffff").pack(anchor=tk.W, pady=(0, 6))
        self.lbl_pool_preview = tk.Label(
            right_p, text="-", font=("Consolas", 11, "bold"), fg="#0f172a", bg="#f1f5f9",
            justify=tk.LEFT, anchor=tk.W, padx=14, pady=12, relief=tk.GROOVE
        )
        self.lbl_pool_preview.pack(fill=tk.X, pady=(0, 14))

        guide_box = tk.LabelFrame(right_p, text=" Şablon Rehberi ", font=("Segoe UI", 10, "bold"), padx=14, pady=12, bg="#f8fafc")
        guide_box.pack(fill=tk.BOTH, expand=True)

        guide_text = (
            "• Dinamik Etiketler:\n"
            "  - [HARF_SAYAC:2] : A01 -> A99 -> B01 şeklinde ilerler.\n"
            "  - [SAYAC:3]      : 001, 002 şeklinde sayı üretir.\n"
            "  - [YIL], [AY]    : Sistem tarihini ekler.\n\n"
            "• Doğrusal ve Blok Tahsis:\n"
            "  Set adımı ile her üretim setine blok ID aralığı atanabilir."
        )
        tk.Label(guide_box, text=guide_text, font=("Segoe UI", 9), fg="#334155", bg="#f8fafc", justify=tk.LEFT, anchor=tk.NW).pack(fill=tk.BOTH, expand=True)

    def insert_pool_token(self, token):
        self.entry_pool_pattern.insert(tk.INSERT, token)
        self.update_pool_live_preview()

    def open_manual_pairing_dialog(self):
        dlg = tk.Toplevel(self)
        dlg.title("Manuel Seri No Girişi & Çoğaltma")
        dlg.geometry("1040x720")
        dlg.minsize(900, 580)
        dlg.grab_set()

        bottom_bar = tk.Frame(dlg, bg="#f8fafc", padx=16, pady=12, highlightthickness=1, highlightbackground="#e2e8f0")
        bottom_bar.pack(side=tk.BOTTOM, fill=tk.X)

        top_info = tk.Frame(dlg, bg="#eff6ff", padx=14, pady=10)
        top_info.pack(side=tk.TOP, fill=tk.X)
        tk.Label(
            top_info,
            text="Ana Seri No isteğe bağlıdır. Satır seçip 'Çoğalt' butonuyla seri numaralarını sıralı artırabilirsiniz.",
            font=("Segoe UI", 9), fg="#1e40af", bg="#eff6ff", justify=tk.LEFT
        ).pack(anchor=tk.W)

        main_f = tk.Frame(dlg, padx=16, pady=10)
        main_f.pack(side=tk.TOP, fill=tk.BOTH, expand=True)

        p_box = tk.LabelFrame(main_f, text=" Ana Set Bilgisi (Opsiyonel) ", font=("Segoe UI", 10, "bold"), padx=12, pady=10)
        p_box.pack(fill=tk.X, pady=(0, 10))

        r1 = tk.Frame(p_box)
        r1.pack(fill=tk.X, pady=3)

        tk.Label(r1, text="Ana Seri No:", font=("Segoe UI", 9, "bold")).pack(side=tk.LEFT)
        e_main_sn = ttk.Entry(r1, width=24, font=("Consolas", 10, "bold"))
        e_main_sn.pack(side=tk.LEFT, padx=(4, 10))

        tk.Label(r1, text="Ana Ürün:", font=("Segoe UI", 9, "bold")).pack(side=tk.LEFT)
        e_main_name = ttk.Entry(r1, width=20)
        e_main_name.pack(side=tk.LEFT, padx=(4, 10))

        tk.Label(r1, text="Kod:", font=("Segoe UI", 9, "bold"), fg="#0891b2").pack(side=tk.LEFT)
        e_main_pcode = ttk.Entry(r1, width=8, font=("Segoe UI", 9, "bold"))
        e_main_pcode.pack(side=tk.LEFT, padx=(4, 10))

        tk.Label(r1, text="Versiyon:", font=("Segoe UI", 9, "bold"), fg="#2563eb").pack(side=tk.LEFT)
        e_main_ver = ttk.Entry(r1, width=7, font=("Segoe UI", 9, "bold"))
        e_main_ver.pack(side=tk.LEFT, padx=4)

        r2 = tk.Frame(p_box)
        r2.pack(fill=tk.X, pady=4)

        tk.Label(r2, text="İş Emri:", font=("Segoe UI", 9, "bold")).pack(side=tk.LEFT)
        e_main_wo = ttk.Entry(r2, width=14)
        e_main_wo.pack(side=tk.LEFT, padx=(4, 12))

        tk.Label(r2, text="Tarih:", font=("Segoe UI", 9, "bold"), fg="#2563eb").pack(side=tk.LEFT)
        e_main_date = ttk.Entry(r2, width=12, font=("Segoe UI", 9))
        e_main_date.pack(side=tk.LEFT, padx=(4, 12))

        tk.Label(r2, text="Not:", font=("Segoe UI", 9, "bold"), fg="#0f766e").pack(side=tk.LEFT)
        e_main_note = ttk.Entry(r2, width=32, font=("Segoe UI", 9))
        e_main_note.pack(side=tk.LEFT, padx=4)

        sub_box = tk.LabelFrame(main_f, text=" Eklenecek Seri Numaraları ", font=("Segoe UI", 10, "bold"), padx=10, pady=8)
        sub_box.pack(fill=tk.BOTH, expand=True)

        sub_btn_bar = tk.Frame(sub_box)
        sub_btn_bar.pack(fill=tk.X, pady=(0, 6))

        manual_rows = []
        selected_row_ref = {"frame": None}

        sub_canvas = tk.Canvas(sub_box, highlightthickness=0)
        sub_scroll_f = tk.Frame(sub_canvas)
        sb_dialog = ttk.Scrollbar(sub_box, orient=tk.VERTICAL, command=sub_canvas.yview)
        sub_canvas.configure(yscrollcommand=sb_dialog.set)

        sb_dialog.pack(side=tk.RIGHT, fill=tk.Y)
        sub_canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        dialog_win = sub_canvas.create_window((0, 0), window=sub_scroll_f, anchor="nw")
        sub_scroll_f.bind("<Configure>", lambda e: sub_canvas.configure(scrollregion=sub_canvas.bbox("all")))
        sub_canvas.bind("<Configure>", lambda e: sub_canvas.itemconfig(dialog_win, width=e.width))

        def select_row(rf):
            selected_row_ref["frame"] = rf
            for r in manual_rows:
                r["frame"].configure(bg="#e0f2fe" if r["frame"] == rf else "#f8fafc")

        def add_sub_row(p_code="", p_name="", p_sn="", p_dev="", p_date="", p_note=""):
            row_frame = tk.Frame(sub_scroll_f, pady=4, padx=4, bg="#f8fafc")
            row_frame.pack(fill=tk.X, pady=2)
            row_frame.bind("<Button-1>", lambda e, rf=row_frame: select_row(rf))

            tk.Label(row_frame, text="Kod:", font=("Segoe UI", 8, "bold"), fg="#0891b2", bg="#f8fafc").pack(side=tk.LEFT)
            ent_pcode = ttk.Entry(row_frame, width=8, font=("Segoe UI", 8, "bold"))
            ent_pcode.insert(0, p_code)
            ent_pcode.pack(side=tk.LEFT, padx=(2, 6))

            tk.Label(row_frame, text="Parça:", font=("Segoe UI", 8, "bold"), bg="#f8fafc").pack(side=tk.LEFT)
            ent_pname = ttk.Entry(row_frame, width=18)
            ent_pname.insert(0, p_name)
            ent_pname.pack(side=tk.LEFT, padx=(2, 6))

            tk.Label(row_frame, text="Seri No:", font=("Segoe UI", 8, "bold"), bg="#f8fafc").pack(side=tk.LEFT)
            ent_sn = ttk.Entry(row_frame, width=21, font=("Consolas", 9))
            ent_sn.insert(0, p_sn)
            ent_sn.pack(side=tk.LEFT, padx=(2, 6))

            tk.Label(row_frame, text="Cihaz ID:", font=("Segoe UI", 8, "bold"), fg="#7c3aed", bg="#f8fafc").pack(side=tk.LEFT)
            ent_dev = ttk.Entry(row_frame, width=10, font=("Consolas", 9))
            ent_dev.insert(0, p_dev)
            ent_dev.pack(side=tk.LEFT, padx=(2, 6))

            tk.Label(row_frame, text="Tarih:", font=("Segoe UI", 8, "bold"), fg="#2563eb", bg="#f8fafc").pack(side=tk.LEFT)
            ent_date = ttk.Entry(row_frame, width=10)
            ent_date.insert(0, p_date if p_date else e_main_date.get().strip())
            ent_date.pack(side=tk.LEFT, padx=(2, 6))

            tk.Label(row_frame, text="Not:", font=("Segoe UI", 8, "bold"), fg="#0f766e", bg="#f8fafc").pack(side=tk.LEFT)
            ent_note = ttk.Entry(row_frame, width=14)
            ent_note.insert(0, p_note if p_note else e_main_note.get().strip())
            ent_note.pack(side=tk.LEFT, padx=(2, 6))

            btn_del = tk.Button(
                row_frame, text="Sil", font=("Segoe UI", 8), bg="#fee2e2", fg="#b91c1c", relief=tk.FLAT,
                command=lambda rf=row_frame: remove_sub_row(rf)
            )
            btn_del.pack(side=tk.RIGHT, padx=2)

            entry_obj = {
                "frame": row_frame, "pcode": ent_pcode, "name": ent_pname,
                "sn": ent_sn, "dev": ent_dev, "date": ent_date, "note": ent_note
            }
            manual_rows.append(entry_obj)
            select_row(row_frame)

        def remove_sub_row(rf):
            for i, r in enumerate(manual_rows):
                if r["frame"] == rf:
                    r["frame"].destroy()
                    manual_rows.pop(i)
                    break

        def duplicate_selected_row():
            if not manual_rows:
                add_sub_row()
                return
            target = next((r for r in manual_rows if r["frame"] == selected_row_ref["frame"]), manual_rows[-1])
            try:
                count_to_add = max(1, min(200, int(spin_dup_count.get())))
            except ValueError:
                count_to_add = 1

            base_code = target["pcode"].get().strip()
            base_name = target["name"].get().strip()
            base_sn = target["sn"].get().strip()
            base_dev = target["dev"].get().strip()
            base_date = target["date"].get().strip()
            base_note = target["note"].get().strip()

            for k in range(1, count_to_add + 1):
                next_sn = increment_serial_string(base_sn, step=k) if base_sn else ""
                next_dev = increment_serial_string(base_dev, step=k) if base_dev else ""
                add_sub_row(base_code, base_name, next_sn, next_dev, base_date, base_note)

        tk.Button(
            sub_btn_bar, text="+ Yeni Satır", font=("Segoe UI", 9, "bold"),
            bg="#e2e8f0", relief=tk.FLAT, padx=10, pady=4, cursor="hand2", command=lambda: add_sub_row()
        ).pack(side=tk.LEFT, padx=(0, 8))

        tk.Label(sub_btn_bar, text="Çoğaltma:", font=("Segoe UI", 9, "bold"), fg="#2563eb").pack(side=tk.LEFT)
        spin_dup_count = ttk.Spinbox(sub_btn_bar, from_=1, to=200, width=5, font=("Segoe UI", 9))
        spin_dup_count.delete(0, tk.END)
        spin_dup_count.insert(0, "1")
        spin_dup_count.pack(side=tk.LEFT, padx=(4, 6))

        tk.Button(
            sub_btn_bar, text="📋 Seçileni Çoğalt (Seri No Artır)", font=("Segoe UI", 9, "bold"),
            bg="#2563eb", fg="#ffffff", relief=tk.FLAT, padx=12, pady=4, cursor="hand2", command=duplicate_selected_row
        ).pack(side=tk.LEFT)

        add_sub_row("", "", "", "")

        def save_manual_pair():
            m_sn = e_main_sn.get().strip()
            m_name = e_main_name.get().strip() or "-"
            m_pcode = e_main_pcode.get().strip() or "-"
            m_ver = e_main_ver.get().strip()
            m_wo = e_main_wo.get().strip() or "-"
            m_date = e_main_date.get().strip()
            m_note = e_main_note.get().strip()

            records = []
            if m_sn:
                if self.db.check_serial_collision(m_sn):
                    messagebox.showerror("Hata", f"'{m_sn}' zaten kayıtlı!", parent=dlg)
                    return
                records.append({
                    "created_at": m_date, "work_order": m_wo, "operator": "Admin (Manuel)",
                    "level": "Ana Set (L0)", "version": m_ver, "product_code": m_pcode,
                    "part_name": m_name, "serial_no": m_sn, "parent_sn": "-", "device_id": "-",
                    "notes": m_note
                })

            for r in manual_rows:
                s_pcode = r["pcode"].get().strip() or "-"
                s_name = r["name"].get().strip() or "-"
                s_sn = r["sn"].get().strip()
                s_dev = r["dev"].get().strip() or "-"
                s_date = r["date"].get().strip() or m_date
                s_note = r["note"].get().strip() or m_note

                if not s_sn:
                    continue
                if self.db.check_serial_collision(s_sn):
                    messagebox.showerror("Hata", f"'{s_sn}' zaten kayıtlı!", parent=dlg)
                    return

                records.append({
                    "created_at": s_date, "work_order": m_wo, "operator": "Admin (Manuel)",
                    "level": "Alt Parça (L1)" if m_sn else "Ana Set (L0)",
                    "version": m_ver, "product_code": s_pcode,
                    "part_name": s_name, "serial_no": s_sn,
                    "parent_sn": m_sn if m_sn else "-",
                    "device_id": s_dev, "notes": s_note
                })

            if not records:
                messagebox.showwarning("Uyarı", "En az bir seri numarası girin.", parent=dlg)
                return

            self.db.insert_direct_legacy_records(records)
            dlg.destroy()
            self.refresh_master_table()
            messagebox.showinfo("Başarılı", f"{len(records)} kayıt eklendi.")

        tk.Button(
            bottom_bar, text="💾 Kütüğe Kaydet", font=("Segoe UI", 11, "bold"),
            bg="#16a34a", fg="#ffffff", relief=tk.FLAT, pady=10, cursor="hand2", command=save_manual_pair
        ).pack(fill=tk.X)

    def load_id_pools_to_dropdowns(self):
        pools = self.db.get_id_pools()
        pool_items = ["YOK - Bu Ürün ID Kullanmıyor"] + [f"{p[0]} - {p[1]}" for p in pools]
        self.combo_product_pool["values"] = pool_items

        manage_items = [f"{p[0]} - {p[1]}" for p in pools]
        self.combo_manage_pool["values"] = manage_items

        if manage_items:
            self.combo_manage_pool.current(0)
            self.current_pool_code = manage_items[0].split(" - ")[0]
            self.refresh_manage_pool_fields()
        else:
            self.current_pool_code = None

    def on_manage_pool_select(self, event=None):
        sel = self.combo_manage_pool.get()
        if sel:
            self.current_pool_code = sel.split(" - ")[0]
            self.refresh_manage_pool_fields()

    def refresh_manage_pool_fields(self):
        pool = self.db.get_id_pool(self.current_pool_code)
        if not pool:
            return
        self.entry_pool_name.delete(0, tk.END)
        self.entry_pool_name.insert(0, pool[1])
        self.entry_pool_pattern.delete(0, tk.END)
        self.entry_pool_pattern.insert(0, pool[2] or "")
        self.entry_pool_counter.delete(0, tk.END)
        self.entry_pool_counter.insert(0, str(pool[3]))
        self.combo_pool_dir.set(pool[4])
        self.combo_pool_mode.set(pool[7] or "Düz Sıralı")
        self.spin_pool_stride.set(pool[8] or 1)
        self.spin_pool_digits.set(pool[9] or 2)
        self.var_pool_use_alpha.set(int(pool[10] or 0))
        self.combo_pool_alpha.set(pool[11] or "A")
        self.update_pool_live_preview()

    def update_pool_live_preview(self):
        pref = self.entry_pool_pattern.get().strip()
        try:
            cnt = int(self.entry_pool_counter.get().strip())
        except ValueError:
            cnt = 1
        try:
            digits = max(1, min(6, int(self.spin_pool_digits.get().strip())))
        except ValueError:
            digits = 2
        try:
            stride = max(1, int(self.spin_pool_stride.get().strip()))
        except ValueError:
            stride = 1

        use_alpha = bool(self.var_pool_use_alpha.get())
        alpha_l = self.combo_pool_alpha.get() or "A"
        mode = self.combo_pool_mode.get()
        dir_sign = 1 if "Artan" in self.combo_pool_dir.get() else -1

        lines = []
        for idx in range(5):
            step_num = (idx * stride) if mode == "Set Adımlı Blok" else idx
            val = cnt + (step_num * dir_sign)
            tag = f"Set {idx+1}" if mode == "Set Adımlı Blok" else f"Adım {idx+1}"

            formatted_id = SerialEngine.format_id_value(
                pref, cnt, digits=digits, use_alpha=use_alpha,
                alpha_letter=alpha_l, alpha_steps=step_num, dir_sign=dir_sign
            ) if use_alpha else SerialEngine.format_id_value(
                pref, val, digits=digits, use_alpha=False, dir_sign=dir_sign
            )
            lines.append(f"{idx+1}. {formatted_id}   ({tag}: sayaç={val})")

        self.lbl_pool_preview.config(text="\n".join(lines))

    def save_pool_changes(self):
        if not self.current_pool_code:
            return
        name = self.entry_pool_name.get().strip() or self.current_pool_code
        pattern = self.entry_pool_pattern.get().strip()
        direction = self.combo_pool_dir.get()
        mode = self.combo_pool_mode.get()
        use_alpha = int(self.var_pool_use_alpha.get())
        alpha_l = self.combo_pool_alpha.get() or "A"
        try:
            cnt = int(self.entry_pool_counter.get().strip())
            stride = max(1, int(self.spin_pool_stride.get().strip()))
            digits = max(1, min(6, int(self.spin_pool_digits.get().strip())))
        except ValueError:
            messagebox.showerror("Hata", "Sayaç, hane ve adım değerleri sayı olmalıdır.")
            return
        self.db.update_id_pool(self.current_pool_code, name, pattern, cnt, direction, mode, stride, digits, use_alpha, alpha_l)
        self.load_id_pools_to_dropdowns()
        self.refresh_product_views()
        messagebox.showinfo("Başarılı", "Havuz ayarları kaydedildi.")

    def delete_current_pool(self):
        if not self.current_pool_code:
            return
        if messagebox.askyesno("Onay", f"'{self.current_pool_code}' havuzunu silmek istiyor musunuz?"):
            self.db.delete_id_pool(self.current_pool_code)
            self.load_id_pools_to_dropdowns()
            self.refresh_product_views()

    def open_new_pool_dialog(self):
        dlg = tk.Toplevel(self)
        dlg.title("Yeni ID Havuzu")
        dlg.geometry("460x420")
        dlg.resizable(False, False)
        dlg.grab_set()

        tk.Label(dlg, text="Havuz Kodu:", font=("Segoe UI", 9, "bold")).pack(anchor=tk.W, padx=16, pady=(10, 2))
        e_code = ttk.Entry(dlg)
        e_code.pack(fill=tk.X, padx=16)

        tk.Label(dlg, text="Havuz Adı:", font=("Segoe UI", 9, "bold")).pack(anchor=tk.W, padx=16, pady=(6, 2))
        e_name = ttk.Entry(dlg)
        e_name.pack(fill=tk.X, padx=16)

        tk.Label(dlg, text="ID Şablon Maskesi:", font=("Segoe UI", 9, "bold")).pack(anchor=tk.W, padx=16, pady=(6, 2))
        e_pat = ttk.Entry(dlg, font=("Consolas", 9))
        e_pat.pack(fill=tk.X, padx=16)

        tok_row = tk.Frame(dlg)
        tok_row.pack(fill=tk.X, padx=16, pady=(4, 2))
        for tok in ["[HARF_SAYAC:2]", "[SAYAC:2]", "[SAYAC:3]", "[YIL]"]:
            tk.Button(tok_row, text=tok, font=("Consolas", 8), bg="#e2e8f0", relief=tk.FLAT, padx=4, pady=2, command=lambda t=tok: e_pat.insert(tk.INSERT, t)).pack(side=tk.LEFT, padx=2)

        f_cnt = tk.Frame(dlg)
        f_cnt.pack(fill=tk.X, padx=16, pady=(8, 2))
        tk.Label(f_cnt, text="Sayaç:", font=("Segoe UI", 9, "bold")).pack(side=tk.LEFT)
        e_cnt = ttk.Entry(f_cnt, width=7)
        e_cnt.insert(0, "1")
        e_cnt.pack(side=tk.LEFT, padx=4)

        tk.Label(f_cnt, text="Hane:", font=("Segoe UI", 9, "bold"), fg="#2563eb").pack(side=tk.LEFT, padx=(6, 0))
        s_dig = ttk.Spinbox(f_cnt, from_=1, to=6, width=4)
        s_dig.delete(0, tk.END)
        s_dig.insert(0, "2")
        s_dig.pack(side=tk.LEFT, padx=4)

        v_ua = tk.IntVar(value=0)
        f_al = tk.Frame(dlg)
        f_al.pack(fill=tk.X, padx=16, pady=(6, 2))
        ttk.Checkbutton(f_al, text="Harf Sayacı", variable=v_ua).pack(side=tk.LEFT)
        tk.Label(f_al, text="Harf:", font=("Segoe UI", 9, "bold"), fg="#7c3aed").pack(side=tk.LEFT, padx=(8, 2))
        c_al = ttk.Combobox(f_al, state="readonly", width=4, values=[""] + list(ALPHABET_POOL))
        c_al.set("A")
        c_al.pack(side=tk.LEFT)

        f_str = tk.Frame(dlg)
        f_str.pack(fill=tk.X, padx=16, pady=(6, 2))
        tk.Label(f_str, text="İlerleme:", font=("Segoe UI", 9, "bold")).pack(side=tk.LEFT)
        c_mod = ttk.Combobox(f_str, state="readonly", width=13, values=["Düz Sıralı", "Set Adımlı Blok"])
        c_mod.set("Düz Sıralı")
        c_mod.pack(side=tk.LEFT, padx=4)
        tk.Label(f_str, text="Adım:", font=("Segoe UI", 9, "bold")).pack(side=tk.LEFT, padx=(4, 0))
        s_str = ttk.Spinbox(f_str, from_=1, to=500, width=5)
        s_str.delete(0, tk.END)
        s_str.insert(0, "1")
        s_str.pack(side=tk.LEFT, padx=2)

        def save_new_pool():
            c = e_code.get().strip().upper()
            n = e_name.get().strip()
            p = e_pat.get().strip()
            try:
                cnt = int(e_cnt.get().strip() or "1")
                stride = max(1, int(s_str.get().strip() or "1"))
                digits = max(1, min(6, int(s_dig.get().strip() or "2")))
            except ValueError:
                messagebox.showerror("Hata", "Sayaç değerleri sayı olmalıdır.", parent=dlg)
                return
            if not c or not n:
                messagebox.showerror("Hata", "Kod ve ad alanlarını doldurun.", parent=dlg)
                return
            try:
                self.db.add_id_pool(c, n, p, cnt, "Artan (+)", c_mod.get(), stride, digits, int(v_ua.get()), c_al.get() or "A")
                dlg.destroy()
                self.load_id_pools_to_dropdowns()
                messagebox.showinfo("Başarılı", f"'{c}' havuzu oluşturuldu.")
            except sqlite3.IntegrityError:
                messagebox.showerror("Hata", f"'{c}' kodu zaten mevcut!", parent=dlg)

        tk.Button(
            dlg, text="Havuzu Kaydet", font=("Segoe UI", 9, "bold"), bg="#16a34a", fg="#ffffff",
            relief=tk.FLAT, pady=8, cursor="hand2", command=save_new_pool
        ).pack(fill=tk.X, padx=16, pady=(14, 0))

    def on_master_right_click(self, event):
        row_id = self.tree_master.identify_row(event.y)
        if row_id:
            if row_id not in self.tree_master.selection():
                self.tree_master.selection_set(row_id)
            self.ctx_menu.post(event.x_root, event.y_root)

    def edit_selected_record_all_fields(self):
        sel = self.tree_master.selection()
        if not sel:
            return
        item_id = sel[0]
        old_sn = self._extract_sn_from_tree_item(item_id)
        vals = self.tree_master.item(item_id, "values")

        cur_part_name = vals[0] if len(vals) > 0 and vals[0] != "-" else ""
        cur_ver = vals[1] if len(vals) > 1 and vals[1] != "-" else ""
        cur_pcode = vals[2] if len(vals) > 2 else "-"
        cur_note = vals[3] if len(vals) > 3 and vals[3] != "-" else ""
        cur_dev = vals[4] if len(vals) > 4 else "-"
        cur_level = vals[5] if len(vals) > 5 else "Ana Set (L0)"
        cur_date = vals[6] if len(vals) > 6 else ""
        cur_wo = vals[7] if len(vals) > 7 else ""
        cur_parent = vals[8] if len(vals) > 8 else "-"

        dlg = tk.Toplevel(self)
        dlg.title(f"Kayıt Düzenle — {old_sn}")
        dlg.geometry("540x520")
        dlg.resizable(False, False)
        dlg.grab_set()

        tk.Label(dlg, text="Tüm Kayıt Alanlarını Düzenle", font=("Segoe UI", 12, "bold"), fg="#0f172a").pack(anchor=tk.W, padx=20, pady=(14, 2))
        tk.Label(dlg, text=f"Düzenlenen: {old_sn}", font=("Consolas", 8), fg="#2563eb").pack(anchor=tk.W, padx=20, pady=(0, 10))

        form = tk.Frame(dlg, padx=20)
        form.pack(fill=tk.BOTH, expand=True)
        entries = {}

        def add_field(label_txt, key, init_val, mono=False, fg_color="#0f172a"):
            row = tk.Frame(form)
            row.pack(fill=tk.X, pady=4)
            tk.Label(row, text=label_txt, width=22, anchor=tk.W, font=("Segoe UI", 9, "bold"), fg=fg_color).pack(side=tk.LEFT)
            ent = ttk.Entry(row, font=("Consolas", 9, "bold") if mono else ("Segoe UI", 9))
            ent.insert(0, str(init_val if init_val is not None else ""))
            ent.pack(side=tk.LEFT, fill=tk.X, expand=True)
            entries[key] = ent
            return ent

        add_field("Seri Numarası:", "serial_no", old_sn, mono=True, fg_color="#2563eb")
        add_field("Parça Adı:", "part_name", cur_part_name)
        add_field("Ürün Kodu:", "product_code", cur_pcode, mono=True, fg_color="#0891b2")
        add_field("Versiyon:", "version", cur_ver, mono=True, fg_color="#2563eb")
        add_field("Seviye:", "level", cur_level)
        add_field("İş Emri No:", "work_order", cur_wo, mono=True)
        add_field("Tarih:", "created_at", cur_date, mono=True)
        add_field("Cihaz ID:", "device_id", cur_dev, mono=True, fg_color="#7c3aed")
        add_field("Bağlı Ana Seri:", "parent_sn", cur_parent, mono=True)
        add_field("Not:", "notes", cur_note, fg_color="#0f766e")

        def save_all_fields():
            updated_data = {k: w.get().strip() for k, w in entries.items()}
            if not updated_data["serial_no"]:
                messagebox.showerror("Hata", "Seri numarası boş bırakılamaz.", parent=dlg)
                return
            if not updated_data["part_name"]:
                messagebox.showerror("Hata", "Parça adı boş bırakılamaz.", parent=dlg)
                return
            try:
                self.db.update_master_record(old_sn, updated_data)
            except sqlite3.IntegrityError as e:
                messagebox.showerror("Hata", str(e), parent=dlg)
                return
            dlg.destroy()
            self.refresh_master_table()
            messagebox.showinfo("Başarılı", "Kayıt güncellendi.")

        btn_row = tk.Frame(dlg, padx=20, pady=12)
        btn_row.pack(side=tk.BOTTOM, fill=tk.X)
        tk.Button(btn_row, text="İptal", font=("Segoe UI", 9, "bold"), bg="#e2e8f0", relief=tk.FLAT, padx=14, pady=8, cursor="hand2", command=dlg.destroy).pack(side=tk.RIGHT, padx=(8, 0))
        tk.Button(btn_row, text="💾 Kaydet", font=("Segoe UI", 10, "bold"), bg="#16a34a", fg="#ffffff", relief=tk.FLAT, padx=16, pady=8, cursor="hand2", command=save_all_fields).pack(side=tk.RIGHT)

    def import_universal_excel(self):
        path = filedialog.askopenfilename(
            title="Excel Dosyasını Seçin",
            filetypes=[("Excel Dosyaları (*.xlsx, *.csv)", "*.xlsx;*.xlsm;*.csv;*.tsv;*.txt"), ("Tüm Dosyalar", "*.*")]
        )
        if not path:
            return

        try:
            sheets_data = UniversalExcelReader.read_all_sheets(path)
            total_parsed = UniversalExcelReader.parse_imported_patterns(sheets_data)
            if not total_parsed:
                messagebox.showwarning("Uyarı", "Geçerli veri tespit edilemedi.")
                return

            if not messagebox.askyesno("Onay", f"{len(total_parsed)} kayıt tespit edildi. Aktarılsın mı?"):
                return

            unique_records = []
            seen_sn = set()
            for r in total_parsed:
                if r["serial_no"] not in seen_sn:
                    seen_sn.add(r["serial_no"])
                    unique_records.append(r)

            success_count = self.db.insert_direct_legacy_records(unique_records)
            self.refresh_master_table()
            messagebox.showinfo("Başarılı", f"{success_count} adet kayıt kütüğe aktarıldı.")
        except Exception as e:
            messagebox.showerror("Hata", f"İçe aktarım sırasında hata oluştu:\n{e}")

    def refresh_master_table(self):
        search_txt = self.entry_search.get().strip()
        lvl = self.combo_level.get()
        ver = self.combo_filter_ver.get()

        for row in self.tree_master.get_children():
            self.tree_master.delete(row)

        records = self.db.query_master_log(search_txt, lvl, ver)
        self.lbl_master_stat.config(text=f"{len(records)} kayıt listeleniyor  |  Sağ tık ile satırları düzenleyebilirsiniz.")

        all_vers = ["Tüm Versiyonlar"] + self.db.get_existing_versions()
        if set(all_vers) != set(self.combo_filter_ver["values"]):
            self.combo_filter_ver["values"] = all_vers

        parents = {}
        children = []

        for r in records:
            c_date, wo, level, version, p_code, part_name, sn, parent_sn, dev_id, notes = r
            clean_part = strip_trailing_code(part_name, p_code) or "-"
            if "Ana Set" in level or parent_sn == "-":
                node_id = self.tree_master.insert(
                    "", tk.END, text=f"  {sn}",
                    values=(clean_part, version or "-", p_code or "-", notes or "-", dev_id or "-", level, c_date, wo, "-"),
                    tags=("parent_row",),
                    open=bool(search_txt or (ver and ver != "Tüm Versiyonlar"))
                )
                parents[sn] = node_id
            else:
                children.append(r)

        child_counter = 0
        for r in children:
            c_date, wo, level, version, p_code, part_name, sn, parent_sn, dev_id, notes = r
            clean_part = strip_trailing_code(part_name, p_code) or "-"
            parent_node = parents.get(parent_sn, "")
            row_tag = "child_row_even" if child_counter % 2 == 0 else "child_row_odd"
            self.tree_master.insert(
                parent_node, tk.END, text=f"      ↳ {sn}",
                values=(clean_part, version or "-", p_code or "-", notes or "-", dev_id or "-", level, c_date, wo, parent_sn),
                tags=(row_tag,)
            )
            child_counter += 1

    def sort_master_column(self, col):
        reverse = self.sort_directions.get(col, False)
        self.sort_directions[col] = not reverse
        root_items = self.tree_master.get_children("")
        if not root_items:
            return
        if col == "#0":
            item_list = [(self.tree_master.item(k, "text").strip(), k) for k in root_items]
        else:
            item_list = [(self.tree_master.set(k, col), k) for k in root_items]
        item_list.sort(key=lambda t: t[0], reverse=reverse)
        for index, (_, k) in enumerate(item_list):
            self.tree_master.move(k, "", index)

    def expand_all_master(self):
        for item in self.tree_master.get_children(""):
            self.tree_master.item(item, open=True)

    def collapse_all_master(self):
        for item in self.tree_master.get_children(""):
            self.tree_master.item(item, open=False)

    def reset_master_filter(self):
        self.entry_search.delete(0, tk.END)
        self.combo_level.set("Tüm Seviyeler")
        self.combo_filter_ver.set("Tüm Versiyonlar")
        self.refresh_master_table()

    def copy_selected_master_sn(self, event=None):
        sel = self.tree_master.selection()
        if not sel:
            return
        clean_sn = self._extract_sn_from_tree_item(sel[0])
        self.clipboard_clear()
        self.clipboard_append(clean_sn)
        messagebox.showinfo("Kopyalandı", f"Panoya kopyalandı:\n{clean_sn}")

    def clear_master_records(self):
        records = self.db.query_master_log()
        if not records:
            messagebox.showinfo("Bilgi", "Master kütük zaten boş.")
            return
        impact = {
            "total": len(records),
            "main_sets": sum(1 for r in records if "Ana Set" in (r[2] or "")),
            "sub_parts": sum(1 for r in records if "Ana Set" not in (r[2] or "")),
            "serials": [r[6] for r in records]
        }
        guard = self._confirm_deletion_with_guard(self, impact, title="Tüm Kütüğü Temizle", ask_cascade=False)
        if not guard["confirmed"]:
            return
        self.db.clear_master_log(operator="Admin")
        self.refresh_master_table()
        messagebox.showinfo("Temizlendi", "Kütük sıfırlandı ve arşive taşındı.")

    def export_master_csv(self):
        records = self.db.query_master_log()
        if not records:
            messagebox.showwarning("Uyarı", "Kütük boş.")
            return
        path = filedialog.asksaveasfilename(
            defaultextension=".csv", filetypes=[("CSV Dosyası", "*.csv")],
            initialfile=f"Master_Seri_Kutuk_{datetime.datetime.now().strftime('%Y%m%d_%H%M')}.csv"
        )
        if not path:
            return
        with open(path, "w", newline="", encoding="utf-8-sig") as f:
            writer = csv.writer(f, delimiter=";")
            writer.writerow(["Tarih", "Is Emri", "Hiyerarsi", "Versiyon", "Urun Kodu", "Parca Adi", "Seri Numarasi", "Ana Seri No", "Cihaz ID", "Not"])
            for r in records:
                clean_part = strip_trailing_code(r[5], r[4])
                writer.writerow([r[0], r[1], r[2], r[3], r[4], clean_part, r[6], r[7], r[8], r[9]])
        messagebox.showinfo("Başarılı", "Dosya kaydedildi.")

    def load_products_to_dropdowns(self, select_code=None):
        products = self.db.get_products()
        items = [f"{p[0]} - {p[1]}" for p in products]
        self.combo_prod_tab1["values"] = items
        self.combo_prod_tab2["values"] = items

        if items:
            target_idx = 0
            if select_code:
                for i, p in enumerate(products):
                    if p[0] == select_code:
                        target_idx = i
                        break
            self.combo_prod_tab1.current(target_idx)
            self.combo_prod_tab2.current(target_idx)
            self.current_product_code = products[target_idx][0]
            self.refresh_product_views()
        else:
            self.current_product_code = None

    def on_tab1_product_change(self, event=None):
        sel = self.combo_prod_tab1.get()
        if sel:
            self.current_product_code = sel.split(" - ")[0]
            self.combo_prod_tab2.set(sel)
            self.refresh_product_views()

    def on_tab2_product_change(self, event=None):
        sel = self.combo_prod_tab2.get()
        if sel:
            self.current_product_code = sel.split(" - ")[0]
            self.combo_prod_tab1.set(sel)
            self.refresh_product_views()

    def refresh_product_views(self):
        prod = self.db.get_product(self.current_product_code)
        if not prod:
            return

        p_code, p_name, pattern, counter, id_pool_code, active_ver, alpha_l, img_path = (
            prod[0], prod[1], prod[2], prod[3], prod[4], prod[5], prod[6], prod[7]
        )
        self.render_product_image(img_path)

        pool = self.db.get_id_pool(id_pool_code)
        if pool:
            p_pat, p_cnt, p_dir, p_mod, p_str, p_dig, p_ua, p_al = (
                pool[2], pool[3], pool[4], pool[7], pool[8], pool[9], pool[10], pool[11]
            )
            dir_sign = 1 if "Artan" in p_dir else -1
            sample_id = SerialEngine.format_id_value(
                p_pat, p_cnt, digits=p_dig, use_alpha=bool(p_ua), alpha_letter=p_al, alpha_steps=0, dir_sign=dir_sign
            )
            self.lbl_t1_pool_name.config(text=f"Bağlı ID Havuzu: {pool[1]}")
            self.lbl_t1_pool_mode.config(text=f"Mod: {'Set Adımlı' if p_mod == 'Set Adımlı Blok' else 'Doğrusal'}")
            self.lbl_t1_pool_next.config(text=f"Sıradaki ID: {sample_id}")
        else:
            self.lbl_t1_pool_name.config(text="Bağlı ID Havuzu: Yok")
            self.lbl_t1_pool_mode.config(text="Mod: -")
            self.lbl_t1_pool_next.config(text="Sıradaki ID: -")

        self.lbl_t1_format.config(text=f"Seri Maskesi: {pattern}")
        self.lbl_t1_next.config(
            text=f"Sıradaki Seri: {SerialEngine.parse_pattern(pattern, counter, device_id='', version=active_ver or '', alpha_letter=alpha_l)}"
        )

        self.combo_prod_version.set(str(active_ver or ""))
        self.update_version_description()

        self.entry_prod_name.delete(0, tk.END)
        self.entry_prod_name.insert(0, p_name or "")

        self.entry_prod_code.delete(0, tk.END)
        self.entry_prod_code.insert(0, p_code or "")

        self.entry_pattern.delete(0, tk.END)
        self.entry_pattern.insert(0, pattern)
        self.entry_pattern_ver.delete(0, tk.END)
        self.entry_pattern_ver.insert(0, str(active_ver or ""))

        self.entry_counter.delete(0, tk.END)
        self.entry_counter.insert(0, str(counter))
        self.combo_prod_alpha.set(str(alpha_l or "A"))

        if pool:
            for item in self.combo_product_pool["values"]:
                if item.startswith(id_pool_code):
                    self.combo_product_pool.set(item)
                    break
        else:
            self.combo_product_pool.current(0)

        self.update_tab2_preview()
        self.render_sub_items_list()

    def update_tab2_preview(self):
        pattern = self.entry_pattern.get().strip()
        ver = self.entry_pattern_ver.get().strip()
        alpha_l = self.combo_prod_alpha.get() or "A"
        try:
            cnt = int(self.entry_counter.get().strip())
        except ValueError:
            cnt = 1

        pool_sel = self.combo_product_pool.get()
        p_code = pool_sel.split(" - ")[0] if pool_sel and not pool_sel.startswith("YOK") else None
        pool = self.db.get_id_pool(p_code) if p_code else None

        if pool:
            p_pat, p_cnt, p_dir, p_mod, p_str, p_dig, p_ua, p_al = (
                pool[2], pool[3], pool[4], pool[7], pool[8], pool[9], pool[10], pool[11]
            )
            dir_sign = 1 if "Artan" in p_dir else -1
            step2 = p_str if p_mod == "Set Adımlı Blok" else 1
            id1 = SerialEngine.format_id_value(p_pat, p_cnt, digits=p_dig, use_alpha=bool(p_ua), alpha_letter=p_al, alpha_steps=0, dir_sign=dir_sign)
            id2 = SerialEngine.format_id_value(p_pat, p_cnt + (step2 * dir_sign), digits=p_dig, use_alpha=bool(p_ua), alpha_letter=p_al, alpha_steps=step2, dir_sign=dir_sign)
        else:
            id1, id2 = "-", "-"

        s1 = SerialEngine.parse_pattern(pattern, cnt, device_id="", version=ver, alpha_letter=alpha_l, alpha_steps=0)
        s2 = SerialEngine.parse_pattern(pattern, cnt + 1, device_id="", version=ver, alpha_letter=alpha_l, alpha_steps=1)
        self.lbl_t2_preview.config(text=f"1: {s1}  [ID: {id1} | Ver: {ver or '-'}]\n2: {s2}  [ID: {id2} | Ver: {ver or '-'}]")

    def insert_token(self, token):
        self.entry_pattern.insert(tk.INSERT, token)
        self.update_tab2_preview()

    def save_current_product_details(self):
        if not self.current_product_code:
            return
        new_code = self.entry_prod_code.get().strip().upper()
        new_name = self.entry_prod_name.get().strip()
        pattern = self.entry_pattern.get().strip()
        active_ver = self.entry_pattern_ver.get().strip()
        alpha_l = self.combo_prod_alpha.get() or "A"

        if not new_code or not new_name:
            messagebox.showerror("Hata", "Ürün kodu ve adı boş bırakılamaz.")
            return

        try:
            cnt = int(self.entry_counter.get().strip())
        except ValueError:
            messagebox.showerror("Hata", "Sayaç sayı olmalıdır.")
            return

        pool_sel = self.combo_product_pool.get()
        pool_code = pool_sel.split(" - ")[0] if pool_sel and not pool_sel.startswith("YOK") else "YOK"

        try:
            saved_code = self.db.update_product_details(
                self.current_product_code, new_code, new_name, pattern, cnt, pool_code, active_ver, alpha_l
            )
        except sqlite3.IntegrityError as e:
            messagebox.showerror("Hata", str(e))
            return

        self.current_product_code = saved_code
        self.load_products_to_dropdowns(select_code=saved_code)
        messagebox.showinfo("Başarılı", "Ürün kartı kaydedildi.")

    def render_sub_items_list(self):
        for widget in self.sub_scroll_frame.winfo_children():
            widget.destroy()

        self.sub_entry_widgets.clear()
        subs = self.db.get_subs(self.current_product_code)

        if not subs:
            tk.Label(self.sub_scroll_frame, text="Tanımlı alt bileşen yok.", font=("Segoe UI", 10, "italic"), bg="#ffffff", fg="#64748b").pack(pady=20)
            return

        for idx, sub in enumerate(subs):
            s_id, s_name, s_pcode, s_pat, s_cnt, s_qty, s_alpha = sub
            box = tk.LabelFrame(self.sub_scroll_frame, text=f" Alt Parça #{idx+1} ", font=("Segoe UI", 9, "bold"), bg="#f8fafc", padx=10, pady=10)
            box.pack(fill=tk.X, pady=6, padx=4)

            f1 = tk.Frame(box, bg="#f8fafc")
            f1.pack(fill=tk.X, pady=(0, 6))

            tk.Label(f1, text="Kod:", font=("Segoe UI", 9, "bold"), fg="#0891b2", bg="#f8fafc").pack(side=tk.LEFT)
            ent_pcode = ttk.Entry(f1, width=10, font=("Segoe UI", 9, "bold"))
            ent_pcode.insert(0, s_pcode or "-")
            ent_pcode.pack(side=tk.LEFT, padx=(4, 10))

            tk.Label(f1, text="Parça Adı:", font=("Segoe UI", 9, "bold"), bg="#f8fafc").pack(side=tk.LEFT)
            ent_name = ttk.Entry(f1, width=22, font=("Segoe UI", 9))
            ent_name.insert(0, s_name)
            ent_name.pack(side=tk.LEFT, padx=(4, 10))

            tk.Label(f1, text="Adet:", font=("Segoe UI", 9, "bold"), fg="#2563eb", bg="#f8fafc").pack(side=tk.LEFT)
            ent_qty = ttk.Spinbox(f1, from_=1, to=50, width=4, font=("Segoe UI", 9))
            ent_qty.set(s_qty or 1)
            ent_qty.pack(side=tk.LEFT, padx=(4, 6))

            tk.Button(f1, text="Sil", font=("Segoe UI", 8), bg="#fee2e2", fg="#b91c1c", relief=tk.FLAT, command=lambda i=s_id: self.delete_sub_item(i)).pack(side=tk.RIGHT)

            f2 = tk.Frame(box, bg="#f8fafc")
            f2.pack(fill=tk.X)

            tk.Label(f2, text="Şablon:", font=("Segoe UI", 9, "bold"), bg="#f8fafc").pack(side=tk.LEFT)
            ent_pat = ttk.Entry(f2, width=28, font=("Consolas", 10))
            ent_pat.insert(0, s_pat)
            ent_pat.pack(side=tk.LEFT, padx=(4, 10))

            tk.Label(f2, text="Sayaç:", font=("Segoe UI", 9, "bold"), bg="#f8fafc").pack(side=tk.LEFT)
            ent_cnt = ttk.Entry(f2, width=7, font=("Segoe UI", 9))
            ent_cnt.insert(0, str(s_cnt))
            ent_cnt.pack(side=tk.LEFT, padx=(4, 10))

            tk.Label(f2, text="Harf:", font=("Segoe UI", 9, "bold"), fg="#7c3aed", bg="#f8fafc").pack(side=tk.LEFT)
            ent_alpha = ttk.Combobox(f2, state="readonly", width=4, font=("Consolas", 9, "bold"), values=list(ALPHABET_POOL))
            ent_alpha.set(s_alpha or "A")
            ent_alpha.pack(side=tk.LEFT, padx=2)

            self.sub_entry_widgets.append({
                "id": s_id, "pcode": ent_pcode, "name": ent_name,
                "pattern": ent_pat, "counter": ent_cnt, "qty": ent_qty, "alpha": ent_alpha
            })

    def save_all_sub_items(self):
        if not self.sub_entry_widgets:
            return
        for w in self.sub_entry_widgets:
            s_id = w["id"]
            pcode = w["pcode"].get().strip() or "-"
            name = w["name"].get().strip()
            pattern = w["pattern"].get().strip()
            alpha_l = w["alpha"].get() or "A"
            try:
                counter = int(w["counter"].get().strip())
                qty = int(w["qty"].get().strip())
            except ValueError:
                messagebox.showerror("Hata", f"'{name}' parçasının sayaç ve adet değerleri tam sayı olmalıdır.")
                return
            self.db.update_sub_item(s_id, name, pcode, pattern, counter, qty, alpha_l)
        self.refresh_product_views()
        messagebox.showinfo("Başarılı", "Alt parçalar kaydedildi.")

    def add_new_sub_item(self):
        if not self.current_product_code:
            return
        self.db.add_sub(self.current_product_code, "Yeni Modül", "MOD", "[ANA_SN]-M[SAYAC:2]", counter=1, qty=1, alpha_letter="A")
        self.render_sub_items_list()

    def delete_sub_item(self, sub_id):
        if messagebox.askyesno("Onay", "Bu bileşeni silmek istiyor musunuz?"):
            self.db.delete_sub(sub_id)
            self.render_sub_items_list()

    def open_new_product_dialog(self):
        dlg = tk.Toplevel(self)
        dlg.title("Yeni Ürün Tanımla")
        dlg.geometry("420x310")
        dlg.resizable(False, False)
        dlg.grab_set()

        tk.Label(dlg, text="Ürün Kodu:", font=("Segoe UI", 10, "bold")).pack(anchor=tk.W, padx=20, pady=(12, 2))
        e_code = ttk.Entry(dlg, font=("Segoe UI", 10))
        e_code.pack(fill=tk.X, padx=20)

        tk.Label(dlg, text="Ürün Adı:", font=("Segoe UI", 10, "bold")).pack(anchor=tk.W, padx=20, pady=(6, 2))
        e_name = ttk.Entry(dlg, font=("Segoe UI", 10))
        e_name.pack(fill=tk.X, padx=20)

        tk.Label(dlg, text="Versiyon:", font=("Segoe UI", 10, "bold"), fg="#2563eb").pack(anchor=tk.W, padx=20, pady=(6, 2))
        e_ver = ttk.Entry(dlg, font=("Segoe UI", 10))
        e_ver.pack(fill=tk.X, padx=20)

        tk.Label(dlg, text="Seri Maskesi:", font=("Segoe UI", 10, "bold")).pack(anchor=tk.W, padx=20, pady=(6, 2))
        e_pat = ttk.Entry(dlg, font=("Consolas", 10))
        e_pat.pack(fill=tk.X, padx=20)

        def save_new():
            c = e_code.get().strip().upper()
            n = e_name.get().strip()
            p = e_pat.get().strip()
            v = e_ver.get().strip()
            if not c or not n or not p:
                messagebox.showerror("Hata", "Tüm alanları doldurun.", parent=dlg)
                return
            try:
                self.db.add_product(c, n, p, id_pool_code="YOK", active_version=v, alpha_letter="A", image_path="")
                dlg.destroy()
                self.load_products_to_dropdowns(select_code=c)
            except sqlite3.IntegrityError:
                messagebox.showerror("Hata", f"'{c}' kodu zaten mevcut!", parent=dlg)

        tk.Button(dlg, text="Kaydet", font=("Segoe UI", 10, "bold"), bg="#16a34a", fg="#ffffff", relief=tk.FLAT, pady=8, cursor="hand2", command=save_new).pack(fill=tk.X, padx=20, pady=(14, 0))

    def delete_current_product(self):
        if not self.current_product_code:
            return
        if messagebox.askyesno("Onay", f"'{self.current_product_code}' ürününü ve bağlı parçalarını silmek istiyor musunuz?"):
            self.db.delete_product(self.current_product_code)
            self.load_products_to_dropdowns()

    def generate_batch(self):
        prod = self.db.get_product(self.current_product_code)
        if not prod:
            return

        try:
            qty = int(self.spin_qty.get().strip())
        except ValueError:
            messagebox.showerror("Hata", "Miktar sayı olmalıdır.")
            return

        wo = self.entry_wo.get().strip() or "-"
        prod_version = self.combo_prod_version.get().strip()
        batch_note = self.entry_batch_note.get().strip()
        operator = "Admin"
        now_str = datetime.datetime.now().strftime("%d.%m.%Y")

        p_code = prod[0]
        p_pattern = prod[2]
        parent_cnt = prod[3]
        pool_code = prod[4]
        parent_alpha = prod[6] or "A"

        pool = self.db.get_id_pool(pool_code) if pool_code != "YOK" else None
        subs = self.db.get_subs(self.current_product_code)
        sub_state = {s[0]: {"cnt": s[4], "alpha": s[6] or "A", "steps": 0} for s in subs}

        simulated_set_ids = []
        new_pool_counter = None
        new_pool_alpha = None

        if pool:
            p_pat, pool_cnt, p_dir, p_mod, p_str, p_dig, p_ua, p_al = (
                pool[2], pool[3], pool[4], pool[7], pool[8], pool[9], pool[10], pool[11]
            )
            dir_sign = 1 if "Artan" in p_dir else -1
            use_alpha_pool = bool(p_ua)

            for set_idx in range(qty):
                step_delta = (set_idx * p_str) if p_mod == "Set Adımlı Blok" else set_idx
                if use_alpha_pool:
                    gen_id = SerialEngine.format_id_value(
                        p_pat, pool_cnt, digits=p_dig, use_alpha=True,
                        alpha_letter=p_al, alpha_steps=step_delta, dir_sign=dir_sign
                    )
                else:
                    val = pool_cnt + (step_delta * dir_sign)
                    gen_id = SerialEngine.format_id_value(p_pat, val, digits=p_dig, use_alpha=False, dir_sign=dir_sign)

                collision = self.db.check_device_id_collision(gen_id)
                if collision:
                    messagebox.showerror("Çakışma", f"'{gen_id}' Cihaz ID'si daha önce kullanılmış!")
                    return
                simulated_set_ids.append(gen_id)

            total_step = (qty * p_str) if p_mod == "Set Adımlı Blok" else qty
            if use_alpha_pool:
                new_pool_alpha, new_pool_counter, _ = SerialEngine.advance_alpha_counter(
                    p_al, pool_cnt, digits=p_dig, steps=total_step * dir_sign
                )
            else:
                new_pool_counter = pool_cnt + (total_step * dir_sign)

        batch_records = []
        parent_alpha_steps = 0

        for set_idx in range(qty):
            current_dev_id = simulated_set_ids[set_idx] if pool else "-"

            parent_sn = SerialEngine.parse_pattern(
                p_pattern, parent_cnt, device_id="",
                version=prod_version, alpha_letter=parent_alpha, alpha_steps=parent_alpha_steps
            )

            batch_records.append({
                "created_at": now_str, "work_order": wo, "operator": operator,
                "level": "Ana Set (L0)", "version": prod_version, "product_code": p_code,
                "part_name": prod[1], "serial_no": parent_sn, "parent_sn": "-",
                "device_id": current_dev_id, "notes": batch_note
            })

            for s in subs:
                s_id, s_name, s_pcode, s_pat, _, s_qty, _ = s
                qty_needed = s_qty if s_qty and s_qty > 0 else 1

                for _q in range(qty_needed):
                    current_sc = sub_state[s_id]["cnt"]
                    current_sa = sub_state[s_id]["alpha"]
                    current_st = sub_state[s_id]["steps"]

                    sub_sn = SerialEngine.parse_pattern(
                        s_pat, current_sc, parent_sn=parent_sn, device_id="",
                        version=prod_version, alpha_letter=current_sa, alpha_steps=current_st
                    )

                    batch_records.append({
                        "created_at": now_str, "work_order": wo, "operator": operator,
                        "level": "Alt Parça (L1)", "version": prod_version, "product_code": s_pcode or p_code,
                        "part_name": s_name, "serial_no": sub_sn, "parent_sn": parent_sn,
                        "device_id": "-", "notes": batch_note
                    })
                    sub_state[s_id]["cnt"] += 1
                    sub_state[s_id]["steps"] += 1

            parent_cnt += 1
            parent_alpha_steps += 1

        m_alpha = re.search(r"\[HARF_SAYAC:(\d+)\]", p_pattern)
        if m_alpha:
            p_dig_s = int(m_alpha.group(1))
            final_p_alpha, final_p_cnt, _ = SerialEngine.advance_alpha_counter(
                parent_alpha, prod[3], digits=p_dig_s, steps=qty
            )
            parent_cnt = final_p_cnt
        else:
            final_p_alpha = parent_alpha

        updated_subs = []
        for s in subs:
            s_id = s[0]
            s_pat = s[3]
            s_orig_cnt = s[4]
            s_orig_alpha = s[6] or "A"
            total_produced_sub = sub_state[s_id]["steps"]

            m_s_alpha = re.search(r"\[HARF_SAYAC:(\d+)\]", s_pat)
            if m_s_alpha:
                s_dig_s = int(m_s_alpha.group(1))
                final_sa, final_sc, _ = SerialEngine.advance_alpha_counter(
                    s_orig_alpha, s_orig_cnt, digits=s_dig_s, steps=total_produced_sub
                )
                updated_subs.append((s_id, final_sc, final_sa))
            else:
                updated_subs.append((s_id, sub_state[s_id]["cnt"], s_orig_alpha))

        try:
            self.db.insert_batch(
                batch_records, self.current_product_code, parent_cnt, final_p_alpha,
                updated_subs, pool_code, new_pool_counter, new_pool_alpha
            )
        except sqlite3.IntegrityError as e:
            messagebox.showerror("Hata", f"Bu seri numarası veritabanında mevcut!\n{e}")
            return

        self.last_batch_records = batch_records
        self.render_batch_table()
        self.load_id_pools_to_dropdowns()
        self.refresh_product_views()
        self.refresh_master_table()
        messagebox.showinfo("Başarılı", f"{len(batch_records)} adet seri numarası kütüğe işlendi.")

    def render_batch_table(self):
        for row in self.tree_batch.get_children():
            self.tree_batch.delete(row)
        for r in self.last_batch_records:
            clean_part = strip_trailing_code(r["part_name"], r["product_code"]) or "-"
            self.tree_batch.insert("", tk.END, values=(r["level"], r["version"] or "-", r["product_code"], clean_part, r["serial_no"], r["device_id"], r["parent_sn"], r.get("notes", "") or "-"))

    def copy_batch_clipboard(self):
        if not self.last_batch_records:
            return
        lines = ["Hiyerarşi\tVersiyon\tÜrün Kodu\tParça / Modül Adı\tSeri Numarası\tCihaz ID\tAna Seri No\tAçıklama / Proje Notu"]
        for r in self.last_batch_records:
            clean_part = strip_trailing_code(r["part_name"], r["product_code"]) or "-"
            lines.append(f"{r['level']}\t{r['version']}\t{r['product_code']}\t{clean_part}\t{r['serial_no']}\t{r['device_id']}\t{r['parent_sn']}\t{r.get('notes', '')}")
        self.clipboard_clear()
        self.clipboard_append("\n".join(lines))
        messagebox.showinfo("Bilgi", "Parti listesi panoya kopyalandı.")

    def export_batch_csv(self):
        if not self.last_batch_records:
            return
        path = filedialog.asksaveasfilename(
            defaultextension=".csv", filetypes=[("CSV Dosyası", "*.csv")],
            initialfile=f"Parti_Seri_No_{datetime.datetime.now().strftime('%Y%m%d_%H%M')}.csv"
        )
        if not path:
            return
        with open(path, "w", newline="", encoding="utf-8-sig") as f:
            writer = csv.writer(f, delimiter=";")
            writer.writerow(["Tarih", "Is Emri", "Hiyerarsi", "Versiyon", "Urun Kodu", "Parca Adi", "Seri Numarasi", "Cihaz ID", "Ana Seri No", "Not"])
            for r in self.last_batch_records:
                clean_part = strip_trailing_code(r["part_name"], r["product_code"]) or "-"
                writer.writerow([r["created_at"], r["work_order"], r["level"], r["version"], r["product_code"], clean_part, r["serial_no"], r["device_id"], r["parent_sn"], r.get("notes", "")])
        messagebox.showinfo("Başarılı", "Dosya kaydedildi.")


if __name__ == "__main__":
    app = IndustrialSerialManagerApp()
    def clean_exit():
        app.destroy()
        os._exit(0)
    app.protocol("WM_DELETE_WINDOW", clean_exit)
    app.mainloop()
