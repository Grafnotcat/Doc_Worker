import os
import importlib.util
import flet as ft
import json

PLUGIN_PREFIX = "GDW_"
PLUGIN_DIRS = [
    os.path.dirname(os.path.abspath(__file__)),
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "plugins"),
]
THEME_CFG = os.path.join(
    os.path.dirname(__file__),
    "configs",
    "theme_cfg",
    "theme.json"
)
os.makedirs(os.path.dirname(THEME_CFG), exist_ok=True)

def load_plugin(path):
    spec = importlib.util.spec_from_file_location(os.path.basename(path), path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    if not hasattr(module, "get_plugin"):
        raise AttributeError("Module has no get_plugin()")
    return module.get_plugin()

def main(page: ft.Page):

    page.window.min_width = 800
    page.window.min_height = 600

    theme_mode = ft.ThemeMode.LIGHT
    if os.path.exists(THEME_CFG):
        try:
            with open(THEME_CFG, "r", encoding="utf-8") as f:
                mode = json.load(f)
            if mode == "DARK":
                theme_mode = ft.ThemeMode.DARK
        except Exception as e:
            print("Ошибка загрузки темы:", e)
    page.theme_mode = theme_mode

    page.title = "Graf Doc Worker"

    menu = ft.Column(spacing=8, width=200)
    content = ft.Column(expand=True)
    layout = ft.Row([ft.Container(menu, padding=5, width=150), ft.Container(content, padding=10, expand=True)], expand=True)
    page.add(layout)

    # Сканируем и сортируем плагины по именам файлов
    plugin_files = []
    for d in PLUGIN_DIRS:
        if not os.path.isdir(d): continue
        for fname in os.listdir(d):
            if fname.startswith(PLUGIN_PREFIX) and fname.endswith(".py"):
                path = os.path.join(d, fname)
                plugin_files.append((fname, path))

    # Сортируем файлы по имени (лексикографический порядок)
    plugin_files.sort()

    # Загружаем плагины в отсортированном порядке
    plugin_objs = []
    for fname, path in plugin_files:
        try:
            plugin = load_plugin(path)
            plugin_objs.append(plugin)
        except Exception as e:
            print("plugin load error:", path, e)

    # Текущий активный плагин
    active_plugin = None

    # Вспомогательная функция: рекурсивно корректируем поля ввода под текущую тему
    def _fix_input_borders(control):
        # работаем с TextField и Dropdown
        try:
            types = (ft.TextField, ft.Dropdown)
        except Exception:
            types = ()

        # Получаем primary цвет темы (без исключений)
        primary_color = None
        try:
            primary_color = getattr(page.theme, "primary_color", None)
        except Exception:
            primary_color = None
        if not primary_color:
            try:
                # у newer versions может быть color_scheme.primary
                primary_color = getattr(page.theme, "color_scheme", None)
                if primary_color:
                    primary_color = getattr(primary_color, "primary", None)
            except Exception:
                primary_color = None
        if not primary_color:
            # запасной вариант
            try:
                primary_color = ft.colors.BLUE_500
            except Exception:
                primary_color = "blue"

        if types and isinstance(control, types):
            # подставляем контрастный цвет для границы (нефокус) и primary для фокуса
            border_col = "white" if page.theme_mode == ft.ThemeMode.DARK else "black"
            focused_col = primary_color
            for attr, val in (("border_color", border_col), ("focused_border_color", focused_col)):
                try:
                    setattr(control, attr, val)
                except Exception:
                    pass

        # рекурсивно пройти вложенные контролы (controls / content)
        children = []
        try:
            chs = getattr(control, "controls", None)
            if chs:
                children.extend(chs)
        except Exception:
            pass
        try:
            c = getattr(control, "content", None)
            if c is not None:
                children.append(c)
        except Exception:
            pass

        for ch in children:
            _fix_input_borders(ch)

    # Показать view плагина в content (создаём view при показе, не кэшируем заранее)
    def show_view(plugin):
        nonlocal active_plugin
        view = plugin.create_view(page)
        # Применяем поправку для TextField'ов и Dropdown'ов (чтобы обводки были контрастными,
        # а фокус — в primary цвете)
        try:
            _fix_input_borders(view)
        except Exception:
            pass
        content.controls.clear()
        content.controls.append(view)
        active_plugin = plugin
        page.update()

    # Переключение темы
    def toggle_theme(e):
        if page.theme_mode == ft.ThemeMode.LIGHT:
            page.theme_mode = ft.ThemeMode.DARK
        else:
            page.theme_mode = ft.ThemeMode.LIGHT

        # Сбросить кеш view у плагинов — они будут пересозданы с новой темой
        for p in plugin_objs:
            try:
                p.view = None
            except Exception:
                pass

        # Пересоздать текущее отображение (если есть), чтобы контролы получили новые стили
        if active_plugin:
            show_view(active_plugin)
        elif plugin_objs:
            show_view(plugin_objs[0])

        page.update()
        
        # Сохраняем текущую тему
        try:
            with open(THEME_CFG, "w", encoding="utf-8") as f:
                json.dump("DARK" if page.theme_mode == ft.ThemeMode.DARK else "LIGHT", f)
        except Exception as e:
            print("Ошибка сохранения темы:", e)

    # Добавляем кнопки плагинов (view не создаём заранее)
    for p in plugin_objs:
        menu.controls.append(
            ft.ElevatedButton(
                p.plug_name,
                expand_loose=True,
                on_click=lambda e, plugin=p: show_view(plugin),
                width=200
            )
        )

    menu.controls.append(ft.Container(expand=True))

    # Добавляем кнопку переключения темы
    menu.controls.append(
        ft.IconButton(
            icon=ft.Icons.BRIGHTNESS_6,  # Иконка для темы
            on_click=toggle_theme
        )
    )

    # Показываем первый плагин (если есть)
    if plugin_objs:
        show_view(plugin_objs[0])

if __name__ == "__main__":
    ft.app(target=main, view=ft.FLET_APP)
