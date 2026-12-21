"""Install or remove the manager's own launcher without touching its registry."""
import configparser
import fcntl
import os
from pathlib import Path
import runpy
import shlex
import sys

from generate_manager_icon import icon_name, owns_icon, render_icon


desktop = runpy.run_path(str(Path(__file__).with_name("portable-apps")))
FILENAME = "portable-apps.desktop"
MARKER = "X-Portable-Apps-Manager"
HOOK_MARKER = "# portable-apps manager icon hook"


def owned_launcher(path):
    if not os.path.lexists(path):
        return False
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"Путь ярлыка менеджера занят — {path}")
    parser = configparser.ConfigParser(interpolation=None)
    try:
        parser.read_string(path.read_text(encoding="utf-8"))
    except configparser.Error as error:
        raise ValueError(f"Путь ярлыка менеджера занят другим файлом — {path}") from error
    if parser.get("Desktop Entry", MARKER, fallback="") != "true":
        raise ValueError(f"Путь ярлыка менеджера занят другим файлом — {path}")
    return True


def install_launcher(path, executable, icon):
    exists = owned_launcher(path)
    if not desktop["executable"](executable):
        raise ValueError("Сначала установите portable-apps через ./install.sh.")
    fields = {
        "Type": "Application",
        "Name": "Портативные приложения",
        "Comment": "Управление портативными приложениями",
        "Exec": desktop["launch_command"](str(executable)),
        "Icon": str(icon),
        "Terminal": "false",
        "Categories": "System;",
        MARKER: "true",
    }
    content = "[Desktop Entry]\n" + "".join(f"{key}={desktop['escape'](value)}\n" for key, value in fields.items())
    if not exists or path.read_text(encoding="utf-8") != content:
        desktop["atomic"](path, content, desktop["validate"], exclusive=not exists)


def remove_launcher(path):
    if owned_launcher(path):
        path.unlink()
        return True
    return False


def hook_installed(path):
    if not os.path.lexists(path):
        return False
    if (path.is_symlink() or not path.is_file()
            or HOOK_MARKER not in path.read_text(encoding="utf-8").splitlines()):
        raise ValueError(f"Путь хука portable-apps занят — {path}")
    return True


def install_hook(path, exists):
    script = shlex.quote(str(Path(__file__).resolve()))
    content = f"#!/bin/sh\n{HOOK_MARKER}\nexec python3 -B {script} --refresh-icon\n"
    if not exists or path.read_text(encoding="utf-8") != content:
        desktop["atomic"](path, content, exclusive=not exists)
    path.chmod(0o700)


def update_icon(directory, palette):
    if directory.is_symlink():
        raise ValueError(f"Каталог иконки менеджера является символической ссылкой — {directory}")
    content = render_icon(palette)
    path = directory / icon_name(content)
    if os.path.lexists(path):
        if not owns_icon(path) or path.read_text(encoding="utf-8") != content:
            raise ValueError(f"Путь иконки менеджера занят — {path}")
    else:
        desktop["atomic"](path, content, exclusive=True)
    return path


def remove_icons(directory):
    if directory.is_symlink() or not directory.is_dir():
        return
    for path in directory.glob("portable-apps-*.svg"):
        if owns_icon(path):
            path.unlink()
    if not any(directory.iterdir()):
        directory.rmdir()


def manage_launcher(action, path, executable, directory, palette, hook):
    if action == "--remove-launcher":
        installed = hook_installed(hook)
        removed = remove_launcher(path)
        if installed:
            hook.unlink()
        remove_icons(directory)
        return removed
    if action == "--refresh-icon" and not owned_launcher(path):
        return False
    exists = hook_installed(hook) if action == "--launcher" else False
    owned_launcher(path)
    if not desktop["executable"](executable):
        raise ValueError("Сначала установите portable-apps через ./install.sh.")
    icon = update_icon(directory, palette)
    install_launcher(path, executable, icon)
    if action == "--launcher":
        install_hook(hook, exists)
    return True


def main(action):
    if action not in {"--launcher", "--remove-launcher", "--refresh-icon"}:
        raise ValueError("Укажите --launcher, --remove-launcher или --refresh-icon.")
    home = Path.home()
    data_home = Path(os.environ.get("XDG_DATA_HOME") or home / ".local/share")
    path = data_home / "applications" / FILENAME
    executable = home / ".local/bin/portable-apps"
    directory = data_home / "portable-apps/manager-icon"
    palette = home / ".local/state/omarchy/current/theme/colors.toml"
    hook = home / ".config/omarchy/hooks/theme-set.d/portable-apps-icon"
    if not data_home.exists() and action == "--refresh-icon":
        return
    data_home.mkdir(parents=True, exist_ok=True)
    fd = os.open(data_home, os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        changed = manage_launcher(action, path, executable, directory, palette, hook)
    finally:
        os.close(fd)
    if action == "--launcher":
        print(f"Ярлык менеджера и обновление иконки установлены — {path}")
    elif action == "--remove-launcher":
        print(f"Ярлык менеджера {'удалён' if changed else 'отсутствует'}, тематизация удалена — {path}")


if __name__ == "__main__":
    try:
        main(*sys.argv[1:])
    except (OSError, ValueError) as error:
        print(error, file=sys.stderr)
        sys.exit(1)
