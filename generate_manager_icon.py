"""Render the manager icon from the active Omarchy palette."""
import hashlib
from pathlib import Path
import re
from string import Template
import subprocess


TEMPLATE = Path(__file__).with_name("manager-icon.svg.in")
DEFAULT_COLORS = {"accent": "#7d82d9", "foreground": "#ffcead", "background": "#060b1e"}
ICON_ID = 'id="portable-apps-manager-icon"'


def theme_colors(palette):
    colors = DEFAULT_COLORS.copy()
    if not palette.is_file():
        return colors
    try:
        result = subprocess.check_output(
            ["omarchy-theme-color", "--file", str(palette), "--all"],
            text=True, timeout=5, stderr=subprocess.DEVNULL,
        )
    except (OSError, subprocess.SubprocessError):
        return colors
    for line in result.splitlines():
        key, _, value = line.partition("\t")
        if key in colors and re.fullmatch(r"#[0-9a-fA-F]{6}", value):
            colors[key] = value.lower()
    return colors


def render_icon(palette):
    return Template(TEMPLATE.read_text(encoding="utf-8")).substitute(theme_colors(palette))


def icon_name(content):
    return "portable-apps-" + hashlib.sha256(content.encode("utf-8")).hexdigest() + ".svg"


def owns_icon(path):
    if path.is_symlink() or not path.is_file():
        return False
    try:
        content = path.read_text(encoding="utf-8")
    except UnicodeError:
        return False
    return ICON_ID in content and path.name == icon_name(content)
