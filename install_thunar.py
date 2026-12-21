"""Install the portable-apps custom action in the user's Thunar configuration."""
import os
from pathlib import Path
import shlex
import sys
import tempfile
import xml.etree.ElementTree as ET
from xml.parsers import expat


ACTION_ID = "portable-apps-5d0ac8a7-9922-4a81-9e2e-19700293e145"
ACTION_NAME = "Портативное приложение"
FILE_TYPES = (
    "directories", "audio-files", "image-files", "other-files", "text-files", "video-files"
)
EMPTY_XML = b"<?xml version='1.0' encoding='UTF-8'?>\n<actions>\n</actions>\n"


def build_action(executable):
    action = ET.Element("action")
    fields = {
        "icon": "application-x-executable",
        "name": ACTION_NAME,
        "unique-id": ACTION_ID,
        # Thunar quotes the selected path when expanding %f.
        "command": "exec " + shlex.quote(str(executable).replace("%", "%%")) + " %f",
        "description": "Открыть выбранный объект в менеджере портативных приложений",
        "range": "1-1",
        "patterns": "*",
    }
    for name, value in fields.items():
        ET.SubElement(action, name).text = value
    for name in FILE_TYPES:
        ET.SubElement(action, name)
    return action


def append_action(source, action):
    closing = None
    parser = expat.ParserCreate()

    def end_element(name):
        nonlocal closing
        if name == "actions":
            closing = parser.CurrentByteIndex

    parser.EndElementHandler = end_element
    parser.Parse(source, True)
    ET.indent(action, space="    ", level=1)
    markup = b"    " + ET.tostring(action, encoding="ascii", xml_declaration=False) + b"\n"
    if closing is None:
        raise ValueError("В конфигурации Thunar отсутствует раздел actions.")
    if source[closing:].startswith(b"</actions"):
        updated = source[:closing] + b"\n" + markup + source[closing:]
    else:
        # Thunar accepts an empty self-closing actions element as well.
        root = ET.fromstring(source)
        root.append(action)
        ET.indent(root, space="    ")
        updated = ET.tostring(root, encoding="utf-8", xml_declaration=True) + b"\n"
    parsed = ET.fromstring(updated)
    if len(parsed.findall(f"./action[unique-id='{ACTION_ID}']")) != 1:
        raise ValueError("Не удалось проверить добавленное действие Thunar.")
    return updated


def read_config(path):
    if path.is_symlink():
        raise ValueError(f"Путь конфигурации Thunar является символической ссылкой — {path}")
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return None


def install_action(config, executable, defaults=()):
    original = read_config(config)
    source = original
    if source is None:
        source = next((path.read_bytes() for path in defaults if path.is_file()), EMPTY_XML)
    root = ET.fromstring(source)
    if root.tag != "actions":
        raise ValueError("Неизвестный формат конфигурации Thunar.")
    action = build_action(executable)
    existing = [entry for entry in root.findall("action")
                if entry.findtext("unique-id") == ACTION_ID or entry.findtext("name") == ACTION_NAME]
    if existing:
        if len(existing) == 1 and sorted((el.tag, el.text or "") for el in existing[0]
                                         if el.tag != "submenu" or el.text) == sorted(
                (el.tag, el.text or "") for el in action):
            return False, None
        raise ValueError(f"В {config} уже есть действие с этим названием или идентификатором.")
    updated = append_action(source, action)
    config.parent.mkdir(parents=True, exist_ok=True)
    backup = None
    if original is not None:
        with tempfile.NamedTemporaryFile(dir=config.parent, prefix="uca.xml.before-portable-apps.",
                                         suffix=".bak", delete=False) as stream:
            stream.write(original)
            stream.flush()
            os.fsync(stream.fileno())
            backup = Path(stream.name)
    with tempfile.NamedTemporaryFile(dir=config.parent, prefix=".uca.xml.", delete=False) as stream:
        pending = Path(stream.name)
        try:
            stream.write(updated)
            stream.flush()
            os.fsync(stream.fileno())
            if read_config(config) != original:
                raise ValueError("Конфигурация Thunar изменилась во время установки.")
            os.replace(pending, config)
        finally:
            pending.unlink(missing_ok=True)
    return True, backup


def main():
    home = Path.home()
    executable = home / ".local/bin/portable-apps"
    if not executable.is_file() or not os.access(executable, os.X_OK):
        raise ValueError("Сначала установите portable-apps через ./install.sh.")
    config_home = Path(os.environ.get("XDG_CONFIG_HOME") or home / ".config")
    config = config_home / "Thunar/uca.xml"
    roots = (os.environ.get("XDG_CONFIG_DIRS") or "/etc/xdg").split(os.pathsep)
    defaults = [Path(root) / "Thunar/uca.xml" for root in roots if Path(root).is_absolute()]
    changed, backup = install_action(config, executable, defaults)
    if backup:
        print(f"Резервная копия — {backup}")
    print(f"Действие Thunar {'установлено' if changed else 'уже установлено'} — {config}")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, ET.ParseError, expat.ExpatError) as error:
        print(error, file=sys.stderr)
        sys.exit(1)
