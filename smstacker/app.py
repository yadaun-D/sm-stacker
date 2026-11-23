import json
import re
import shutil
import uuid
import tkinter as tk
from pathlib import Path
from tkinter import ttk, filedialog, messagebox
from typing import Optional

from PIL import ImageTk

from .constants import BASE_BLOCKS, LOGIC_GATE_UUID, LOGIC_MODES
from .loader import SMDataLoader
from .paths import find_steam_paths
from .scanner import BinaryFieldScanner
from .utils import flatten_dict, parse_typed_value, set_nested_value, strip_json_comments
from .viewer_gl import make_3d_viewer


class SMStackerApp(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Scrap Mechanic Blueprint Stacker & Field Editor")
        self.geometry("1240x830")

        game_dir, bp_dir = find_steam_paths()
        self.game_dir_var = tk.StringVar(value=str(game_dir) if game_dir else "")
        self.bp_dir_var = tk.StringVar(value=str(bp_dir) if bp_dir else "")

        self.loader: Optional[SMDataLoader] = None
        self.bin_scanner: Optional[BinaryFieldScanner] = None
        self.filtered_uuids = []
        self.selected_uuid = None
        self.current_tk_icon = None
        self.existing_bps = {}
        self.current_lua_path: Optional[Path] = None
        self.field_meta = {}

        self._build_ui()
        if game_dir:
            self.after(100, self.reload_game_data)

    def _build_ui(self):
        path_frame = ttk.LabelFrame(self, text="Пути Scrap Mechanic (автопоиск: Windows / Linux Steam / Flatpak Proton)", padding=8)
        path_frame.pack(fill="x", padx=8, pady=6)

        ttk.Label(path_frame, text="Папка игры:").grid(row=0, column=0, sticky="w")
        ttk.Entry(path_frame, textvariable=self.game_dir_var, width=75).grid(row=0, column=1, padx=5, sticky="ew")
        ttk.Button(path_frame, text="Обзор...", command=self._browse_game).grid(row=0, column=2, padx=2)
        ttk.Button(path_frame, text="Загрузить базу", command=self.reload_game_data).grid(row=0, column=3, padx=4)

        ttk.Label(path_frame, text="Папка Blueprints:").grid(row=1, column=0, sticky="w", pady=(4, 0))
        ttk.Entry(path_frame, textvariable=self.bp_dir_var, width=75).grid(row=1, column=1, padx=5, pady=(4, 0), sticky="ew")
        ttk.Button(path_frame, text="Обзор...", command=self._browse_bp).grid(row=1, column=2, padx=2, pady=(4, 0))
        path_frame.columnconfigure(1, weight=1)

        paned = ttk.PanedWindow(self, orient="horizontal")
        paned.pack(fill="both", expand=True, padx=8, pady=4)

        # Левая панель: сверху список деталей, снизу 3D View
        left_frame = ttk.Frame(paned, padding=4)
        paned.add(left_frame, weight=1)

        search_row = ttk.Frame(left_frame)
        search_row.pack(fill="x", pady=(0, 4))
        ttk.Label(search_row, text="Поиск:").pack(side="left")
        self.search_var = tk.StringVar()
        self.search_var.trace_add("write", lambda *_: self._refresh_list())
        ttk.Entry(search_row, textvariable=self.search_var).pack(side="left", fill="x", expand=True, padx=4)
        self.liftable_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(
            search_row,
            text="Только для копипасты в Выживании (Lift)",
            variable=self.liftable_var,
            command=self._refresh_list,
        ).pack(side="left", padx=(6, 0))

        mode_row = ttk.Frame(left_frame)
        mode_row.pack(fill="x", pady=(0, 4))
        ttk.Label(mode_row, text="Доступен в режиме:").pack(side="left")
        self.mode_var = tk.StringVar(value="all")
        mode_combo = ttk.Combobox(
            mode_row,
            textvariable=self.mode_var,
            state="readonly",
            values=["all", "survival", "creative", "challenge"],
            width=12,
        )
        mode_combo.pack(side="left", padx=4)
        mode_combo.bind("<<ComboboxSelected>>", lambda *_: self._refresh_list())

        self.cat_var = tk.StringVar(value="all")
        cat_combo = ttk.Combobox(
            left_frame,
            textvariable=self.cat_var,
            state="readonly",
            values=["all", "thruster", "container", "interactive", "part", "block"],
        )
        cat_combo.pack(fill="x", pady=(0, 4))
        cat_combo.bind("<<ComboboxSelected>>", lambda *_: self._refresh_list())

        list_box_frame = ttk.Frame(left_frame)
        list_box_frame.pack(fill="both", expand=True)
        list_scroll = ttk.Scrollbar(list_box_frame)
        list_scroll.pack(side="right", fill="y")
        self.listbox = tk.Listbox(list_box_frame, yscrollcommand=list_scroll.set, width=38)
        self.listbox.pack(fill="both", expand=True)
        list_scroll.config(command=self.listbox.yview)
        self.listbox.bind("<<ListboxSelect>>", self._on_select_item)

        view3d_frame = ttk.LabelFrame(left_frame, text="3D View выбранного блока", padding=4)
        view3d_frame.pack(fill="x", pady=(6, 0))
        self.viewer3d = make_3d_viewer(view3d_frame, width=300, height=230)
        self.viewer3d.pack(fill="both", expand=True)

        # Правая панель
        right_frame = ttk.Frame(paned, padding=4)
        paned.add(right_frame, weight=3)

        preview_frame = ttk.LabelFrame(right_frame, text="Выбранный объект", padding=8)
        preview_frame.pack(fill="x", pady=(0, 6))

        self.icon_label = ttk.Label(preview_frame, text="[Нет иконки]", width=14, anchor="center")
        self.icon_label.pack(side="left", padx=(0, 12))

        info_col = ttk.Frame(preview_frame)
        info_col.pack(side="left", fill="both", expand=True)
        self.item_title_lbl = ttk.Label(info_col, text="Выберите деталь слева", font=("TkDefaultFont", 11, "bold"))
        self.item_title_lbl.pack(anchor="w")
        self.item_uuid_lbl = ttk.Label(info_col, text="UUID: -")
        self.item_uuid_lbl.pack(anchor="w")
        self.item_file_lbl = ttk.Label(info_col, text="Файл: -")
        self.item_file_lbl.pack(anchor="w")
        self.item_lift_lbl = ttk.Label(info_col, text="Копипаста через Lift: -")
        self.item_lift_lbl.pack(anchor="w")

        self.notebook = ttk.Notebook(right_frame)
        self.notebook.pack(fill="both", expand=True)

        self._build_blueprint_tab()
        self._build_fields_tab()
        self._build_raw_config_tab()

    def _build_blueprint_tab(self):
        tab = ttk.Frame(self.notebook, padding=10)
        self.notebook.add(tab, text="1. Генератор схемы (Настакивание + Logic Gate)")

        target_frame = ttk.LabelFrame(tab, text="Куда сохранять (перезапись работает без перезахода в игру)", padding=6)
        target_frame.pack(fill="x", pady=(0, 8))

        self.target_bp_var = tk.StringVar(value="[Создать новую схему]")
        self.target_bp_combo = ttk.Combobox(
            target_frame,
            textvariable=self.target_bp_var,
            state="readonly",
            values=["[Создать новую схему]"],
        )
        self.target_bp_combo.pack(side="left", fill="x", expand=True, padx=(0, 6))
        ttk.Button(target_frame, text="Обновить список", command=self._refresh_existing_blueprints).pack(side="right")

        form = ttk.Frame(tab)
        form.pack(fill="x")

        ttk.Label(form, text="Название новой схемы:").grid(row=0, column=0, sticky="w", pady=3)
        self.bp_name_var = tk.StringVar(value="Stacked_Thrusters_Auto")
        ttk.Entry(form, textvariable=self.bp_name_var, width=35).grid(row=0, column=1, sticky="w", padx=6)

        ttk.Label(form, text="Количество настаканных копий:").grid(row=1, column=0, sticky="w", pady=3)
        self.stack_count_var = tk.IntVar(value=10)
        ttk.Spinbox(form, from_=1, to=500, textvariable=self.stack_count_var, width=10).grid(row=1, column=1, sticky="w", padx=6)

        ttk.Label(form, text="Базовый блок крепления:").grid(row=2, column=0, sticky="w", pady=3)
        self.base_block_var = tk.StringVar(value="Metal Block 1")
        ttk.Combobox(form, textvariable=self.base_block_var, state="readonly", values=list(BASE_BLOCKS.keys()), width=25).grid(
            row=2, column=1, sticky="w", padx=6
        )

        self.use_gate_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(form, text="Добавить 1 Logic Gate и подключить ко всем копиям", variable=self.use_gate_var).grid(
            row=3, column=0, columnspan=2, sticky="w", pady=4
        )

        ttk.Label(form, text="Режим Logic Gate:").grid(row=4, column=0, sticky="w", pady=3)
        self.gate_mode_var = tk.StringVar(value="OR (1)")
        ttk.Combobox(form, textvariable=self.gate_mode_var, state="readonly", values=list(LOGIC_MODES.keys()), width=15).grid(
            row=4, column=1, sticky="w", padx=6
        )

        ttk.Label(form, text="Уровень в controller.level (для движков, -1 = не задавать):").grid(row=5, column=0, sticky="w", pady=3)
        self.bp_level_var = tk.IntVar(value=-1)
        ttk.Spinbox(form, from_=-1, to=20, textvariable=self.bp_level_var, width=10).grid(row=5, column=1, sticky="w", padx=6)

        ttk.Label(form, text="Цвет деталей (HEX без #):").grid(row=6, column=0, sticky="w", pady=3)
        self.color_var = tk.StringVar(value="CB0A00")
        ttk.Entry(form, textvariable=self.color_var, width=12).grid(row=6, column=1, sticky="w", padx=6)

        ttk.Label(tab, text="Поля controller для этой схемы (сюда добавляются поля со вкладки 2):").pack(anchor="w", pady=(10, 2))
        self.extra_ctrl_text = tk.Text(tab, height=6)
        self.extra_ctrl_text.pack(fill="x")
        self.extra_ctrl_text.insert("1.0", "{}")

        ttk.Button(
            tab,
            text="Записать схему (создать или перезаписать выбранную)",
            command=self._generate_blueprint,
        ).pack(pady=12, ipadx=12, ipady=6)

        self._refresh_existing_blueprints()

    def _build_fields_tab(self):
        tab = ttk.Frame(self.notebook, padding=10)
        self.notebook.add(tab, text="2. Поля предмета (ShapeSet / Lua / Бинарник)")

        bin_bar = ttk.Frame(tab)
        bin_bar.pack(fill="x", pady=(0, 6))
        ttk.Button(bin_bar, text="Сканировать бинарник (ScrapMechanic.exe)", command=self._scan_binary).pack(side="left", padx=(0, 8))
        ttk.Label(bin_bar, text="Фильтр полей из .exe:").pack(side="left")
        self.bin_filter_var = tk.StringVar()
        self.bin_filter_var.trace_add("write", lambda *_: self._refresh_current_fields())
        ttk.Entry(bin_bar, textvariable=self.bin_filter_var, width=22).pack(side="left", padx=4)

        ttk.Label(
            tab,
            text="Найденные поля выбранного предмета из .shapeset/.json, .lua и ScrapMechanic.exe:",
        ).pack(anchor="w", pady=(0, 4))

        tree_frame = ttk.Frame(tab)
        tree_frame.pack(fill="both", expand=True)

        scroll = ttk.Scrollbar(tree_frame)
        scroll.pack(side="right", fill="y")

        self.fields_tree = ttk.Treeview(
            tree_frame,
            columns=("source", "field", "value"),
            show="headings",
            yscrollcommand=scroll.set,
        )
        self.fields_tree.heading("source", text="Источник")
        self.fields_tree.heading("field", text="Поле (ключ)")
        self.fields_tree.heading("value", text="Текущее значение")
        self.fields_tree.column("source", width=180, anchor="w")
        self.fields_tree.column("field", width=250, anchor="w")
        self.fields_tree.column("value", width=190, anchor="w")
        self.fields_tree.pack(fill="both", expand=True)
        scroll.config(command=self.fields_tree.yview)
        self.fields_tree.bind("<<TreeviewSelect>>", self._on_select_field)

        edit_box = ttk.LabelFrame(tab, text="Изменение выбранного поля", padding=8)
        edit_box.pack(fill="x", pady=(8, 0))

        row1 = ttk.Frame(edit_box)
        row1.pack(fill="x", pady=(0, 6))
        ttk.Label(row1, text="Поле:").pack(side="left")
        self.sel_field_key_var = tk.StringVar()
        ttk.Entry(row1, textvariable=self.sel_field_key_var, width=28).pack(side="left", padx=(4, 12))

        ttk.Label(row1, text="Новое значение:").pack(side="left")
        self.sel_field_val_var = tk.StringVar()
        ttk.Entry(row1, textvariable=self.sel_field_val_var, width=18).pack(side="left", padx=4)

        row2 = ttk.Frame(edit_box)
        row2.pack(fill="x")
        ttk.Button(
            row2,
            text="1) Вставить это поле в схему (controller на вкладке 1)",
            command=self._apply_field_to_blueprint,
        ).pack(side="left", padx=(0, 8), ipadx=6, ipady=3)

        ttk.Button(
            row2,
            text="2) Патчить глобально в файлах игры (.shapeset / .lua)",
            command=self._apply_field_to_game_files,
        ).pack(side="left", ipadx=6, ipady=3)

    def _build_raw_config_tab(self):
        tab = ttk.Frame(self.notebook, padding=10)
        self.notebook.add(tab, text="3. Глобальные патчи и Raw JSON / Lua")

        quick = ttk.LabelFrame(tab, text="Быстрые глобальные патчи файлов игры (влияют на все схемы, создают .bak)", padding=8)
        quick.pack(fill="x", pady=(0, 8))

        ttk.Label(quick, text="Тяга 1-го уровня (Thruster.lua):").grid(row=0, column=0, sticky="w")
        self.lv1_thrust_var = tk.StringVar(value="10000")
        ttk.Entry(quick, textvariable=self.lv1_thrust_var, width=12).grid(row=0, column=1, padx=5)
        ttk.Button(quick, text="Патчить Thruster.lua (глобально)", command=self._patch_thruster_lua).grid(row=0, column=2, padx=4)

        ttk.Label(quick, text="Слоты в сундуках / контейнерах:").grid(row=1, column=0, sticky="w", pady=(5, 0))
        self.slots_var = tk.IntVar(value=40)
        ttk.Spinbox(quick, from_=1, to=200, textvariable=self.slots_var, width=10).grid(row=1, column=1, padx=5, pady=(5, 0))
        ttk.Button(quick, text="Расширить слоты (глобально)", command=self._patch_containers).grid(
            row=1, column=2, padx=4, pady=(5, 0)
        )

        ttk.Label(tab, text="Сырой JSON выбранного блока из ShapeSet:").pack(anchor="w")
        self.json_editor = tk.Text(tab, height=13)
        self.json_editor.pack(fill="both", expand=True, pady=4)

        btn_row = ttk.Frame(tab)
        btn_row.pack(fill="x")
        ttk.Button(btn_row, text="Сохранить Raw JSON в ShapeSet", command=self._save_selected_json).pack(side="left", padx=(0, 6))
        ttk.Button(btn_row, text="Открыть редактор .lua файлов", command=self._open_lua_dialog).pack(side="left")

    def _browse_game(self):
        d = filedialog.askdirectory(title="Выберите папку Scrap Mechanic")
        if d:
            self.game_dir_var.set(d)
            self.reload_game_data()

    def _browse_bp(self):
        d = filedialog.askdirectory(title="Выберите папку Blueprints")
        if d:
            self.bp_dir_var.set(d)
            self._refresh_existing_blueprints()

    def _refresh_existing_blueprints(self):
        self.existing_bps = {}
        bp_root = Path(self.bp_dir_var.get().strip())
        values = ["[Создать новую схему]"]

        if bp_root.exists():
            found = []
            for folder in bp_root.iterdir():
                if not folder.is_dir() or not (folder / "blueprint.json").exists():
                    continue
                name = folder.name
                desc_file = folder / "description.json"
                if desc_file.exists():
                    try:
                        d = json.loads(desc_file.read_text(encoding="utf-8", errors="ignore"))
                        name = d.get("name") or folder.name
                    except Exception:
                        pass
                label = f"{name}  [{folder.name[:8]}]"
                found.append((name.lower(), label, folder))

            for _, label, folder in sorted(found, key=lambda x: x[0]):
                self.existing_bps[label] = folder
                values.append(label)

        self.target_bp_combo["values"] = values
        if self.target_bp_var.get() not in values:
            self.target_bp_var.set(values[0])

    def reload_game_data(self):
        gdir = Path(self.game_dir_var.get().strip())
        if not gdir.exists():
            messagebox.showerror("Ошибка", f"Папка игры не найдена:\n{gdir}")
            return
        self.loader = SMDataLoader(gdir)
        self.loader.load_all()
        self.bin_scanner = BinaryFieldScanner(gdir)
        self._refresh_list()
        self._refresh_existing_blueprints()
        self.title(f"Scrap Mechanic Stacker — загружено {len(self.loader.items)} объектов")

    def _scan_binary(self):
        if not self.bin_scanner:
            messagebox.showwarning("Внимание", "Сначала загрузите базу игры.")
            return
        if not self.bin_scanner.exe_path:
            p = filedialog.askopenfilename(
                title="Выберите ScrapMechanic.exe",
                filetypes=[("Executable", "*.exe"), ("All", "*.*")],
            )
            if not p:
                return
            count = self.bin_scanner.scan(Path(p))
        else:
            count = self.bin_scanner.scan()
        self._refresh_current_fields()
        messagebox.showinfo(
            "Бинарник просканирован",
            f"Найдено строк-ключей в {self.bin_scanner.exe_path.name}: {count}",
        )

    def _refresh_current_fields(self):
        if self.selected_uuid and self.loader:
            self._populate_fields_table(self.loader.items[self.selected_uuid])

    def _refresh_list(self):
        if not self.loader:
            return
        query = self.search_var.get().strip().lower()
        cat = self.cat_var.get()
        only_liftable = self.liftable_var.get()
        mode = self.mode_var.get()
        self.listbox.delete(0, tk.END)
        self.filtered_uuids.clear()

        for uid, item in sorted(self.loader.items.items(), key=lambda kv: kv[1]["name"].lower()):
            if cat != "all" and item["category"] != cat:
                continue
            if mode != "all" and mode not in item["modes"]:
                continue
            if only_liftable and (not item["liftable"] or "survival" not in item["modes"]):
                continue
            if query and query not in item["name"].lower() and query not in item["raw_name"].lower() and query not in uid:
                continue
            self.filtered_uuids.append(uid)
            self.listbox.insert(tk.END, f"[{item['category']}] {item['name']}")

    def _populate_fields_table(self, item: dict):
        for row_id in self.fields_tree.get_children():
            self.fields_tree.delete(row_id)
        self.field_meta.clear()

        # 1. Поля из .shapeset / .json
        for key, val in flatten_dict(item["data"]):
            tid = self.fields_tree.insert("", tk.END, values=("ShapeSet (.json)", key, str(val)))
            self.field_meta[tid] = {"source": "json", "key": key, "value": val}

        # 2. Поля из связанного .lua файла
        self.current_lua_path = self.loader.find_lua_for_item(item)
        if self.current_lua_path:
            lua_name = self.current_lua_path.name
            for key, val, line_no in self.loader.extract_lua_fields(self.current_lua_path):
                tid = self.fields_tree.insert("", tk.END, values=(f"Lua ({lua_name}:{line_no})", key, val))
                self.field_meta[tid] = {
                    "source": "lua",
                    "key": key,
                    "value": val,
                    "line_no": line_no,
                    "lua_path": self.current_lua_path,
                }

        # 3. Поля из бинарника ScrapMechanic.exe
        if self.bin_scanner and self.bin_scanner.all_strings:
            bin_fields = self.bin_scanner.get_fields_for_item(item, self.bin_filter_var.get())
            exe_name = self.bin_scanner.exe_path.name if self.bin_scanner.exe_path else "binary"
            for key in bin_fields:
                tid = self.fields_tree.insert("", tk.END, values=(f"Binary ({exe_name})", key, "<задайте значение>"))
                self.field_meta[tid] = {"source": "binary", "key": key, "value": ""}

    def _on_select_field(self, _event=None):
        sel = self.fields_tree.selection()
        if not sel:
            return
        meta = self.field_meta.get(sel[0])
        if not meta:
            return
        self.sel_field_key_var.set(meta["key"])
        self.sel_field_val_var.set(str(meta["value"]))

    def _apply_field_to_blueprint(self):
        """Добавляет выбранное поле в extra_ctrl_text (для конкретной сохраняемой схемы)."""
        raw_key = self.sel_field_key_var.get().strip()
        raw_val = self.sel_field_val_var.get().strip()
        if not raw_key:
            messagebox.showwarning("Внимание", "Выберите поле в таблице или введите имя поля.")
            return

        short_key = raw_key.split(".")[-1]
        val = parse_typed_value(raw_val)

        try:
            current = json.loads(self.extra_ctrl_text.get("1.0", tk.END).strip() or "{}")
            if not isinstance(current, dict):
                current = {}
        except Exception:
            current = {}

        current[short_key] = val
        self.extra_ctrl_text.delete("1.0", tk.END)
        self.extra_ctrl_text.insert("1.0", json.dumps(current, indent=2, ensure_ascii=False))
        self.notebook.select(0)
        messagebox.showinfo(
            "Добавлено в схему",
            f'Поле "{short_key}": {val} добавлено в controller на вкладке 1.\nТеперь нажмите «Записать схему».',
        )

    def _apply_field_to_game_files(self):
        """Патчит выбранное поле глобально в .shapeset/.json или .lua файле игры."""
        sel = self.fields_tree.selection()
        if not sel or not self.selected_uuid:
            messagebox.showwarning("Внимание", "Выберите поле в таблице выше.")
            return
        meta = self.field_meta.get(sel[0])
        if not meta:
            return

        if meta["source"] == "binary":
            messagebox.showinfo(
                "Поле из бинарника",
                "Поля из ScrapMechanic.exe нельзя патчить этим способом напрямую в .exe.\n"
                "Используйте кнопку «1) Вставить это поле в схему», чтобы записать его в controller чертежа.",
            )
            return

        new_val_str = self.sel_field_val_var.get().strip()
        if meta["source"] == "json":
            item = self.loader.items[self.selected_uuid]
            src_file: Path = item["source_file"]
            typed_val = parse_typed_value(new_val_str)
            try:
                self._backup_file(src_file)
                full_data = json.loads(strip_json_comments(src_file.read_text(encoding="utf-8", errors="ignore")))
                for obj in full_data.get(item["list_key"], []):
                    if str(obj.get("uuid", "")).lower() == self.selected_uuid:
                        set_nested_value(obj, meta["key"], typed_val)
                        item["data"] = obj
                        break
                src_file.write_text(json.dumps(full_data, indent=2), encoding="utf-8")
                self._populate_fields_table(item)
                self.json_editor.delete("1.0", tk.END)
                self.json_editor.insert("1.0", json.dumps(item["data"], indent=2, ensure_ascii=False))
                messagebox.showinfo("Готово", f"Поле {meta['key']} = {typed_val} сохранено в {src_file.name}\n(бэкап .bak создан)")
            except Exception as e:
                messagebox.showerror("Ошибка", str(e))

        elif meta["source"] == "lua":
            lua_path: Path = meta["lua_path"]
            line_no: int = meta["line_no"]
            key: str = meta["key"]
            try:
                self._backup_file(lua_path)
                lines = lua_path.read_text(encoding="utf-8", errors="ignore").splitlines()
                idx = line_no - 1
                lines[idx] = re.sub(
                    rf"(\b{re.escape(key)}\s*=\s*)(-?\d+(?:\.\d+)?|true|false)\b",
                    rf"\g<1>{new_val_str}",
                    lines[idx],
                    count=1,
                )
                lua_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
                self._populate_fields_table(self.loader.items[self.selected_uuid])
                messagebox.showinfo("Готово", f"В {lua_path.name} (строка {line_no}) изменено:\n{key} = {new_val_str}\n(бэкап .bak создан)")
            except Exception as e:
                messagebox.showerror("Ошибка", str(e))

    def _on_select_item(self, _event=None):
        sel = self.listbox.curselection()
        if not sel:
            return
        uid = self.filtered_uuids[sel[0]]
        self.selected_uuid = uid
        item = self.loader.items[uid]
        entry = item["data"]

        self.item_title_lbl.config(text=f"{item['name']} ({item['category']})")
        self.item_uuid_lbl.config(text=f"UUID: {uid}")
        self.item_file_lbl.config(text=f"Файл: {item['source_file']}")
        if "survival" not in item["modes"]:
            lift_txt = "Импорт в Выживании упадёт: 'Failed to build shape' (нет в survival shapesets.json)"
        elif item["liftable"]:
            lift_txt = "Копипаста через Lift: можно"
        else:
            lift_txt = "Копипаста через Lift: НЕЛЬЗЯ (restrictions.liftable=false)"
        modes_txt = "/".join(m for m in ("survival", "creative", "challenge") if m in item["modes"]) or "—"
        self.item_lift_lbl.config(text=f"{lift_txt}   [режимы: {modes_txt}]")

        pil_img = self.loader.get_icon_image(uid, size=(96, 96))
        if pil_img:
            self.current_tk_icon = ImageTk.PhotoImage(pil_img)
            self.icon_label.config(image=self.current_tk_icon, text="")
        else:
            self.current_tk_icon = None
            self.icon_label.config(image="", text="[Нет иконки]")

        color = "#" + str(entry.get("color", "DF7F01")).lstrip("#")
        shown = False
        vis = self.loader.find_visual_mesh(entry)
        if vis:
            mesh_path, texs = vis
            if mesh_path.suffix.lower() in (".fbx", ".mesh"):
                fbx_setter = getattr(self.viewer3d, "set_fbx_mesh", None)
                if fbx_setter:
                    shown = fbx_setter(mesh_path, texs, color=color, label=item["name"])
            elif mesh_path.suffix.lower() == ".obj":
                shown = self.viewer3d.set_obj_mesh(mesh_path, color=color, label=item["name"])
            elif mesh_path.suffix.lower() == ".mesh":
                tex0 = texs.get("first") if isinstance(texs, dict) else None
                cyl_setter = getattr(self.viewer3d, "set_cylinder_textured", None)
                box_setter = getattr(self.viewer3d, "set_box_textured", None)
                if tex0 and "cylinder" in entry and isinstance(entry["cylinder"], dict) and cyl_setter:
                    cyl = entry["cylinder"]
                    shown = cyl_setter(
                        tex0,
                        radius=float(cyl.get("diameter", 1)) / 2.0,
                        height=float(cyl.get("depth", 1)),
                        color=color,
                        label=item["name"],
                    )
                elif tex0 and box_setter:
                    box = entry.get("box") or entry.get("hull") or {}
                    shown = box_setter(
                        tex0,
                        tiling=entry.get("tiling", 1) or 1,
                        sx=float(box.get("x", 1)),
                        sy=float(box.get("y", 1)),
                        sz=float(box.get("z", 1)),
                        color=color,
                        label=item["name"],
                    )
        if not shown:
            dif = entry.get("dif")
            if isinstance(dif, str):
                dif_path = self.loader.resolve_sm_path(dif)
                box_setter = getattr(self.viewer3d, "set_box_textured", None)
                if dif_path and box_setter:
                    if entry.get("glass"):
                        glass_mode = 2
                    elif entry.get("alpha"):
                        glass_mode = 3
                    else:
                        glass_mode = 0
                    shown = box_setter(
                        dif_path,
                        tiling=entry.get("tiling", 1) or 1,
                        color=color,
                        label=item["name"],
                        alpha_mode=glass_mode,
                    )
        if not shown:
            col_path = self.loader.find_obj_for_item(entry)
            if col_path:
                shown = self.viewer3d.set_obj_mesh(col_path, color=color, label=item["name"])
        if not shown and "cylinder" in entry and isinstance(entry["cylinder"], dict):
            cyl = entry["cylinder"]
            r = float(cyl.get("diameter", 1)) / 2.0
            h = float(cyl.get("depth", 1))
            self.viewer3d.set_cylinder(radius=r, height=h, color=color, label=item["name"])
        elif not shown:
            box = entry.get("box") or entry.get("hull") or {}
            sx = float(box.get("x", 1))
            sy = float(box.get("y", 1))
            sz = float(box.get("z", 1))
            self.viewer3d.set_box(sx, sy, sz, color=color, label=item["name"])

        self._populate_fields_table(item)
        self.json_editor.delete("1.0", tk.END)
        self.json_editor.insert("1.0", json.dumps(entry, indent=2, ensure_ascii=False))

    def _generate_blueprint(self):
        if not self.selected_uuid:
            messagebox.showwarning("Внимание", "Сначала выберите блок/двигатель в списке слева.")
            return

        bp_root = Path(self.bp_dir_var.get().strip())
        if not bp_root.exists():
            messagebox.showerror("Ошибка", f"Папка Blueprints не найдена:\n{bp_root}")
            return

        try:
            extra_ctrl = json.loads(self.extra_ctrl_text.get("1.0", tk.END).strip() or "{}")
            if not isinstance(extra_ctrl, dict):
                raise ValueError("Дополнительные поля должны быть JSON-объектом {}")
        except Exception as e:
            messagebox.showerror("Ошибка JSON", f"Некорректный JSON в полях controller:\n{e}")
            return

        item = self.loader.items[self.selected_uuid]
        problems = []
        if "survival" not in item["modes"]:
            problems.append("предмета нет в survival-базе (shapesets.json) — при импорте будет 'Failed to build shape'")
        if not item["liftable"]:
            problems.append("предмет нелфтабельный (restrictions.liftable = false) — creation не снимется с Lift")
        if problems:
            msg = "\n".join(f"- {p}" for p in problems)
            if not messagebox.askyesno(
                "Копипаста может не сработать",
                f"{item['name']}:\n{msg}\n\nВсё равно записать схему?",
            ):
                return
        is_block = item["list_key"] == "blockList"
        count = self.stack_count_var.get()
        base_uuid = BASE_BLOCKS[self.base_block_var.get()]
        color = self.color_var.get().strip().lstrip("#").upper() or "CB0A00"
        use_gate = self.use_gate_var.get() and not is_block
        gate_mode = LOGIC_MODES[self.gate_mode_var.get()]
        bp_level = self.bp_level_var.get()

        childs = [{
            "bounds": {"x": 3, "y": 3, "z": 1},
            "color": "4A4A4A",
            "pos": {"x": -1, "y": -1, "z": 0},
            "shapeId": base_uuid,
            "xaxis": 1,
            "zaxis": 3,
        }]

        stack_id = 2
        for _ in range(count):
            obj = {
                "color": color,
                "pos": {"x": 0, "y": 0, "z": 1},
                "shapeId": self.selected_uuid,
                "xaxis": 1,
                "zaxis": 3,
            }
            if is_block:
                obj["bounds"] = {"x": 1, "y": 1, "z": 1}
            else:
                ctrl = {
                    "active": False,
                    "controllers": None,
                    "id": stack_id,
                    "joints": None,
                }
                if bp_level >= 0:
                    ctrl["level"] = bp_level
                ctrl.update(extra_ctrl)
                obj["controller"] = ctrl

            childs.append(obj)

        if use_gate:
            childs.append({
                "color": "2CE6E6",
                "controller": {
                    "active": False,
                    "controllers": [{"id": stack_id}],
                    "id": 1,
                    "joints": None,
                    "mode": gate_mode,
                },
                "pos": {"x": 1, "y": 0, "z": 1},
                "shapeId": LOGIC_GATE_UUID,
                "xaxis": 1,
                "zaxis": 3,
            })

        bp_json_str = json.dumps({"bodies": [{"childs": childs}], "version": 4}, separators=(",", ":"))
        target_label = self.target_bp_var.get()

        if target_label in self.existing_bps:
            bp_folder = self.existing_bps[target_label]
            (bp_folder / "blueprint.json").write_text(bp_json_str, encoding="utf-8")
            messagebox.showinfo(
                "Схема перезаписана!",
                f"Обновлён blueprint.json в:\n{bp_folder}\n\nНастакано: {count} шт.\nМожно сразу спавнить с Lift без перезахода.",
            )
            return

        bp_uuid = str(uuid.uuid4())
        bp_folder = bp_root / bp_uuid
        bp_folder.mkdir(parents=True, exist_ok=True)

        (bp_folder / "blueprint.json").write_text(bp_json_str, encoding="utf-8")
        (bp_folder / "description.json").write_text(
            json.dumps({
                "description": f"Stacked {count}x {item['name']}",
                "localId": bp_uuid,
                "name": self.bp_name_var.get().strip() or "Auto_Stacked",
                "type": "Blueprint",
                "version": 0,
            }, indent=3),
            encoding="utf-8",
        )

        pil_img = self.loader.get_icon_image(self.selected_uuid, size=(128, 128))
        if pil_img:
            pil_img.save(bp_folder / "icon.png")

        self._refresh_existing_blueprints()
        messagebox.showinfo("Схема создана!", f"Готово! Закинуто в:\n{bp_folder}\n\nНастакано: {count} шт.")

    def _backup_file(self, path: Path):
        bak = path.with_suffix(path.suffix + ".bak")
        if not bak.exists():
            shutil.copy2(path, bak)

    def _save_selected_json(self):
        if not self.selected_uuid or not self.loader:
            return
        item = self.loader.items[self.selected_uuid]
        src_file: Path = item["source_file"]
        try:
            new_entry = json.loads(self.json_editor.get("1.0", tk.END))
        except Exception as e:
            messagebox.showerror("Ошибка JSON", str(e))
            return

        try:
            self._backup_file(src_file)
            full_data = json.loads(strip_json_comments(src_file.read_text(encoding="utf-8", errors="ignore")))
            lst = full_data.get(item["list_key"], [])
            for idx, obj in enumerate(lst):
                if str(obj.get("uuid", "")).lower() == self.selected_uuid:
                    lst[idx] = new_entry
                    break
            src_file.write_text(json.dumps(full_data, indent=2), encoding="utf-8")
            item["data"] = new_entry
            self._populate_fields_table(item)
            messagebox.showinfo("Сохранено", f"Обновлено в {src_file.name}\n(Оригинал сохранён в .bak)")
        except Exception as e:
            messagebox.showerror("Ошибка сохранения", str(e))

    def _patch_thruster_lua(self):
        if not self.loader:
            return
        thruster_lua = self.loader.game_dir / "Survival/Scripts/game/interactables/Thruster.lua"
        if not thruster_lua.exists():
            messagebox.showerror("Не найден", f"Файл не найден:\n{thruster_lua}")
            return
        new_thrust = self.lv1_thrust_var.get().strip()
        if not new_thrust.isdigit():
            messagebox.showerror("Ошибка", "Введите число для тяги.")
            return

        self._backup_file(thruster_lua)
        text = thruster_lua.read_text(encoding="utf-8", errors="ignore")
        patched, count = re.subn(r"(thrust\s*=\s*)\d+", rf"\g<1>{new_thrust}", text, count=1)
        if count == 0:
            messagebox.showwarning("Не найдено", "Поле 'thrust = ...' не найдено в Thruster.lua.")
            return
        thruster_lua.write_text(patched, encoding="utf-8")
        messagebox.showinfo("Успех", f"Тяга 1-го уровня в Thruster.lua изменена на {new_thrust}.")

    def _patch_containers(self):
        if not self.loader:
            return
        new_slots = self.slots_var.get()
        patched_files = []

        for sdir in (
            self.loader.game_dir / "Survival/Objects/Database/ShapeSets",
            self.loader.game_dir / "Data/Objects/Database/ShapeSets",
        ):
            if not sdir.exists():
                continue
            for jf in list(sdir.rglob("*container*.shapeset")) + list(sdir.rglob("*container*.json")):
                text = jf.read_text(encoding="utf-8", errors="ignore")
                new_text, c = re.subn(r'("size"\s*:\s*)\d+', rf"\g<1>{new_slots}", text)
                if c > 0:
                    self._backup_file(jf)
                    jf.write_text(new_text, encoding="utf-8")
                    patched_files.append(jf.name)

        for lf in self.loader.lua_files:
            if any(k in lf.name.lower() for k in ("container", "chest", "thruster")):
                text = lf.read_text(encoding="utf-8", errors="ignore")
                new_text, c = re.subn(r"(containerSize\s*=\s*)\d+", rf"\g<1>{new_slots}", text)
                if c > 0:
                    self._backup_file(lf)
                    lf.write_text(new_text, encoding="utf-8")
                    patched_files.append(lf.name)

        if patched_files:
            messagebox.showinfo("Готово", f"Слоты увеличены до {new_slots} в файлах:\n" + "\n".join(patched_files))
        else:
            messagebox.showwarning("Не найдено", "Подходящие поля размеров контейнеров не найдены.")

    def _open_lua_dialog(self):
        if not self.loader or not self.loader.lua_files:
            messagebox.showinfo("Lua", "Lua-файлы не найдены в папке interactables.")
            return
        win = tk.Toplevel(self)
        win.title("Редактор .lua скриптов Scrap Mechanic")
        win.geometry("800x600")

        top = ttk.Frame(win, padding=6)
        top.pack(fill="x")
        lua_var = tk.StringVar(value=str(self.loader.lua_files[0]))
        combo = ttk.Combobox(top, textvariable=lua_var, values=[str(p) for p in self.loader.lua_files], width=80, state="readonly")
        combo.pack(side="left", fill="x", expand=True, padx=(0, 6))

        editor = tk.Text(win)
        editor.pack(fill="both", expand=True, padx=6, pady=4)

        def load_lua(*_):
            p = Path(lua_var.get())
            editor.delete("1.0", tk.END)
            editor.insert("1.0", p.read_text(encoding="utf-8", errors="ignore"))

        def save_lua():
            p = Path(lua_var.get())
            self._backup_file(p)
            p.write_text(editor.get("1.0", tk.END), encoding="utf-8")
            messagebox.showinfo("Сохранено", f"Сохранено: {p.name} (бэкап .bak создан)")

        combo.bind("<<ComboboxSelected>>", load_lua)
        ttk.Button(top, text="Сохранить .lua", command=save_lua).pack(side="right")
        load_lua()


