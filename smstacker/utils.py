import re

from PIL import Image

LANCZOS_FILTER = getattr(Image, "Resampling", Image).LANCZOS


def strip_json_comments(text: str) -> str:
    """Удаляет //, /* */ комментарии и висячие запятые из JSON/shapeset файлов."""
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.DOTALL)
    text = re.sub(r"(?<!:)//.*?$", "", text, flags=re.MULTILINE)
    text = re.sub(r",\s*([}\]])", r"\1", text)
    return text


def flatten_dict(d: dict, parent_key: str = "") -> list:
    """Разворачивает вложенный dict в список (путь.к.полю, значение)."""
    items = []
    for k, v in d.items():
        new_key = f"{parent_key}.{k}" if parent_key else str(k)
        if isinstance(v, dict):
            items.extend(flatten_dict(v, new_key))
        elif isinstance(v, (int, float, bool, str)):
            items.append((new_key, v))
    return items


def set_nested_value(d: dict, dotted_key: str, value):
    """Устанавливает значение во вложенном dict по пути 'a.b.c'."""
    keys = dotted_key.split(".")
    cur = d
    for k in keys[:-1]:
        if k not in cur or not isinstance(cur[k], dict):
            cur[k] = {}
        cur = cur[k]
    cur[keys[-1]] = value


def parse_typed_value(raw: str):
    """Преобразует строку из поля ввода в int / float / bool / str."""
    s = raw.strip()
    if s.lower() == "true":
        return True
    if s.lower() == "false":
        return False
    try:
        return int(s)
    except ValueError:
        pass
    try:
        return float(s)
    except ValueError:
        return s


