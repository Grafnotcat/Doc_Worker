# plugins/GDW_04_Zipper.py

import os
import threading
import queue
import zipfile
import flet as ft

class ZipperPlugin:
    plug_name = "Архиватор"

    def __init__(self):
        self.view = None
        self.file_picker = None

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
    def create_view(self, page: ft.Page):
        if self.view is not None:
            return self.view

        # Очередь для связи с GUI-потоком и флаг остановки
        self._queue = queue.Queue()
        self._stop_requested = False
        self.page = page

        # FilePicker
        if self.file_picker is None:
            self.file_picker = ft.FilePicker(on_result=self._on_file_result)
            page.overlay.append(self.file_picker)

        # Поле пути до источника и кнопка обзора
        self.src_var = ft.TextField(
            label=ft.Text("Исходный каталог архивации", no_wrap=True),
            expand=True
        )
        self.btn_browse_src = ft.ElevatedButton(
            "Выбор папки",
            icon=ft.Icons.FOLDER_ROUNDED,
            on_click=lambda e: self.file_picker.get_directory_path()
        )

        # Кнопки Старт/Стоп
        self.btn_start = ft.ElevatedButton(
            "Архивировать",
            icon=ft.Icons.PLAY_CIRCLE_ROUNDED,
            on_click=self._start
        )
        self.btn_stop = ft.ElevatedButton(
            "Остановить",
            icon=ft.Icons.STOP_CIRCLE_ROUNDED,
            on_click=self._stop,
            disabled=True
        )

        # Прогресс-бар
        self.progress = ft.ProgressBar(value=0.0, height=5)

        # Окно логов
        self.log_box = ft.TextField(
            label=ft.Text("Логи", no_wrap=True),
            multiline=True,
            expand=True,
            read_only=True,
            value=""
        )

        self.view = ft.Column(
            [
                ft.Text(f"{self.plug_name}", style="headlineSmall", no_wrap=True),
                ft.Row([self.src_var, self.btn_browse_src]),
                ft.Row([self.btn_start, self.btn_stop]),
                self.progress,
                self.log_box
            ],
            expand=True
        )

        return self.view

    # === Обработчик выбора папки источника === #
    def _on_file_result(self, e: ft.FilePickerResultEvent):
        if e.path:
            path = os.path.normpath(e.path)
            self.src_var.value = path
            self.page.update()

    # === Старт работы === #
    def _start(self, e: ft.ControlEvent = None):
        src = self.src_var.value.strip()
        if not src or not os.path.isdir(src):
            self._snack("Укажите корректный исходный каталог")
            return

        # Сбор подпапок
        subdirs = [
            d for d in os.listdir(src)
            if os.path.isdir(os.path.join(src, d))
        ]
        if not subdirs:
            self._snack("В указанном каталоге нет подпапок для архивации")
            return

        # Сброс UI
        self.progress_max = len(subdirs)
        self.progress.value = 0.0
        self.btn_start.disabled = True
        self.btn_stop.disabled = False
        self.log_box.value = ""
        self._stop_requested = False
        self.errors = 0
        self.page.update()

        # Фоновая архивация
        threading.Thread(
            target=self._worker,
            args=(src, subdirs),
            daemon=True
        ).start()
        threading.Thread(
            target=self._poll_queue,
            daemon=True
        ).start()

    # === Остановка работы === #
    def _stop(self, e: ft.ControlEvent = None):
        self._stop_requested = True
        self._queue.put(("log", "=== Остановка по запросу ==="))

    # === Основная функция работы скрипта === #
    def _worker(self, src, subdirs):
        
        # Архивация подпапок
        for name in subdirs:
            if self._stop_requested:
                break

            folder   = os.path.join(src, name)
            zip_path = os.path.join(src, f"{name}.zip")

            # Создание zip архива
            try:
                with zipfile.ZipFile(zip_path,
                                     "w",
                                     compression=zipfile.ZIP_DEFLATED) as zf:
                    for root, _, files in os.walk(folder):
                        for f in files:
                            full = os.path.join(root, f)
                            # Сохранение относительного пути внутри архива
                            arc = os.path.relpath(full, src)
                            zf.write(full, arcname=arc)

                # Логирование создания архива
                self._queue.put(
                    ("log", f"✓ Создан архив: {os.path.basename(zip_path)}")
                )
            except Exception as ex:
                # Логирование ошибки
                self._queue.put(
                    ("log", f"✗ Ошибка архивации «{name}»: {ex}")
                )
                self.errors += 1
            finally:
                # Обновление прогресс-бара
                self._queue.put(("progress", 1))

        # Завершение работы
        summary = (
            f"Готово. Архивировано {len(subdirs) - self.errors} из "
            f"{len(subdirs)} папок."
        )
        self._queue.put(("done", summary))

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
                self.log_box.value += val + "\n"

            elif typ == "progress":
                amount = val if val is not None else 1
                processed += amount
                if self.progress_max > 0:
                    self.progress.value = min(1.0, processed / self.progress_max)

            elif typ == "done":
                self.log_box.value += "\n" + val + "\n"
                self.btn_start.disabled = False
                self.btn_stop.disabled = True
                self.progress.value = 0.0
                if self.errors == 0:
                    self._snack("Архивация прошла успешно!")
                else:
                    self._snack("Процесс завершился с ошибкой, проверьте логи.")
                self._stop_requested = False
                self._queue = queue.Queue()
                break

            self.page.update()

# === Запуск плагина (для основного приложения) === #
def get_plugin():
    return ZipperPlugin()
