# plugins/GDW_01_Convert.py

import zipfile
import os
import json
import subprocess
import threading
import queue
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

import flet as ft

class GDWConvertPlugin:
    plug_name = "Конвертер"

    def __init__(self):
        self.presets_path = os.path.join(
            os.path.dirname(os.path.dirname(__file__)),
            "configs",
            "GDW_Convert_cfg",
            "GDWConvert_presets.json"
        )
        
        flags_path = os.path.join(
            os.path.dirname(os.path.dirname(__file__)),
            "configs",
            "GDW_Convert_cfg",
            "pandoc_flags.txt"
        )
        with open(flags_path, "r", encoding="utf-8") as f:
            self.pandoc_flags = [line.strip() for line in f if line.strip()]
        
        self._load_presets()
        self.view = None
        self.file_picker = None
        
        self.last_config_file = os.path.join(
            os.path.dirname(os.path.dirname(__file__)),
            "configs",
            "GDW_Convert_cfg",
            "last_config.json"
        )

    # === Загрузка пресетов === #
    def _load_presets(self):
        try:
            with open(self.presets_path, "r", encoding="utf-8") as f:
                self.presets = json.load(f)
        except Exception:
            self.presets = {}

    # === Сохранение пресетов === #
    def _save_presets(self):
        try:
            with open(self.presets_path, "w", encoding="utf-8") as f:
                json.dump(self.presets, f, indent=2, ensure_ascii=False)
        except Exception as e:
            print("Ошибка сохранения пресетов:", e)

    # === SnackBar === #
    def _snack(self, text: str):
        snack = ft.SnackBar(ft.Text(text))
        try:
            self.page.open(snack)
        except Exception:
            self.page.snack_bar = snack
            self.page.snack_bar.open = True
        
        self.page.update()

    # === Создание окна плагина === #
    def create_view(self, page: ft.Page) -> ft.Control:
        if self.view is not None:
            return self.view

        self._queue = queue.Queue()
        self._stop_requested = False
        self._current_proc = None
        self.page = page

        theme_color = "#121417" if self.page.theme_mode == ft.ThemeMode.LIGHT else "#f7f8ff"
        focused_border_color = "#1e8bf1"

        if self.file_picker is None:
            self.file_picker = ft.FilePicker(on_result=self._on_file_picker_result)
            page.overlay.append(self.file_picker)

        self.src_dir = ft.TextField(
            label=ft.Text("Путь к .docx", no_wrap=True),
            expand=True
        )
        self.btn_browse = ft.ElevatedButton(
            "Выбор папки",
            icon=ft.Icons.FOLDER_ROUNDED,
            on_click=lambda e: self.file_picker.get_directory_path()
        )
        self.btn_browse_file = ft.ElevatedButton(
            "Выбор файлов",
            icon=ft.Icons.FILE_OPEN_ROUNDED,
            on_click=lambda e: self.file_picker.pick_files(
                allow_multiple=True,
                dialog_title="Выберите файлы для конвертации",
                file_type=ft.FilePickerFileType.CUSTOM,
                allowed_extensions=["docx", "docm"]
            )
        )

        self.preset_var = ft.Dropdown(
            options=[ft.dropdown.Option(name) for name in self.presets.keys()],
            label=ft.Text("Пресет", no_wrap=True),
            on_change=self._load_preset,
            expand=True
        )
        self.btn_save = ft.ElevatedButton(
            "Сохранить",
            icon=ft.Icons.SAVE_ROUNDED,
            on_click=self._save_preset
        )
        self.btn_delete = ft.ElevatedButton(
            "Удалить",
            icon=ft.Icons.DELETE_ROUNDED,
            on_click=self._delete_preset
        )

        self.format_var = ft.Dropdown(
            options=[
                ft.dropdown.Option("markdown"),
                ft.dropdown.Option("markdown_strict"),
                ft.dropdown.Option("gfm"),
                ft.dropdown.Option("commonmark"),
                ft.dropdown.Option("html"),
                ft.dropdown.Option("smart")
            ],
            value="markdown",
            label=ft.Text("Формат", no_wrap=True),
            expand=True
        )
        self.format_var.on_change = self._on_format_change

        cpu = os.cpu_count() or 1
        self.threads_var = ft.TextField(
            label=ft.Text(f"Потоки CPU (макс. {cpu})", no_wrap=True),
            value=1,
            expand=True,
            border_color=theme_color,
            focused_border_color=focused_border_color
        )

        self.extra_var = ft.TextField(
            label=ft.Text("Доп. опции", no_wrap=True),
            expand=True,
            border_color=theme_color,
            focused_border_color=focused_border_color
        )
        self.extra_var.on_change = self._on_extra_change

        self.suggestions = ft.Column(spacing=0, visible=False)
        
        self.command_var = ft.TextField(
            label=ft.Text("Команда", no_wrap=True),
            value="",
            read_only=True,
            expand=True,
            border_color=theme_color,
            focused_border_color=focused_border_color
        )

        self.btn_start = ft.ElevatedButton(
            "Конвертировать",
            icon=ft.Icons.PLAY_CIRCLE_ROUNDED,
            on_click=self._start
        )
        self.btn_stop = ft.ElevatedButton(
            "Остановить",
            icon=ft.Icons.STOP_CIRCLE_ROUNDED,
            on_click=self._stop,
            disabled=True
        )
        self.btn_reset = ft.ElevatedButton(
            "Сброс опций",
            icon=ft.Icons.REFRESH_ROUNDED,
            on_click=self._reset_options
        )

        self.zip_checkbox = ft.Checkbox(label="Создать ZIP", value=False)

        self.log_box = ft.TextField(
            label=ft.Text("Логи", no_wrap=True),
            multiline=True,
            expand=True,
            read_only=True,
            value=""
        )

        self.progress = ft.ProgressBar(value=0.0, width=380, height=5)

        self.lbl_total = ft.Text("Всего: 0")
        self.lbl_success = ft.Text("Успешно: 0")
        self.lbl_errors = ft.Text("Ошибок: 0")
        self.lbl_speed = ft.Text("Скорость: 0 ф/мин")

        # Создаем кнопку настроек
        self.btn_settings = ft.IconButton(
            icon=ft.Icons.SETTINGS,
            tooltip="Расширенные настройки",
            on_click=self._show_settings
        )

        # Меняем структуру основного интерфейса
        self.view = ft.Column(
            [
                ft.Text(f"{self.plug_name}", style="headlineSmall"),
                ft.Row([self.src_dir, self.btn_browse, self.btn_browse_file]),
                ft.Row([self.preset_var, self.btn_save, self.btn_delete]),
                ft.Row([
                    self.format_var,
                    self.zip_checkbox,
                    self.btn_settings
                ]),
                ft.Row([self.btn_start, self.btn_stop, self.btn_reset]),
                self.progress,
                ft.Row([
                    self.lbl_total,
                    self.lbl_success,
                    self.lbl_errors,
                    self.lbl_speed
                ]),
                self.log_box
            ],
            spacing=10,
            expand=True
        )

        # Инициализируем начальную команду
        self._update_pandoc_command()

        try:
            if os.path.exists(self.last_config_file):
                with open(self.last_config_file, "r", encoding="utf-8") as f:
                    cfg = json.load(f)
                if cfg.get("format"):
                    self.format_var.value = cfg["format"]
                if cfg.get("extra"):
                    self.extra_var.value = cfg["extra"]
                self._update_pandoc_command()
        except Exception as e:
            print("Ошибка загрузки последней конфигурации:", e)

        return self.view


    # === Обзор папки с исходниками === #
    def _on_file_picker_result(self, e: ft.FilePickerResultEvent):
        if e.path:  # выбрали папку
            path = os.path.normpath(e.path)
            self.selected_files = None  # сбрасываем выбранные файлы
            self.src_dir.value = path
            print(f"DEBUG: Selected directory: {path}")
        elif e.files:  # выбрали файл(ы)
            self.selected_files = [f.path for f in e.files]
            # Показываем папку первого файла в текстовом поле
            self.src_dir.value = os.path.dirname(self.selected_files[0])
            print(f"DEBUG: Selected {len(self.selected_files)} files")

        self.page.update()

    # === Обновление команды pandoc === #
    def _update_pandoc_command(self):
        fmt = self.format_var.value
        extra = self.extra_var.value.strip() if self.extra_var.value else ""
        cmd = f"pandoc -f docx -t {fmt}"
        if extra:
            cmd += " " + extra
        cmd += " -o <output>.md <input>.docx"
        print(f"DEBUG: Updating command to: {cmd}")
        self.command_var.value = cmd
        try:
            self.command_var.update()
        except Exception:
            pass
        try:
            self.page.update()
        except Exception:
            pass


    # === Обработчики изменений полей === #
    def _on_format_change(self, e: ft.ControlEvent = None):
        print("DEBUG: Format changed")
        self._update_pandoc_command()

    def _on_extra_change(self, e: ft.ControlEvent = None):
        text = (self.extra_var.value or "").strip().lower()
        if not text:
            self.suggestions.visible = False
            self.suggestions.controls.clear()
        else:
            matches = [opt for opt in self.pandoc_flags if text in opt.lower()]
            if matches:
                matches = matches[:10]  # максимум 10 подсказок
                self.suggestions.controls = [
                    ft.TextButton(
                        match,
                        on_click=lambda ev, val=match: self._select_suggestion(val)
                    )
                    for match in matches
                ]
                self.suggestions.visible = True
            else:
                self.suggestions.visible = False
        self._update_pandoc_command()
        try:
            self.page.update()
        except Exception:
            pass
        
    def _select_suggestion(self, value):
        self.extra_var.value = value
        self.suggestions.visible = False
        self.suggestions.controls.clear()
        self._update_pandoc_command()
        try:
            self.page.update()
        except Exception:
            pass


    # === Сброс параметров === #
    def _reset_options(self, e: ft.ControlEvent = None):
        self.format_var.value = "markdown"
        self.extra_var.value = ""
        self._update_pandoc_command()


    # === Загрузка пресетов === #
    def _load_preset(self, e: ft.ControlEvent = None):
        name = self.preset_var.value
        if not name:
            self._snack("Пресет не найден")
            return
        
        cfg = self.presets.get(name)
        if not cfg:
            self._snack("Пресет не найден")
            return
        
        self.format_var.value = cfg.get("format", "markdown")
        self.extra_var.value = " ".join(cfg.get("extra", []))
        self._update_pandoc_command()
        self._log(f"Loaded preset «{name}»")
        try:
            self.page.update()
        except Exception:
            pass


    # === Сохранение пресетов === #
    def _save_preset(self, e: ft.ControlEvent):
        name_field = ft.TextField(label="Имя пресета")
        dlg = ft.AlertDialog(
            title=ft.Text("Сохранение пресета"),
            content=name_field,
            actions=[
                ft.TextButton("ОК", on_click=lambda e: (self._save_preset_confirm(name_field.value), self.page.close(dlg))),
                ft.TextButton("Отмена", on_click=lambda e: self.page.close(dlg))
            ]
        )
        self.page.open(dlg)

    def _save_preset_confirm(self, name: str):
        if not name:
            self._snack("Имя пресета не указано")
            return

        self.presets[name] = {
            "format": self.format_var.value,
            "extra": self.extra_var.value.strip().split() if self.extra_var.value else []
        }
        self._save_presets()
        self.preset_var.options = [ft.dropdown.Option(key) for key in self.presets.keys()]
        self.preset_var.value = name
        self._log(f"Saved preset «{name}»")
        try:
            self.page.update()
        except Exception:
            pass


    # === Удаление пресета === #
    def _delete_preset(self, e: ft.ControlEvent):
        name = self.preset_var.value
        if name is None:
            self._snack("Пресет не выбран")
            return
        
        confirm_text = ft.Text(f'Вы действительно хотите удалить пресет "{name}"?')
        dlg = ft.AlertDialog(
            title=ft.Text("Удаление пресета"),
            content=confirm_text,
            actions=[
                ft.TextButton("ОК",
                              on_click=lambda e: (self._delete_preset_confirm(name), self.page.close(dlg))),
                ft.TextButton("Отмена", on_click=lambda e: self.page.close(dlg))
            ]
        )
        self.page.open(dlg)
    
    def _delete_preset_confirm(self, name: str):
        del self.presets[name]
        self._save_presets()
        self.preset_var.options = [ft.dropdown.Option(key) for key in self.presets.keys()]
        self.preset_var.value = self.preset_var.options[0].key if self.preset_var.options else ""
        self._log(f"Deleted preset «{name}»")
        try:
            self.page.update()
        except Exception:
            self._log("DEBUG: Не удалось обновить страницу")
            pass


    # === Старт работы === #
    def _start(self, e: ft.ControlEvent = None):
        src = self.src_dir.value.strip() if self.src_dir.value else ""
        if not src:
            self._snack("Путь не указан")
            return
        
        try:
            cfg = {
                "format": self.format_var.value,
                "extra": self.extra_var.value
            }
            os.makedirs(os.path.dirname(self.last_config_file), exist_ok=True)
            with open(self.last_config_file, "w", encoding="utf-8") as f:
                json.dump(cfg, f, ensure_ascii=False, indent=2)
        except Exception as e:
            print("Ошибка сохранения конфигурации:", e)

        # Сброс состояния
        self._stop_requested = False
        self._queue = queue.Queue()
        self.success = 0
        self.errors = 0
        self.start_time = time.time()

        # Создание корня Convert рядом с исходной папкой/файлом
        if hasattr(self, 'selected_files') and self.selected_files:
            # Если выбраны файлы - создаем Convert рядом с первым файлом
            self.converted_root = os.path.join(os.path.dirname(self.selected_files[0]), "Convert")
        else:
            # Если выбрана папка - создаем Convert внутри неё
            self.converted_root = os.path.join(src, "Convert")
        
        os.makedirs(self.converted_root, exist_ok=True)

        # Определение файлов для конвертации
        files = []
        if hasattr(self, 'selected_files') and self.selected_files:
            # Если были выбраны конкретные файлы
            files = self.selected_files
        else:
            # Если выбрана папка - собираем все файлы
            for root, dirs, fs in os.walk(src):
                if os.path.commonpath([root, self.converted_root]) == self.converted_root:
                    continue
                for f in fs:
                    if f.lower().endswith((".docx", ".docm")):
                        full_path = os.path.join(root, f)
                        files.append(full_path)

        if not files:
            self._snack("Нет файлов для конвертации")
            return

        # Инициализация статистики
        self.total = len(files)
        self.lbl_total.value = f"Всего: {self.total}"
        self.lbl_success.value = "Успешно: 0"
        self.lbl_errors.value = "Ошибок: 0"
        self.lbl_speed.value = "Скорость: 0 ф/мин"

        # Очистка логов
        self.log_box.read_only = False
        self.log_box.value = ""
        self.log_box.read_only = True
        try:
            self.log_box.update()
        except Exception:
            pass

        # Настройка прогресс-бара
        self.progress.value = 0.0
        self.progress_max = self.total
        try:
            self.progress.update()
        except Exception:
            pass

        # Блокировка UI
        self.btn_start.disabled = True
        self.btn_stop.disabled = False
        try:
            self.page.update()
        except Exception:
            pass

        # Запуск пула потоков
        max_workers = max(1, int(self.threads_var.value or 1))
        print(f"DEBUG: Starting worker with {max_workers} threads")
        threading.Thread(
            target=self._worker,
            args=(files, max_workers),
            daemon=True
        ).start()
        threading.Thread(
            target=self._poll_queue,
            daemon=True
        ).start()


    # === Остановка работы === #
    def _stop(self, e: ft.ControlEvent = None):
        self._stop_requested = True
        if self._current_proc:
            try:
                self._current_proc.kill()
                print("DEBUG: Process killed")
            except Exception as e:
                self._log(f"Ошибка остановки процесса: {e}")
        self._log("=== Стоп по запросу ===")

        self._queue.put(("done", "Остановлено пользователем"))
        self.btn_start.disabled = False
        self.btn_stop.disabled = True
        self.progress.value = 0.0
        self.lbl_success.value = "Успешно: 0"
        self.lbl_errors.value = "Ошибок: 0"
        self.lbl_speed.value = "Скорость: 0 ф/мин"
        try:
            self.page.update()
        except Exception:
            pass


    # === Основная функция работы скрипта === #
    def _worker(self, files, max_workers):
        fmt = self.format_var.value
        extra = self.extra_var.value.strip().split()
        print(f"DEBUG: Worker started with format: {fmt}, extra: {extra}")

        with ThreadPoolExecutor(max_workers=max_workers) as exe:
            futures = {exe.submit(self._convert, path, fmt, extra): path for path in files}

            for fut in as_completed(futures):
                if self._stop_requested:
                    print("DEBUG: Worker stopped")
                    break
                ok = fut.result()
                if ok:
                    self.success += 1
                else:
                    self.errors += 1

                elapsed = time.time() - self.start_time
                speed = ((self.success + self.errors) / (elapsed / 60)) if elapsed > 0 else 0
                self._queue.put(("stats", (self.success, self.errors, speed)))
                self._queue.put(("progress", 1))
                print(f"DEBUG: Processed file, success={self.success}, errors={self.errors}")

        if self.zip_checkbox.value and not self._stop_requested:
            zip_path = os.path.join(os.path.dirname(self.converted_root), "Convert.zip")
            try:
                with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                    for root, _, files in os.walk(self.converted_root):
                        for file in files:
                            full_path = os.path.join(root, file)
                            arcname = os.path.relpath(full_path, os.path.dirname(self.converted_root))
                            zf.write(full_path, arcname=arcname)
                self._log(f"ZIP-архив создан: {zip_path}")
            except Exception as e:
                self._log(f"Ошибка архивирования: {e}")

        summary = f"Готово. Всего={self.total}, Успешно={self.success}, Ошибок={self.errors}"
        self._queue.put(("done", summary))
        print("DEBUG: Worker finished")


    # === Конвертация === #
    def _convert(self, src_path, fmt, extra):
        if hasattr(self, 'selected_files') and self.selected_files:
            # Если выбраны конкретные файлы
            out_dir = self.converted_root
        else:
            # Если выбрана папка - сохраняем структуру подпапок
            src_dir = os.path.dirname(self.converted_root)  # папка, где лежит Convert
            rel_path = os.path.relpath(os.path.dirname(src_path), src_dir)  # относительный путь
            out_dir = os.path.join(self.converted_root, rel_path)  # полный путь с сохранением структуры
        
        os.makedirs(out_dir, exist_ok=True)
        
        base = os.path.splitext(os.path.basename(src_path))[0]
        out = os.path.join(out_dir, base + ".md")
        
        # Для логов показываем путь относительно исходной папки
        rel = os.path.relpath(src_path, os.path.dirname(self.converted_root))
        
        cmd = ["pandoc", "-f", "docx", "-t", fmt] + extra + ["-o", out, src_path]

        print(f"DEBUG: Converting {rel}")
        self._log(f"→ {rel}")
        proc = subprocess.Popen(cmd,
                                stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE,
                                text=True)
        self._current_proc = proc
        outp, err = proc.communicate()

        if outp.strip():
            self._log("   " + outp.strip())
        if err.strip():
            self._log("ERROR: " + err.strip())
            return False

        self._log("   ✓ Успешно")
        return True


    # === Логи === #
    def _log(self, msg):
        self._queue.put(("log", msg))
        print(f"DEBUG: Log queued: {msg}")


    # === Опрос очереди === #
    def _poll_queue(self):
        while True:
            try:
                typ, data = self._queue.get(timeout=0.1)
                print(f"DEBUG: Queue item: {typ}, {data}")
            except queue.Empty:
                if self._stop_requested:
                    print("DEBUG: Poll queue stopped")
                    break
                continue

            if typ == "log":
                self.log_box.read_only = False
                self.log_box.value = (self.log_box.value or "") + data + "\n"
                self.log_box.read_only = True

            elif typ == "progress":
                if self.progress_max > 0:
                    self.progress.value = min(1.0, (self.success + self.errors) / self.progress_max)
                    print(f"DEBUG: Progress updated: {self.progress.value}")

            elif typ == "stats":
                s, e, sp = data
                self.lbl_success.value = f"Успешно: {s}"
                self.lbl_errors.value = f"Ошибок: {e}"
                self.lbl_speed.value = f"Скорость: {sp:.1f} ф/мин"
                print(f"DEBUG: Stats updated: success={s}, errors={e}, speed={sp}")

            elif typ == "done":
                self.log_box.read_only = False
                self.log_box.value = (self.log_box.value or "") + "\n" + (data or "") + "\n"
                self.log_box.read_only = True
                self.btn_start.disabled = False
                self.btn_stop.disabled = True
                self.progress.value = 0.0
                print("DEBUG: Done processed")
                if self.errors == 0:
                    self._snack("Готово! Все файлы конвертированы успешно.")
                else:
                    self._snack(f"Процесс завершен с ошибками. Посмотрите логи. Ошибок: {self.errors}")

                self._stop_requested = False
                self._queue = queue.Queue()
                break

            self.page.update()
            
    def _show_settings(self, e):
        # Определяем цвета в зависимости от темы
        bg_color = "#f7f8ff" if self.page.theme_mode == ft.ThemeMode.LIGHT else "#121417"
        border_color = "#121417" if self.page.theme_mode == ft.ThemeMode.LIGHT else "#f7f8ff"
        
        # Пересоздаем поля для настроек с актуальными цветами
        cpu = os.cpu_count() or 1
        self.threads_var.border_color = border_color
        self.extra_var.border_color = border_color
        self.command_var.border_color = border_color
        
        # Создаем окно настроек
        settings_window = ft.Container(
            content=ft.Column(
                [
                    ft.Row([
                        ft.Text("Расширенные настройки", size=20, weight=ft.FontWeight.BOLD),
                        ft.IconButton(icon=ft.Icons.CLOSE, on_click=lambda e: self._close_settings())
                    ], alignment=ft.MainAxisAlignment.SPACE_BETWEEN),
                    ft.Divider(),
                    ft.Column([
                        self.threads_var,
                        ft.Column([self.extra_var, self.suggestions]),
                        self.command_var,
                    ], spacing=20),
                ],
                spacing=10,
                scroll=ft.ScrollMode.AUTO,  # 👈 добавляем прокрутку
            ),
            padding=20,
            bgcolor=bg_color,
            border=ft.border.all(1, border_color),
            border_radius=10,
            width=500,          # можно чуть пошире
            height=None         # 👈 убираем фиксированную высоту
        )

        # Создаем оверлей
        overlay = ft.Container(
            content=settings_window,
            alignment=ft.alignment.center,
            bgcolor=ft.Colors.with_opacity(0.5, "#000000"),
            width=float("inf"),
            height=float("inf")
        )

        self.settings_overlay = overlay
        self.page.overlay.append(overlay)
        self.page.update()

    def _close_settings(self):
        if hasattr(self, 'settings_overlay'):
            self.page.overlay.remove(self.settings_overlay)
            delattr(self, 'settings_overlay')
            self._update_pandoc_command()  # Обновляем команду при закрытии настроек
            self.page.update()

# === Запуск плагина === #
def get_plugin():
    return GDWConvertPlugin()