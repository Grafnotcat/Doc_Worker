# plugins/GDW_03_CleanMD.py

import zipfile
import os
import re
import threading
import queue
import time
from concurrent.futures import ThreadPoolExecutor
from bs4 import BeautifulSoup as BS

import flet as ft


class CleanMDPlugin:
    plug_name = "Очистка MD"

    def __init__(self):
        self.view = None
        self.file_picker = None
        self.selected_files = None  # None или список путей
        self._queue = None
        self._stop_requested = False
        self.lock = threading.Lock()
        self.page = None

    # === Создание окна плагина (flet) === #
    def create_view(self, page: ft.Page) -> ft.Control:
        if self.view is not None:
            return self.view

        # Инициализация очереди и флагов
        self._queue = queue.Queue()
        self._stop_requested = False
        self.lock = threading.Lock()
        self.page = page

        # FilePicker для выбора директории/файлов
        if self.file_picker is None:
            self.file_picker = ft.FilePicker(on_result=self._on_filepicker_result)
            page.overlay.append(self.file_picker)

        # Поле пути
        self.dir_field = ft.TextField(
            label=ft.Text("Путь к .md", no_wrap=True),
            expand=True
        )
        btn_browse_dir = ft.ElevatedButton(
            "Выбор папки",
            icon=ft.Icons.FOLDER_ROUNDED,
            on_click=lambda e: self.file_picker.get_directory_path()
        )
        btn_browse_files = ft.ElevatedButton(
            "Выбор файлов",
            icon=ft.Icons.FILE_OPEN_ROUNDED,
            on_click=lambda e: self.file_picker.pick_files(
                allow_multiple=True,
                dialog_title="Выберите .md файлы",
                file_type=ft.FilePickerFileType.CUSTOM,
                allowed_extensions=["md"]
            )
        )

        # Опции
        self.dryrun_checkbox = ft.Checkbox(
            label="Dry-run",
            tooltip=("При включении после запуска скрипта\n"
                     "в логи будет выведена информация об изменениях,\n"
                     "внесённых в файлы.\n"
                     "НО сами файлы сохранены НЕ будут.")
        )
        self.discl_checkbox = ft.Checkbox(
            label="Дисклеймер",
            tooltip="В начало каждого файла будет добавлен дисклеймер."
        )
        self.zip_checkbox = ft.Checkbox(label="Создать ZIP", value=False)
        self.html_checkbox = ft.Checkbox(
            label="Форматирование HTML",
            tooltip="Форматирует HTML фрагменты (распознаёт по тегам) через bs4."
        )

        # Кнопки
        self.btn_start = ft.ElevatedButton(
            "Очистить",
            icon=ft.Icons.PLAY_CIRCLE_ROUNDED,
            on_click=self._start
        )
        self.btn_stop = ft.ElevatedButton(
            "Остановить",
            icon=ft.Icons.STOP_CIRCLE_ROUNDED,
            on_click=self._stop,
            disabled=True
        )

        # Прогресс и скорость
        self.progress = ft.ProgressBar(value=0.0, width=600, height=5)
        self.progress_max = 0
        self.speed_text = ft.Text("Скорость: 0 файлов/s", no_wrap=True)

        # Логи
        self.log_box = ft.TextField(
            label=ft.Text("Логи", no_wrap=True),
            multiline=True,
            expand=True,
            read_only=True
        )

        # UI Layout
        self.view = ft.Column(
            [
                ft.Text(f"{self.plug_name}", style="headlineSmall", no_wrap=True),
                ft.Row([self.dir_field, btn_browse_dir, btn_browse_files]),
                ft.Row([self.zip_checkbox, self.discl_checkbox, self.dryrun_checkbox, self.html_checkbox]),
                ft.Row([self.btn_start, self.btn_stop]),
                ft.Column([self.progress, self.speed_text]),
                self.log_box
            ],
            spacing=10, expand=True
        )

        return self.view


    # === Обработчик выбора директории / файлов === #
    def _on_filepicker_result(self, e: ft.FilePickerResultEvent):
        # если выбрана папка через get_directory_path()
        if getattr(e, "path", None):
            path = os.path.normpath(e.path)
            self.selected_files = None
            self.dir_field.value = path
            self.page.update()
            return

        # если выбраны файлы через pick_files()
        if getattr(e, "files", None):
            paths = [f.path for f in e.files]
            if paths:
                self.selected_files = paths
                # Показываем папку первого файла и количество выбранных
                first_dir = os.path.dirname(paths[0])
                count = len(paths)
                if count == 1:
                    self.dir_field.value = paths[0]
                else:
                    self.dir_field.value = f"{first_dir} (+{count} файлов)"
                self.page.update()
            return


    # === Форматирование HTML-блоков (inline tags) === #
    def _format_html_blocks(self, text: str) -> str:
        tags = ("table", "div", "section", "article", "ul", "ol", "header", "footer")
        for tag in tags:
            pattern = rf"(<{tag}\b[^>]*?>.*?</{tag}>)"
            text = re.sub(
                pattern,
                lambda m: BS(m.group(1), "html.parser").prettify().strip("\n"),
                text,
                flags=re.DOTALL | re.IGNORECASE,
            )

        return text


    # === Старт обработки === #
    def _start(self, e=None):
        # если были выбраны конкретные файлы
        if self.selected_files:
            md_files = [p for p in self.selected_files if p.lower().endswith(".md")]
            if not md_files:
                self._snack("Выбраны файлы, но ни один не .md")
                return
            root = os.path.dirname(md_files[0])
            self.output_dir = os.path.join(root, "output_md")
        else:
            root = (self.dir_field.value or "").strip()
            if not root or not os.path.isdir(root):
                self._snack("Укажите корректную папку")
                return
            # Сбор md-файлов в папке (исключая уже созданную output_dir)
            self.output_dir = os.path.join(root, "output_md")
            md_files = []
            for dirpath, _, files in os.walk(root):
                # пропустить уже созданную выходную папку
                if os.path.commonpath([os.path.abspath(dirpath), os.path.abspath(self.output_dir)]) == os.path.abspath(self.output_dir):
                    continue
                for f in files:
                    if f.lower().endswith(".md"):
                        md_files.append(os.path.join(dirpath, f))

        if not md_files:
            self._snack("Нет .md-файлов для обработки")
            return

        os.makedirs(self.output_dir, exist_ok=True)

        # Сброс состояния
        self._stop_requested = False
        self.processed = 0
        self.errors = 0
        self.start_time = time.time()

        # Очистка логов и UI
        self.log_box.read_only = False
        self.log_box.value = ""
        self.log_box.read_only = True
        self.btn_start.disabled = True
        self.btn_stop.disabled = False
        self.progress_max = len(md_files)
        self.progress.value = 0.0
        self.page.update()

        # Потоковая обработка
        self.executor = ThreadPoolExecutor()
        for path in md_files:
            self.executor.submit(self._process_file, path, root)

        # Мониторинг
        threading.Thread(target=self._monitor, daemon=True).start()
        threading.Thread(target=self._poll_queue, daemon=True).start()


    # === Остановка === #
    def _stop(self, e=None):
        self._stop_requested = True
        self._log("=== Остановка по запросу ===")
        if hasattr(self, 'executor'):
            try:
                self.executor.shutdown(wait=False)
            except Exception:
                pass
        self._queue.put(("done", "Остановлено пользователем"))
        self.btn_start.disabled = False
        self.btn_stop.disabled = True
        self.page.update()


    # === Обработка .md файла === #
    def _process_file(self, path, root):
        if self._stop_requested:
            return

        # Логирование начала обработки файла
        name = os.path.relpath(path, root)
        self._log(f"Обработка: {name}")

        try:
            # Чтение .md файла
            with open(path, "r", encoding="utf-8") as f:
                text = f.read()

            # Форматирование HTML-блоков (если включено)
            if self.html_checkbox.value:
                text = self._format_html_blocks(text)
                self._log(f"Форматирование HTML: {name}")

            changes = []

            # Замена экранированных символов (исправленные паттерны)
            subs = [
                (r"\\_", "_"),
                (r"\\\*", "*"),
                (r"\\\]", "]"),
                (r"\\\]", "]"),
                (r"\\#", "#"),
                (r"\\'", "'"),
                ("&gt;", ">"),
                ("&lt;", "<")
            ]
            for old, new in subs:
                cnt = len(re.findall(old, text))
                if cnt:
                    changes.append(f"{cnt}×{old}→{new}")

            # Удаление <blockquote>
            bq = text.count("<blockquote>") + text.count("</blockquote>")
            if bq:
                changes.append(f"{bq} тегов blockquote")

            # Удаление <caption>…</caption>
            cap = len(re.findall(r"<caption>.*?</caption>", text, flags=re.DOTALL))
            if cap:
                changes.append(f"{cap} блоков caption")

            # Добавление дисклеймера
            disclaimer = ('><span style="color: red; font-weight: bold;">⚠️'
                          '</span> Текст раздела переведен средствами '
                          'машинного перевода или ИИ')
            prepend = ""
            if self.discl_checkbox.value and disclaimer not in text:
                changes.append("Добавлен дисклеймер")
                prepend = disclaimer + "\n"

            # Dry-run лог.
            if self.dryrun_checkbox.value:
                msg = "Dry-run: " + (", ".join(changes) if changes else "без изменений")
                self._log("  " + msg)
            else:
                # Применение изменений, запись в файл
                for old, new in subs:
                    text = re.sub(old, new, text)
                text = text.replace("<blockquote>", "").replace("</blockquote>", "")
                text = re.sub(r"<caption>.*?</caption>", "", text, flags=re.DOTALL)
                if prepend:
                    text = prepend + text

                # Сохранение обработанного файла в новой директории
                rel_path = os.path.relpath(path, root)
                new_path = os.path.join(self.output_dir, rel_path)
                os.makedirs(os.path.dirname(new_path), exist_ok=True)

                with open(new_path, "w", encoding="utf-8") as f:
                    f.write(text)

                # Логирование результата
                msg = f"Применено: {(', '.join(changes) if changes else 'без изменений')}"
                self._log("  " + msg)

            # Обновление статистики
            with self.lock:
                self.processed += 1

        except Exception as e:
            with self.lock:
                self.errors += 1
                self.processed += 1
            self._log(f"  Ошибка: {e}")

        # Обновление прогресса и скорости
        try:
            self._queue.put(("progress", 1))
            elapsed = max(0.001, time.time() - self.start_time)
            speed = self.processed / elapsed
            self._queue.put(("speed", speed))
        except Exception:
            pass


    # === Мониторинг завершения === #
    def _monitor(self):
        try:
            self.executor.shutdown(wait=True)
            
            # Создаем ZIP-архив если нужно
            if self.zip_checkbox.value and not self._stop_requested and not self.dryrun_checkbox.value:
                self._log("\nСоздание ZIP архива...")
                zip_path = os.path.join(os.path.dirname(self.output_dir), "cleaned_md.zip")
                
                try:
                    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                        # Обходим все файлы в output_dir
                        for root, _, files in os.walk(self.output_dir):
                            for file in files:
                                file_path = os.path.join(root, file)
                                # Получаем относительный путь для сохранения структуры
                                arcname = os.path.relpath(file_path, self.output_dir)
                                zf.write(file_path, arcname)
                    
                    self._log(f"ZIP архив создан: {zip_path}")
                except Exception as e:
                    self._log(f"Ошибка при создании ZIP: {e}")
        except Exception:
            pass

        # Отправляем итоговое сообщение
        summary = f"=== Готово: обработано={self.processed}, ошибок={self.errors} ==="
        self._queue.put(("done", summary))


    # === Лог и очередь === #
    def _log(self, msg):
        self._queue.put(("log", msg))

    def _poll_queue(self):
        while True:
            try:
                typ, val = self._queue.get(timeout=0.2)
            except queue.Empty:
                if self._stop_requested:
                    break
                continue

            if typ == "log":
                self.log_box.read_only = False
                self.log_box.value = (self.log_box.value or "") + val + "\n"
                self.log_box.read_only = True

            elif typ == "progress":
                if self.progress_max > 0:
                    self.progress.value = min(1.0, self.processed / self.progress_max)

            elif typ == "speed":
                self.speed_text.value = f"Скорость: {val:.1f} файлов/s"

            elif typ == "done":
                self.log_box.read_only = False
                self.log_box.value = (self.log_box.value or "") + "\n" + (val or "") + "\n"
                self.log_box.read_only = True
                self.btn_start.disabled = False
                self.btn_stop.disabled = True
                self._snack("Все файлы успешно обработаны!" if self.errors == 0 else "Завершено с ошибками, см. логи")
                self._stop_requested = False
                self._queue = queue.Queue()
                self.progress.value = 0.0
                self.page.update()
                break

            self.page.update()

    # === Вспомогательное: SnackBar === #
    def _snack(self, text):
        snack = ft.SnackBar(ft.Text(text))
        self.page.open(snack)
        self.page.update()


# === Запуск плагина === #
def get_plugin():
    return CleanMDPlugin()