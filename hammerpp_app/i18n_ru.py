"""Russian localization (ru_RU) for BlenderSmashing++ using Blender's native bpy.app.translations API.

Covers all menus, toolbars, panels, dialogs, next-gen tools, and Source Engine terminology.
Includes 1-click EN/RU switcher persisted to ~/.config/blendersmashing/language.txt.
"""

import os
import bpy


_LANG_FILE = os.path.expanduser("~/.config/blendersmashing/language.txt")
_CURRENT_LANG = "ru_RU"
_ORIG_LABELS = {}


def is_ru() -> bool:
    return _CURRENT_LANG == "ru_RU"


def tr(text: str) -> str:
    """Translate a UI string to Russian when ru_RU is active (works even with WITH_INTERNATIONAL=OFF)."""
    if not text or _CURRENT_LANG != "ru_RU":
        return text
    res = _RU_STRINGS.get(text)
    if res is not None:
        return res
    return text


class _TrLayout:
    """Zero-overhead transparent UILayout wrapper that translates all menu/button/label/prop texts."""
    __slots__ = ("_lay",)

    def __init__(self, lay):
        self._lay = lay

    def _wrap_child(self, child):
        return _TrLayout(child) if child is not None else None

    def row(self, *args, **kwargs):
        return self._wrap_child(self._lay.row(*args, **kwargs))

    def column(self, *args, **kwargs):
        return self._wrap_child(self._lay.column(*args, **kwargs))

    def column_flow(self, *args, **kwargs):
        return self._wrap_child(self._lay.column_flow(*args, **kwargs))

    def grid_flow(self, *args, **kwargs):
        return self._wrap_child(self._lay.grid_flow(*args, **kwargs))

    def box(self, *args, **kwargs):
        return self._wrap_child(self._lay.box(*args, **kwargs))

    def split(self, *args, **kwargs):
        return self._wrap_child(self._lay.split(*args, **kwargs))

    def menu(self, menu, *args, **kwargs):
        if "text" in kwargs and isinstance(kwargs["text"], str):
            kwargs["text"] = tr(kwargs["text"])
        return self._lay.menu(menu, *args, **kwargs)

    def operator(self, operator, *args, **kwargs):
        if "text" in kwargs and isinstance(kwargs["text"], str):
            kwargs["text"] = tr(kwargs["text"])
        return self._lay.operator(operator, *args, **kwargs)

    def prop(self, data, prop, *args, **kwargs):
        data = getattr(data, "_obj", data)
        if "text" in kwargs and isinstance(kwargs["text"], str):
            kwargs["text"] = tr(kwargs["text"])
        return self._lay.prop(data, prop, *args, **kwargs)

    def template_color_picker(self, data, prop, *args, **kwargs):
        data = getattr(data, "_obj", data)
        return self._lay.template_color_picker(data, prop, *args, **kwargs)

    def label(self, *args, **kwargs):
        if "text" in kwargs and isinstance(kwargs["text"], str):
            kwargs["text"] = tr(kwargs["text"])
        return self._lay.label(*args, **kwargs)

    def __getattr__(self, name):
        return getattr(self._lay, name)

    def __setattr__(self, name, value):
        if name == "_lay":
            super().__setattr__(name, value)
        else:
            setattr(self._lay, name, value)


def wrap(layout):
    return _TrLayout(layout) if _CURRENT_LANG == "ru_RU" else layout

# (context, msgid) -> Russian translation
_RU_STRINGS = {
    # Top Menu Bar
    "File": "Файл",
    "Edit": "Правка",
    "Map": "Карта",
    "View": "Вид",
    "Tools": "Инструменты",
    "Instancing": "Инстансы",
    "Lighting": "Освещение",
    "Window": "Окно",
    "Help": "Справка",

    # File Menu
    "New": "Создать",
    "Open... (.vmf)": "Открыть... (.vmf)",
    "Save": "Сохранить",
    "Save As...": "Сохранить как...",
    "Recover Autosave (.vmf)...": "Восстановить автосохранение (.vmf)...",
    "Load Portal File (.prt)": "Загрузить Portal File (.prt)",
    "Unload Portal File": "Выгрузить Portal File",
    "Smart Auto-Hint Optimizer...": "Умная авто-расстановка Hint...",
    "Clear Auto-Hints": "Очистить авто-хинты",
    "Smart Map Optimizer (Preview / Rollback)...": "Умный оптимизатор карты (предпросмотр / откат)...",
    "Rollback Smart Optimization": "Откатить умную оптимизацию",
    "Preview in 3D (No Changes)": "Предпросмотр в 3D (без изменений)",
    "Clear Preview": "Скрыть предпросмотр",
    "Apply to Map (Reversible)": "Применить к карте (с откатом)",
    "Rollback Changes": "Откатить изменения",
    "3D Single-Face Paint Mode": "Покраска отдельных граней в 3D",
    "Displacement: Sew Edges": "Displacement: Сшить края (Sew)",
    "Displacement: Subdivide (Smooth)": "Displacement: Сгладить (Subdivide)",
    "Displacement: Invert Alpha": "Displacement: Инвертировать Alpha",
    "Displacement: Destroy": "Displacement: Удалить (Destroy)",
    "Drop to Floor (-Z)": "Опустить на пол (-Z)",
    "Align to Ceiling (+Z)": "Прижать к потолку (+Z)",
    "View Material Source (.vmt)...": "Открыть исходник материала (.vmt)...",
    "Spawnflags (FGD + Hammer++ Bit Numbers):": "Spawnflags (FGD + номера битов Hammer++):",
    "Run Map... (F9)": "Скомпилировать карту... (F9)",
    "Run Map (F9)": "Компиляция (F9)",
    "Exit": "Выход",

    # Edit Menu
    "Undo (Ctrl+Z)": "Отменить (Ctrl+Z)",
    "Redo (Ctrl+Y)": "Повторить (Ctrl+Y)",
    "Cut (Ctrl+X)": "Вырезать (Ctrl+X)",
    "Copy (Ctrl+C)": "Копировать (Ctrl+C)",
    "Paste (Ctrl+V)": "Вставить (Ctrl+V)",
    "Paste Special... (Ctrl+Shift+V)": "Специальная вставка... (Ctrl+Shift+V)",
    "Select All (Ctrl+A)": "Выделить всё (Ctrl+A)",
    "Find & Replace... (Ctrl+Shift+F)": "Найти и заменить... (Ctrl+Shift+F)",
    "Delete (Del)": "Удалить (Del)",
    "Properties (Alt+Enter)": "Свойства объекта (Alt+Enter)",

    # Map Menu
    "Smaller Grid ([)": "Уменьшить сетку ([)",
    "Larger Grid (])": "Увеличить сетку (])",
    "Entity Report...": "Список энтити...",
    "Check for Problems (Alt+P)": "Проверка карты на ошибки (Alt+P)",
    "Show Information...": "Информация о карте...",
    "Go to Brush Number... (Ctrl+Shift+G)": "Перейти к номеру браша... (Ctrl+Shift+G)",
    "Go to Coordinates...": "Перейти к координатам...",
    "Load Pointfile (.lin)": "Загрузить Pointfile (.lin)",
    "Auto-Seal / Smart Leak Finder...": "Поиск и заделка утечек (Auto-Seal)...",
    "Unload Pointfile": "Выгрузить Pointfile",
    "Find Gaps & Holes...": "Поиск щелей и просветов...",
    "Gap & Hole Finder:": "Поиск щелей и просветов:",
    "Gap & Hole Finder": "Поиск щелей и просветов",
    "Max Gap (HU)": "Макс. зазор (HU)",
    "X-Ray": "Сквозь стены",
    "Micro-Gaps": "Щели",
    "Void Holes": "Дыры",
    "Off-Grid": "Не по сетке",
    "Scan Map": "Сканировать",
    "Clear": "Очистить",
    "Prev": "Пред.",
    "Next": "След.",
    "Auto-Patch Active": "Залатать активную",
    "Open Gap List...": "Открыть список щелей...",
    "Quick-Fix Selected:": "Быстрое исправление:",
    "Quick-Fix Selected (All)": "Исправить всё выделенное",
    "Close Gaps (Selected)": "Закрыть щели (выделенные)",
    "Patch Gaps on Selected": "Залатать щели на выделенных",
    "Snap 1 HU": "На сетку 1 HU",
    "Snap Grid": "На активную сетку",
    "Repair Invalid Brushes": "Починить кривые браши",
    "Auto-NODRAW Hidden Faces": "Авто-NODRAW скрытых граней",
    "Map Properties (worldspawn)": "Свойства карты (worldspawn)",

    # View Menu
    "Show 2D Grid": "Показать 2D-сетку",
    "Show 3D Grid": "Показать 3D-сетку",
    "Snap to Grid": "Привязка к сетке",
    "GPU-Batched 2D Viewports (Fast)": "GPU-рендер 2D-вьюпортов (быстро)",
    "QuickHide Selected (H)": "Скрыть выделенное (H)",
    "QuickHide Unselected (Shift+H)": "Скрыть невыделенное (Shift+H)",
    "Unhide All QuickHidden (U)": "Показать всё скрытое (U)",
    "Center Viewports on Map (Home)": "Центрировать виды на карте (Home)",
    "Maximize / Restore Viewport (Shift+Z)": "Развернуть / свернуть вьюпорт (Shift+Z)",
    "Reset 4-Viewport Layout": "Сбросить 4-оконную раскладку",

    # Tools Menu
    "Group (Ctrl+G)": "Сгруппировать (Ctrl+G)",
    "Ungroup (Ctrl+U)": "Разгруппировать (Ctrl+U)",
    "Tie to Entity (Ctrl+T)": "Привязать к энтити (Ctrl+T)",
    "Move to World (Ctrl+Shift+W)": "Вернуть в мир (Ctrl+Shift+W)",
    "Transform... (Ctrl+M)": "Трансформация... (Ctrl+M)",
    "Make Hollow...": "Сделать полым (Make Hollow)...",
    "Flip Horizontal (Ctrl+L)": "Отразить по горизонтали (Ctrl+L)",
    "Flip Vertical (Ctrl+I)": "Отразить по вертикали (Ctrl+I)",
    "Create Displacement...": "Создать Displacement...",
    "Displacement Noise...": "Шум рельефа Displacement...",
    "3D Displacement Sculpt Brush": "3D-кисть скульптинга Displacement",
    "3D Displacement Alpha Paint (4-Way)": "3D-покраска Alpha Displacement (4-Way)",
    "Merge Brushes (Ctrl+Shift+M)": "Объединить браши (Ctrl+Shift+M)",
    "Merge Brushes   (Ctrl+Shift+M)": "Объединить браши   (Ctrl+Shift+M)",
    "Polygon Tool (2D Draw)": "Инструмент Многоугольник (2D)",
    "3-Point Clipping Tool": "3-точечная обрезка (Clip 3D)",
    "Propper++ (Brushes to .mdl)...": "Propper++ (браши в .mdl)...",
    "3D Transform Gizmo": "3D-гизмо трансформации",
    "Move": "Сдвиг",
    "Move (3D Gizmo)": "Переместить (3D-гизмо)",
    "Rotate (3D Gizmo)": "Повернуть (3D-гизмо)",
    "Scale / Resize (3D Gizmo)": "Изменить размер (3D-гизмо)",
    "Rot": "Повор.",
    "Scale": "Масшт.",
    "Loc/Glb": "Лок/Глоб",
    "Create Block Brush": "Создать блок-браш",
    "Smart Prop Scatter Brush...": "Кисть расстановки пропов (Scatter)...",
    "Visual Texture Browser...": "Визуальный браузер текстур...",
    "3D Model Browser (.mdl)...": "3D-браузер моделей (.mdl)...",
    "Particle Browser (.pcf)...": "Браузер частиц (.pcf)...",
    "Sound Browser...": "Браузер звуков...",
    "Color Picker (C)...": "Палитра цветов (C)...",
    "Color Picker...   (C)": "Палитра цветов...   (C)",
    "Object Information...": "Сведения об объекте...",
    "Object Information": "Сведения об объекте",
    "Insert Standard Source Object": "Вставить стандартный Source-объект",
    "Quick Source Brushes:": "Быстрые Source-браши:",
    "Hint / Skip Brush (1 Hint + 5 Skip)": "Hint / Skip браш (1 Hint + 5 Skip)",
    "Areaportal (func_areaportal)": "Areaportal (func_areaportal)",
    "Occluder (func_occluder)": "Occluder (func_occluder)",
    "Player Clip (Invisible Wall)": "Player Clip (невидимая стена)",
    "Clip Brush (All)": "Clip браш (для всех)",
    "NPC Clip Brush": "NPC Clip браш",
    "Trigger Multiple": "Trigger Multiple (триггер)",
    "Trigger Hurt": "Trigger Hurt (зона урона)",
    "Water Volume (Top Water + 5 Nodraw)": "Вода (верх Water + 5 Nodraw)",
    "Skybox Brush (TOOLSSKYBOX)": "Skybox браш (TOOLSSKYBOX)",
    "Nodraw Brush (TOOLSNODRAW)": "Nodraw браш (TOOLSNODRAW)",
    "Ladder Brush (Invisible Ladder)": "Лестница (Invisible Ladder)",
    "Block Light Brush": "Block Light (блок света)",
    "Keybinding Editor...": "Редактор горячих клавиш...",
    "Reset Defaults": "Сбросить по умолч.",
    "Map Color Palette (VMF):": "Палитра карты (VMF):",
    "Brightness": "Яркость",
    "Vol": "Громк.",
    "Stop": "Стоп",
    "Quick Apply TOOLS/TOOLSNODRAW": "Быстро применить NODRAW",
    "Randomize X/Y Shift": "Случайный сдвиг X/Y",
    "Treat as One": "Как единое целое",
    "Reset KeyValues to Defaults": "Сбросить KeyValues по умолчанию",
    "Spawnflags (with Hammer++ Bit Numbers):": "Spawnflags (с номерами битов Hammer++):",
    "Command Palette (Ctrl+K)": "Палитра команд (Ctrl+K)",
    "Options...": "Настройки...",

    # Instancing / Lighting / Window / Help
    "Collapse Selection": "Развернуть инстансы (Collapse)",
    "Create Instance from Selection...": "Создать инстанс из выделенного...",
    "Toggle Editor-Only Objects (Alt+O)": "Скрыть/показать объекты редактора (Alt+O)",
    "Jumpman Mode (Playtest in 3D)": "Режим Jumpman (прогулка по карте в 3D)",
    "Add Cordon": "Добавить Cordon",
    "Edit Bounds": "Границы",
    "(No Multi-Cordon zones)": "(Нет зон Multi-Cordon)",
    "Real-Time GLSL Source Lighting (Fast)": "GLSL-освещение Source в реальном времени",
    "Toggle EEVEE 3D Lighting Preview (F5)": "Переключить EEVEE превью света (F5)",
    "Open In-Game Preview Window (F6)": "Открыть окно игрового превью (F6)",
    "Rebuild Lighting Preview": "Пересобрать превью освещения",
    "2D Skybox Preview": "Превью 2D Skybox (GLSL)",
    "3D Skybox Preview (sky_camera)": "Превью 3D Skybox (sky_camera)",
    "Fog Preview (env_fog_controller)": "Превью тумана (env_fog_controller)",
    "Hot-Reload Models & Textures": "Горячая перезагрузка моделей и текстур",
    "Realtime Shadows": "Тени в реальном времени",
    "Hide Toolbrushes / Skybox Brushes": "Скрыть служебные браши / Skybox",
    "Tile 4 Viewports": "4 вьюпорта плиткой",
    "About BlenderSmashing++": "О программе BlenderSmashing++",
    "Language: Русский / English": "Язык: Русский / English",

    # Right Dock Panels
    "Select:": "Выделение:",
    "Current Texture:": "Текущая текстура:",
    "Browse...": "Обзор...",
    "Replace...": "Заменить...",
    "VisGroups:": "VisGroups (слои):",
    "User": "Пользов.",
    "Auto": "Авто",
    "Mark": "Выделить",
    "Purge": "Очистить",
    "New Objects:": "Новые объекты:",
    "Move selected:": "Перенести:",
    "toWorld": "в Мир",
    "toEntity": "в Энтити",
    "Categories": "Категория",
    "Objects": "Объекты",
    "Faces": "Грани",
    "Create Object": "Создать объект",
    "Create Prefab": "Создать Prefab",
    "Toolbrushes & Display:": "Служебные браши и вид:",
    "Show NODRAW": "Показать NODRAW",
    "Show Toolbrushes (Trigger/Clip/Hint)": "Служебные (Trigger/Clip/Hint)",
    "Show Skybox Brushes": "Показать Skybox-браши",
    "Show Water": "Показать воду",
    "Show Helpers & Sprites": "Показать хелперы и спрайты",
    "Show Displacements": "Показать Displacements",
    "GLSL Source Lighting": "GLSL-освещение Source",
    "3D I/O Connection Curves": "3D-линии связей I/O",
    "Optimization Heatmap + HUD": "Тепловая карта + метрики",

    # Context Menu
    "Delete   (Del)": "Удалить   (Del)",
    "Paste Special...   (Ctrl+Shift+V)": "Специальная вставка...   (Ctrl+Shift+V)",
    "Undo   (Ctrl+Z)": "Отменить   (Ctrl+Z)",
    "Redo   (Ctrl+Y)": "Повторить   (Ctrl+Y)",
    "Group   (Ctrl+G)": "Сгруппировать   (Ctrl+G)",
    "Ungroup   (Ctrl+U)": "Разгруппировать   (Ctrl+U)",
    "Tie to Entity   (Ctrl+T)": "Привязать к энтити   (Ctrl+T)",
    "Move to World   (Ctrl+Shift+W)": "Вернуть в мир   (Ctrl+Shift+W)",
    "Snap to Grid": "Привязать к сетке",
    "Transform...   (Ctrl+M)": "Трансформация...   (Ctrl+M)",
    "Center Views on Selection   (Ctrl+E)": "Центрировать виды на выделении   (Ctrl+E)",
    "Flip Horizontally   (Ctrl+L)": "Отразить по горизонтали   (Ctrl+L)",
    "Flip Vertically   (Ctrl+I)": "Отразить по вертикали   (Ctrl+I)",
    "Apply Current Texture": "Применить текущую текстуру",
    "Face Edit Sheet...   (Shift+A)": "Редактор граней и UV...   (Shift+A)",
    "QuickHide Selected   (H)": "Скрыть выделенное   (H)",
    "Properties   (Alt+Enter)": "Свойства   (Alt+Enter)",
    "Insert Model...": "Вставить модель...",
    "Center Viewports on Map   (Home)": "Центрировать виды на карте   (Home)",
    "Unhide All QuickHidden   (U)": "Показать всё скрытое   (U)",
    "Map Properties...": "Свойства карты...",
    "Check for Problems...   (Alt+P)": "Проверка на ошибки...   (Alt+P)",

    # 3D Viewport Modes & Top Bar
    "Preview (F6)": "Превью (F6)",
    "3D Wireframe": "3D Каркас (Wireframe)",
    "3D Flat": "3D Плоский (Flat)",
    "3D Textured": "3D Текстуры (Unlit)",
    "3D Shaded Textured Polygons": "3D Текстуры с шейдингом",
    "3D Textured (Real Alpha)": "3D Текстуры (альфа)",
    "3D Lighting Preview": "3D Превью освещения (EEVEE)",

    # Dialogs (Run Map, Object Properties, Browsers, Brushes)
    "Run VBSP": "Запустить VBSP (геометрия)",
    "Run VVIS": "Запустить VVIS (видимость)",
    "Run VRAD": "Запустить VRAD (освещение)",
    "Auto-Pack Custom Assets into BSP (LUMP 40)": "Авто-упаковка кастомных ассетов в BSP (LUMP 40)",
    "Launch Map in Garry's Mod after compile": "Запустить карту в Garry's Mod после компиляции",
    "Show Compile Log Window": "Показать окно лога компиляции",
    "Object Properties (Alt+Enter)": "Свойства объекта (Alt+Enter)",
    "Class Info": "Класс",
    "Flags": "Флаги",
    "Outputs": "Выходы (I/O)",
    "Class": "Класс",
    "Name (targetname)": "Имя (targetname)",
    "Pitch Yaw Roll (Y Z X)": "Углы (Pitch Yaw Roll)",
    "World Model": "Модель (.mdl)",
    "Brightness (_light)": "Яркость (_light)",
    "All KeyValues (JSON)": "Все параметры (JSON)",
    "Add New Output": "Добавить новый Output",
    "Visual Texture Browser": "Визуальный браузер текстур",
    "Apply on Click": "Применять по клику",
    "Page": "Стр.",
    "3D Model Browser (.mdl)": "3D-браузер моделей (.mdl)",
    "3D Preview & Place": "3D-превью и вставка",
    "Command Palette (Ctrl+K)": "Палитра команд (Ctrl+K)",
    "Smart Prop Scatter Brush": "Кисть расстановки пропов",
    "Min Spacing (HU)": "Мин. шаг (HU)",
    "Min Scale": "Мин. масштаб",
    "Max Scale": "Макс. масштаб",
    "Align to Surface Normal": "Выравнивать по нормали",
    "Random Yaw (0-360°)": "Случайный поворот (0-360°)",
    "Auto-Seal / Smart Leak Finder": "Поиск и заделка утечек",
    "Place NODRAW Sealing Brush at Leak Hole": "Поставить заплатку NODRAW на утечку",
    "Patch Brush Size (HU)": "Размер заплатки (HU)",
    "Groups": "Группы",
    "Solids": "Браши",
}


def _build_translations_dict():
    ru_map = {}
    for k, v in _RU_STRINGS.items():
        # Register under default "*", Operator, and UI contexts so Blender matches every widget
        ru_map[("*", k)] = v
        ru_map[("Operator", k)] = v
    return {"ru_RU": ru_map}


def get_saved_language() -> str:
    if os.path.isfile(_LANG_FILE):
        try:
            lang = open(_LANG_FILE, "r", encoding="utf-8").read().strip()
            if lang in ("ru_RU", "en_US"):
                return lang
        except Exception:
            pass
    return "ru_RU"


def _patch_ui_draw_methods():
    """Wrap draw() on all registered HAMMERPP_MT_*, HAMMERPP_PT_*, and HAMMERPP_OT_* classes so every UI string translates automatically."""
    for name in dir(bpy.types):
        if not name.startswith(("HAMMERPP_MT_", "HAMMERPP_PT_", "HAMMERPP_OT_")):
            continue
        cls = getattr(bpy.types, name, None)
        if cls is None or not isinstance(cls, type):
            continue
        if name not in _ORIG_LABELS and hasattr(cls, "bl_label"):
            _ORIG_LABELS[name] = cls.bl_label
        if hasattr(cls, "bl_label") and name in _ORIG_LABELS:
            try:
                cls.bl_label = tr(_ORIG_LABELS[name])
            except Exception:
                pass
        # Never wrap HAMMERPP_OT_* with _ProxySelf: Operator.draw() passes `self` to layout.prop(self, ...)
        # which requires a real bpy.types.Operator RNA object!
        if name.startswith(("HAMMERPP_MT_", "HAMMERPP_PT_")) and not getattr(cls, "_hammerpp_i18n_wrapped", False) and hasattr(cls, "draw"):
            orig_draw = cls.draw

            def _make_wrapped(fn):
                def _wrapped_draw(self, context):
                    orig_layout = self.layout
                    if _CURRENT_LANG == "ru_RU":
                        class _ProxySelf:
                            def __init__(self, obj, lay):
                                self._obj = obj
                                self.layout = _TrLayout(lay)

                            def __getattr__(self, k):
                                return getattr(self._obj, k)
                        return fn(_ProxySelf(self, orig_layout), context)
                    return fn(self, context)
                return _wrapped_draw

            cls.draw = _make_wrapped(orig_draw)
            cls._hammerpp_i18n_wrapped = True


def apply_language(lang: str):
    """Switch BlenderSmashing++ UI language between 'ru_RU' and 'en_US' live."""
    global _CURRENT_LANG
    if lang not in ("ru_RU", "en_US"):
        lang = "ru_RU"
    _CURRENT_LANG = lang
    try:
        os.makedirs(os.path.dirname(_LANG_FILE), exist_ok=True)
        with open(_LANG_FILE, "w", encoding="utf-8") as f:
            f.write(lang)
    except Exception:
        pass
    _patch_ui_draw_methods()
    try:
        for win in bpy.context.window_manager.windows:
            for area in win.screen.areas:
                area.tag_redraw()
    except Exception:
        pass


class HAMMERPP_OT_toggle_language(bpy.types.Operator):
    """Switch BlenderSmashing++ interface language between Russian (ru_RU) and English (en_US)."""
    bl_idname = "hammerpp.toggle_language"
    bl_label = "Language: Русский / English"
    bl_description = "Переключить язык интерфейса между русским и английским"

    def execute(self, context):
        nxt = "en_US" if _CURRENT_LANG == "ru_RU" else "ru_RU"
        apply_language(nxt)
        self.report({"INFO"}, "Язык: Русский" if nxt == "ru_RU" else "Language: English")
        return {"FINISHED"}


def register():
    bpy.utils.register_class(HAMMERPP_OT_toggle_language)
    apply_language(get_saved_language())


def unregister():
    try:
        bpy.utils.unregister_class(HAMMERPP_OT_toggle_language)
    except Exception:
        pass
