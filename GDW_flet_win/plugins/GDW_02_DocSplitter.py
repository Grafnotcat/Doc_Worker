# plugins/GDW_02_DocSplitter.py

import zipfile
import shutil
import os
import re
import copy
import threading
import queue
from docx import Document
from docx.opc.constants import RELATIONSHIP_TYPE as RT

import flet as ft

class DocSplitterPlugin:
    plug_name = "Сплиттер"

    def __init__(self):
        self.view = None
        self.src_file_picker = None
        self.src_dir_picker = None
        self.dst_picker = None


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
        self.page = page

        # FilePickers
        if self.src_file_picker is None:
            self.src_file_picker = ft.FilePicker(on_result=self._on_src_file_result)
            page.overlay.append(self.src_file_picker)

        if self.src_dir_picker is None:
            self.src_dir_picker = ft.FilePicker(on_result=self._on_src_dir_result)
            page.overlay.append(self.src_dir_picker)

        if self.dst_picker is None:
            self.dst_picker = ft.FilePicker(on_result=self._on_dst_result)
            page.overlay.append(self.dst_picker)

        # Кнопки обзора источника (файлы и папка)
        self.btn_browse_file = ft.ElevatedButton(
            "Выбор файлов",
            icon=ft.Icons.FILE_OPEN_ROUNDED,  # было FILE_OPEN_ROUNDED
            on_click=lambda e: self.src_file_picker.pick_files(
                allow_multiple=True,
                dialog_title="Выберите файлы для разделения",
                file_type=ft.FilePickerFileType.CUSTOM,
                allowed_extensions=["docx", "docm"]
            )
        )
        self.btn_browse_dir = ft.ElevatedButton(
            "Выбор папки",
            icon=ft.Icons.FOLDER_ROUNDED,
            on_click=lambda e: self.src_dir_picker.get_directory_path()
        )

        # Поле ввода уровней заголовков
        self.levels_var = ft.TextField(
            label=ft.Text("Уровень / диапазон (3 или 2-4)", no_wrap=True),
            expand=True
        )

        # Поле пути до папки назначения и кнопка обзора
        self.dst_var = ft.TextField(
            label=ft.Text("Папка назначения", no_wrap=True),
            expand=True
        )
        self.btn_browse_dst = ft.ElevatedButton(
            "Обзор",
            icon=ft.Icons.FOLDER_ROUNDED,
            on_click=lambda e: self.dst_picker.get_directory_path()
        )

        # Дропбокс выбора метода работы скрипта
        self.method = ft.Dropdown(
            options=[
                ft.dropdown.Option("del", "Вырезать всё вне сегмента"),
                ft.dropdown.Option("copy", "Копировать XML+картинки"),
            ],
            value="del",
            label=ft.Text("Метод разделения", no_wrap=True),
            expand=True
        )

        # Кнопки запуска и остановки
        self.btn_start = ft.ElevatedButton(
            "Разделить",
            icon=ft.Icons.PLAY_CIRCLE_ROUNDED,
            on_click=self._start
        )
        self.btn_stop = ft.ElevatedButton(
            "Остановить",
            icon=ft.Icons.STOP_CIRCLE_ROUNDED,
            on_click=self._stop,
            disabled=True
        )

        self.progress = ft.ProgressBar(value=0.0, height=5)

        self.log_box = ft.TextField(
            label=ft.Text("Логи", no_wrap=True),
            multiline=True,
            expand=True,
            read_only=True,
            value=""
        )

        # Поле для пути источника
        self.src_var = ft.TextField(
            label=ft.Text("Путь к .docx", no_wrap=True),
            expand=True
        )

        # Добавляем чекбокс для ZIP (был пропущен)
        self.zip_checkbox = ft.Checkbox(
            label="Создать ZIP",
            value=False
        )

        # Обновляем структуру view
        self.view = ft.Column(
            [
                ft.Text(f"{self.plug_name}", style="headlineSmall", no_wrap=True),
                ft.Row([self.src_var,  self.btn_browse_dir, self.btn_browse_file]),  # Заменили старую строку
                ft.Row([self.dst_var, self.btn_browse_dst]),
                ft.Row([self.levels_var, self.method]),
                ft.Row([self.btn_start, self.btn_stop, self.zip_checkbox]),
                self.progress,
                self.log_box
            ],
            expand=True
        )

        return self.view

    # === Обработчик выбора файлов источника === #
    def _on_src_file_result(self, e: ft.FilePickerResultEvent):
        if e.files:
            paths = [f.path for f in e.files]
            self.src_var.value = paths[0]  # Показываем первый файл в текстовом поле
            self.selected_files = paths    # Сохраняем все выбранные файлы
            self.page.update()

    # === Обработчик выбора папки источника === #
    def _on_src_dir_result(self, e: ft.FilePickerResultEvent):
        if e.path:
            self.src_var.value = e.path
            self.selected_files = None  # Сбрасываем выбранные файлы
            self.page.update()

    # === Обзор папки назначения === #
    def _on_dst_result(self, e: ft.FilePickerResultEvent):
        if e.path:
            self.dst_var.value = e.path
            self.page.update()

    # === Парсинг уровней === #
    def _parse_levels(self, s):
        s = s.strip()
        if "-" in s:
            a, b = s.split("-", 1)
            return range(int(a), int(b) + 1)
        else:
            v = int(s)
            return range(v, v + 1)

    # === Вытащить картинки из документа === #
    def _extract_images(self, docx_path, out_dir):
        os.makedirs(out_dir, exist_ok=True)
        with zipfile.ZipFile(docx_path, 'r') as z:
            for name in z.namelist():
                if name.startswith('word/media/'):
                    img_name = os.path.basename(name)
                    img_path = os.path.join(out_dir, img_name)
                    base, ext = os.path.splitext(img_path)
                    i = 1
                    while os.path.exists(img_path):
                        img_path = f"{base}_{i}{ext}"
                        i += 1
                    with z.open(name) as src, open(img_path, 'wb') as dst:
                        shutil.copyfileobj(src, dst)

    # === Запуск работы === #
    def _start(self, e: ft.ControlEvent = None):
        self._stop_requested = False
        self.saved = self.skipped = self.errors = 0

        self.log_box.read_only = False
        self.log_box.value = ""
        self.log_box.read_only = True
        self.page.update()

        src = self.src_var.value.strip()
        dst = self.dst_var.value.strip()
        lvl = self.levels_var.value.strip()

        if not src or not os.path.exists(src):
            self._snack("Неверный источник")
            return
        if not dst or not os.path.isdir(dst):
            self._snack("Неверная папка назначения")
            return
        try:
            levels = self._parse_levels(lvl)
        except:
            self._snack("Неверный формат уровней")
            return

        if hasattr(self, 'selected_files') and self.selected_files:
            # Если выбраны конкретные файлы - используем их
            files = self.selected_files
        else:
            # Если выбрана папка - сканируем её
            if os.path.isfile(src):
                files = [src]
            else:
                files = [os.path.join(src, f)
                        for f in os.listdir(src)
                        if f.lower().endswith((".docx", ".docm"))]

        if not files:
            self._snack("Нет файлов .docx/.docm")
            return

        file_segments = {}
        total = 0
        for path in files:
            try:
                segs = self._detect_segments(path, levels)
            except Exception as ex:
                self._log(f'Ошибка при анализе {os.path.basename(path)}: {ex}')
                self.errors += 1
                file_segments[path] = []
                continue
            file_segments[path] = segs
            total += len(segs)
        if total == 0:
            self._snack("Нет заголовков заданного уровня")
            return

        self.progress.value = 0.0
        self.progress_max = total
        self.btn_start.disabled = True
        self.btn_stop.disabled = False
        self.page.update()

        threading.Thread(
            target=self._run_worker,
            args=(file_segments, dst, self.method.value),
            daemon=True
        ).start()
        threading.Thread(
            target=self._poll_queue,
            daemon=True
        ).start()

    # === Остановка работы === #
    def _stop(self, e: ft.ControlEvent = None):
        self._stop_requested = True
        self._log("=== Остановка по запросу ===")

    # === Функция определения сегментов в документе === #
    def _detect_segments(self, path, levels):
        doc = Document(path)
        elems = list(doc.element.body.iterchildren())
        para_map = {p._p: p for p in doc.paragraphs}

        heads = []
        for idx, el in enumerate(elems):
            if el.tag.endswith("}p") and el in para_map:
                p = para_map[el]
                nm = p.style.name.lower()
                if nm.startswith("heading"):
                    try:
                        lvl = int(p.style.name.split()[-1])
                    except:
                        continue
                    if lvl in levels:
                        heads.append((idx, lvl, p.text.strip()))

        # Нумерация: счетчики по уровням (индекс = уровень)
        counters = [0] * 10  # поддерживаем уровни до 9
        segments = []
        for i, (st, lvl, title) in enumerate(heads):
            ed = len(elems)
            for j in range(i + 1, len(heads)):
                st2, lvl2, _ = heads[j]
                if lvl2 <= lvl:
                    ed = st2
                    break

            # Обновляем счётчики: увеличиваем для текущего уровня, обнуляем нижележащие
            counters[lvl] += 1
            for k in range(lvl + 1, len(counters)):
                counters[k] = 0

            # Формируем номер для текущего заголовка, например "1" или "1.1"
            num_parts = [str(counters[k]) for k in range(1, lvl + 1) if counters[k] > 0]
            num = ".".join(num_parts) if num_parts else "0"

            # Санитизация имени файла как раньше
            fn_base = re.sub(r'[\\/*?:"<>|]', "_", title) or f"section_{st}"
            fn = f"{num}_{fn_base}"

            segments.append((st, ed, fn))
        return segments

    # === Основная функция работы скрипта === #
    def _run_worker(self, file_segments, dst, method):
        created_files = []

        # Создаем список всех созданных директорий
        created_dirs = set()
        
        for path, segments in file_segments.items():
            if self._stop_requested:
                break

            base = os.path.splitext(os.path.basename(path))[0]
            subdir = os.path.join(dst, base)
            created_dirs.add(subdir)  # Добавляем созданную директорию в список
            os.makedirs(subdir, exist_ok=True)

            img_out = os.path.join(subdir, "images")
            os.makedirs(img_out, exist_ok=True)
            self._extract_images(path, img_out)

            self._log(f"Обработка {base} → папка {base} ({len(segments)} сегментов)")
            if not segments:
                self.skipped += 1
                continue

            orig = Document(path)
            elems = list(orig.element.body.iterchildren())
            rel_map = {}
            if method == "copy":
                for rid, rel in list(orig.part.rels.items()):
                    if rel.reltype == RT.IMAGE:
                        try:
                            new_rel = orig.part.relate_to(rel.target_part.blob, RT.IMAGE)
                            rel_map[rid] = new_rel.rId
                        except:
                            pass

            for st, ed, fn in segments:
                if self._stop_requested:
                    break
                out = os.path.join(subdir, fn + ".docx")
                i = 1
                while os.path.exists(out):
                    out = os.path.join(subdir, f"{fn}_{i}.docx")
                    i += 1
                try:
                    if method == "del":
                        self._save_by_del(path, st, ed, out)
                    else:
                        self._save_by_copy(orig, elems, rel_map, st, ed, out)
                    self.saved += 1
                    created_files.append(out)
                    self._log(f"  ✓ {fn}.docx")
                except Exception as ex:
                    self.errors += 1
                    self._log(f"  ✗ Ошибка {fn}: {ex}")
                finally:
                    self._queue.put(("progress", 1))

        # Создание ZIP архива, если нужно
        if self.zip_checkbox.value and not self._stop_requested:
            zip_path = os.path.join(dst, "result.zip")
            try:
                with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                    # Обходим только созданные директории
                    for subdir in created_dirs:
                        # Добавляем все файлы из поддиректории
                        for root, dirs, files in os.walk(subdir):
                            for file in files:
                                file_path = os.path.join(root, file)
                                # Получаем относительный путь для сохранения структуры папок
                                arcname = os.path.relpath(file_path, dst)
                                zf.write(file_path, arcname=arcname)
                
                self._log(f"\nZIP-архив создан: {zip_path}")
            except Exception as ex:
                self._log(f"\nОшибка при создании ZIP-архива: {ex}")

        summary = (
            f"Готово. Сохранено={self.saved}, "
            f"Пропущено={self.skipped}, Ошибок={self.errors}"
        )
        self._queue.put(("done", summary))

    # === Метод вырезания всего вне сегмента (без картинок) === #
    def _save_by_del(self, src, st, ed, dst):
        doc = Document(src)
        body = doc.element.body
        els = list(body.iterchildren())
        for i in reversed(range(len(els))):
            if i < st or i >= ed:
                body.remove(els[i])
        doc.save(dst)

    # === Метод копирования сегмента с картинками (XML) === #
    def _save_by_copy(self, orig, elems, rel_map, st, ed, dst):
        doc = Document()
        body = doc.element.body
        for el in list(body.iterchildren()):
            body.remove(el)
        for i in range(st, ed):
            node = copy.deepcopy(elems[i])
            for blip in node.xpath('.//*[local-name()="blip"]'):
                old = blip.get('{http://schemas.openxmlformats.org/officeDocument/2006/relationships}embed')
                if old in rel_map:
                    blip.set('{http://schemas.openxmlformats.org/officeDocument/2006/relationships}embed', rel_map[old])
            body.append(node)
        doc.save(dst)

    # === Логи === #
    def _log(self, msg):
        self._queue.put(("log", msg))

    # === Опрос очереди === #
    def _poll_queue(self):
        processed = 0
        while True:
            try:
                typ, val = self._queue.get(timeout=0.1)
            except queue.Empty:
                if self._stop_requested:
                    break
                continue

            if typ == "log":
                self.log_box.read_only = False
                self.log_box.value += val + "\n"
                self.log_box.read_only = True

            elif typ == "progress":
                processed += val if val is not None else 1
                if self.progress_max > 0:
                    self.progress.value = min(1.0, processed / self.progress_max)

            elif typ == "done":
                self.log_box.read_only = False
                self.log_box.value += "\n" + val + "\n"
                self.log_box.read_only = True
                self.btn_start.disabled = False
                self.btn_stop.disabled = True
                self.progress.value = 0.0
                if self.errors == 0:
                    self._snack("Все файлы успешно обработаны!")
                else:
                    self._snack("Процесс завершился с ошибкой, проверьте логи.")
                self._stop_requested = False
                self._queue = queue.Queue()
                break

            self.page.update()


# === Запуск плагина === #
def get_plugin():
    return DocSplitterPlugin()