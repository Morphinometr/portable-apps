import contextlib
import io
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import runpy
import tempfile
import unittest
import xml.etree.ElementTree as ET

import generate_manager_icon
import install_launcher
import install_thunar
from unittest.mock import Mock, patch
import subprocess
import time
import threading
import shlex

APP = runpy.run_path(str(Path(__file__).with_name("portable-apps")))["discover"].__globals__


class PortableAppsTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name)
        self.programs = self.home / "Programs"
        self.first = self.programs / "Example-1.2-linux"
        self.second = self.programs / "Example-2.0-beta"
        for directory in (self.first, self.second):
            directory.mkdir(parents=True)
            self.make_exe(directory / "example")
        overrides = patch.dict(APP, HOME=self.home, CONFIG=self.home / "config",
                               APPLICATIONS=self.home / "entries", ICONS=self.home / "icons")
        overrides.start()
        self.addCleanup(overrides.stop)
        monitor = patch.object(APP["MenuLayout"], "monitor_width", return_value=1000)
        monitor.start()
        self.addCleanup(monitor.stop)
        metrics = patch.dict(APP, qt_text_widths=lambda family, labels: [
            APP["text_width"](family, size, text, weight) for size, text, weight in labels
        ])
        metrics.start()
        self.addCleanup(metrics.stop)
        self.record = APP["discover"](self.first)
        self.other = APP["discover"](self.second)
        self.registry = {row["id"]: row for row in (self.record, self.other)}

    def make_exe(self, path, content="#!/bin/sh\nexit 0\n"):
        path.write_text(content)
        path.chmod(0o700)
        return path

    def check(self, target, identity=None):
        return APP["deletion_check"](self.record, self.registry, target, identity)

    def test_register_executable_and_directory_outside_home(self):
        foreign = self.home / "shared" / "Tool-1.2"
        foreign.mkdir(parents=True)
        program = self.make_exe(foreign / "tool")
        personal = self.home / "personal"
        with patch.dict(APP, HOME=personal, APPLICATIONS=personal / ".local/share/applications"):
            for source in (foreign, program):
                record = APP["discover"](source)
                self.assertEqual(record["exe"], str(program))
                APP["write_launcher"](record)
                self.assertEqual(APP["launcher"](record).parent, APP["APPLICATIONS"])
            program.chmod(0o600)
            for source in (foreign, program):
                with self.assertRaisesRegex(ValueError, "Исполняемый файл не найден"):
                    APP["discover"](source)

    def test_omarchy_menu_stdout(self):
        cases = [
            ("select", ("Пункт", "  Метка\tПодпись  "), "  Метка\tПодпись  \n", "  Метка\tПодпись  "),
            ("input", ("Текст",), "  строка\tзначение  \n\n", "  строка\tзначение  "),
            ("input", ("Текст",), "\n", ""),
            ("file", ("Файл", "/tmp", "png"), "/tmp/Рисунок .png\n", "/tmp/Рисунок .png"),
        ]
        for command, args, stdout, expected in cases:
            with self.subTest(command=command, stdout=stdout), patch.object(
                    subprocess, "run", return_value=subprocess.CompletedProcess([], 0, stdout)):
                self.assertEqual(APP["menu"](command, *args), expected)

    def test_text_input_minimum_width_and_monitor_limit(self):
        result = subprocess.CompletedProcess([], 0, "значение\n")
        with patch.object(subprocess, "run", return_value=result) as run:
            APP["menu"]("input", "Название")
            self.assertEqual(run.call_args.args[0][-2:], ["--width", "600"])
            APP["menu"]("input", "URL иконки", input_minimum=800)
            self.assertEqual(run.call_args.args[0][-2:], ["--width", "800"])
            with patch.object(APP["MenuLayout"], "monitor_width", return_value=700):
                APP["menu"]("input", "URL иконки", input_minimum=800)
                self.assertEqual(run.call_args.args[0][-2:], ["--width", "700"])
            APP["choose"]("Категория", ["Графика"])
            self.assertLess(int(run.call_args.args[0][-1]), 600)

    def test_icon_notification_uses_reported_id(self):
        responses = [subprocess.CompletedProcess([], 0, "42\n"),
                     subprocess.CompletedProcess([], 0, "")]
        with patch.object(subprocess, "run", side_effect=responses) as run:
            identifier = APP["icon_notification"]("Загрузка иконки…", loading=True)
            APP["icon_notification"]("Иконка загружена.", identifier)
        self.assertEqual(identifier, 42)
        self.assertIn("--print-id", run.call_args_list[0].args[0])
        self.assertEqual(run.call_args_list[1].args[0][3:5], ["--replace-id", "42"])

    def test_icon_download_http_retry_and_result_replacement(self):
        image = b'<svg xmlns="http://www.w3.org/2000/svg"><path/></svg>'

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_GET(self):
                if self.path == "/missing":
                    self.send_error(404)
                elif self.path == "/slow":
                    self.send_response(200)
                    self.end_headers()
                    try:
                        for _ in range(30):
                            self.wfile.write(b"x")
                            self.wfile.flush()
                            time.sleep(.02)
                    except OSError:
                        pass
                else:
                    self.send_response(200)
                    self.end_headers()
                    self.wfile.write(image)

        with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            root = f"http://127.0.0.1:{server.server_port}"
            try:
                input_menu = Mock(side_effect=[root + "/missing", root + "/icon"])
                choose = Mock(return_value="Повторить ввод URL")
                notify = Mock(side_effect=[101, None, 102, None])
                with patch.dict(APP, menu=input_menu, choose=choose, icon_notification=notify):
                    self.assertEqual(APP["download_icon_menu"](), image)
                self.assertEqual(input_menu.call_args.kwargs["input_minimum"], 800)
                self.assertEqual(notify.call_args_list[0].args, ("Загрузка иконки…",))
                self.assertEqual(notify.call_args_list[1].args,
                                 ("Иконка не найдена на сервере (HTTP 404).", 101))
                self.assertEqual(notify.call_args_list[3].args, ("Иконка загружена.", 102))
                choose.assert_called_once()
                with patch.dict(APP, ICON_TIMEOUT=.12), self.assertRaisesRegex(
                        ValueError, "Истекло время ожидания"):
                    APP["download_icon"](root + "/slow")
            finally:
                server.shutdown()
                thread.join()

    def test_icon_download_error_can_return_to_editor(self):
        choose = Mock(return_value="Вернуться к параметрам")
        notify = Mock()
        with patch.dict(APP, menu=lambda *_args, **_kwargs: "не URL", choose=choose,
                        icon_notification=notify), self.assertRaises(APP["Cancel"]):
            APP["download_icon_menu"]()
        choose.assert_called_once()
        notify.assert_called_once_with("Укажите корректный URL иконки с протоколом HTTP или HTTPS.", None)

    def test_omarchy_multiple_and_cancellation(self):
        for expected in (["  Метка\tПодпись ", "строка\n"], []):
            stdout = json.dumps(expected, ensure_ascii=False) + "\n"
            with patch.object(subprocess, "run", return_value=subprocess.CompletedProcess([], 0, stdout)):
                self.assertEqual(APP["menu"]("select", "Выбор", "Пункт", "--", "--multiple"), expected)
        for command, args in (("select", ("Пункт", "--", "--multiple")),
                              ("input", ("Текст",)), ("file", ("Файл", "/tmp", "png"))):
            with self.subTest(command=command), patch.object(
                    subprocess, "run", return_value=subprocess.CompletedProcess([], 1, "")):
                with self.assertRaises(APP["Cancel"]):
                    APP["menu"](command, *args)

    def test_omarchy_context_registration_menu(self):
        responses = [
            subprocess.CompletedProcess([], 0, "Зарегистрировать приложение\n"),
            subprocess.CompletedProcess([], 1, ""),
            subprocess.CompletedProcess([], 0, "Выход\n"),
        ]
        with patch.object(subprocess, "run", side_effect=responses) as run:
            APP["main"](self.first)
        self.assertEqual(run.call_count, 3)
        actions, editor, _ = (call.args[0] for call in run.call_args_list)
        self.assertEqual(actions[-3:-1], ["--", "--width"])
        self.assertEqual(actions[1], "Портативные приложения")
        self.assertEqual(actions[2:-3], ["Зарегистрировать приложение", "Выход"])
        self.assertEqual(editor[1], "Параметры регистрации")
        self.assertEqual(editor[-3:-1], ["--", "--width"])
        self.assertIn("Исполняемый файл — ~/Programs/Example-1.2-linux/example", editor)
        self.assertFalse((APP["CONFIG"] / "registry.json").exists())

    def test_registration_navigation_by_launch_mode(self):
        for source in (self.first, self.first / "example", None):
            with self.subTest(source=source):
                APP["save"]({})
                actions = ["Зарегистрировать приложение", "Сохранить"]
                if source is None:
                    actions.append("Выход")
                choose, notify = Mock(side_effect=actions), Mock()
                with patch.dict(APP, choose=choose, notify=notify, selected_path=lambda _: self.first):
                    APP["main"](source)
                self.assertEqual(choose.call_count, len(actions))
                notify.assert_called_once_with("Регистрация сохранена.")
                records = list(APP["read_registry"]().values())
                self.assertEqual(len(records), 1)
                self.assertTrue(APP["launcher"](records[0]).exists())

    def test_version_operation_navigation_by_launch_mode(self):
        operations = {
            "Редактировать регистрацию": ["Сохранить"],
            "Восстановить ярлык": [],
            "Удалить регистрацию": ["Удалить регистрацию"],
            "Удалить программу и регистрацию": [],
        }
        record = {**self.record, "target": [self.record["exe"], self.check(Path(self.record["exe"]))]}
        for source in (self.first, None):
            for action, followup in operations.items():
                with self.subTest(source=source, action=action):
                    APP["launcher"](record).unlink(missing_ok=True)
                    APP["save"]({record["id"]: record, self.other["id"]: self.other})
                    actions = ["1. " + APP["label"](record), action, *followup]
                    if source is None:
                        actions.append("Выход")
                    choose, notify, trash = Mock(side_effect=actions), Mock(), Mock()
                    with patch.dict(APP, choose=choose, notify=notify, trash=trash):
                        APP["main"](source)
                    self.assertEqual(choose.call_count, len(actions))
                    self.assertEqual(notify.call_count, 1)
                    saved = APP["read_registry"]()
                    self.assertEqual(saved[self.other["id"]], self.other)
                    if action.startswith("Удалить"):
                        self.assertNotIn(record["id"], saved)
                    else:
                        self.assertIn(record["id"], saved)
                        self.assertTrue(APP["launcher"](record).exists())
                    self.assertEqual(trash.call_count, int(action.startswith("Удалить программу")))
                    if source is None:
                        prompt, options = choose.call_args.args[:2]
                        self.assertEqual(prompt, "Портативные приложения")
                        self.assertTrue(any(self.other["exe"].replace(str(self.home), "~") in item for item in options))

    def test_failed_restore_can_be_retried_in_version_menu(self):
        APP["save"]({self.record["id"]: self.record})
        choose = Mock(side_effect=["1. " + APP["label"](self.record),
                                   "Восстановить ярлык", "Восстановить ярлык"])
        write_launcher = Mock(side_effect=[OSError("Ошибка записи"), None])
        notify = Mock()
        with patch.dict(APP, choose=choose, write_launcher=write_launcher, notify=notify):
            APP["main"](self.first)
        self.assertEqual([call.args[0] for call in choose.call_args_list],
                         ["Портативные приложения", "Управление версией", "Управление версией"])
        self.assertEqual([call.args[0] for call in notify.call_args_list],
                         ["Ошибка записи", "Ярлык восстановлен."])

    def test_failed_registry_write_keeps_editor_parameters(self):
        choose = Mock(side_effect=["Зарегистрировать приложение",
                                   "Название — " + self.record["title"], "Сохранить", "Сохранить"])
        save = APP["save"]
        persist = Mock(side_effect=[OSError("Ошибка реестра"), None])
        def save_on_retry(registry):
            persist(registry)
            save(registry)

        notify = Mock()
        with patch.dict(APP, choose=choose, menu=lambda *_: "Новое название",
                        save=save_on_retry, notify=notify):
            APP["main"](self.first)
        self.assertEqual(choose.call_count, 4)
        self.assertIn("Название — Новое название", choose.call_args.args[1])
        self.assertEqual(next(iter(APP["read_registry"]().values()))["title"], "Новое название")
        self.assertEqual([call.args[0] for call in notify.call_args_list],
                         ["Ошибка реестра", "Регистрация сохранена."])

    def test_category_multiple_selection_preserves_existing_options(self):
        responses = [
            subprocess.CompletedProcess([], 0, "Выбрать категории\n"),
            subprocess.CompletedProcess([], 0, json.dumps(["Графика", "3DGraphics", "Разработка"])),
        ]
        with patch.object(subprocess, "run", side_effect=responses) as run:
            value = APP["edit_categories"]("Graphics;3DGraphics;X-Custom;")
        command = run.call_args_list[1].args[0]
        self.assertIn("--multiple", command)
        self.assertEqual([command[index + 1] for index, arg in enumerate(command) if arg == "--selected"],
                         ["Графика", "3DGraphics", "X-Custom"])
        self.assertEqual(value, "Graphics;3DGraphics;Development;")
        record = {**self.record, "category": value}
        APP["write_launcher"](record)
        self.assertIn("Categories=" + value, APP["launcher"](record).read_text())

    def test_category_manual_input_and_empty_multiple_selection(self):
        with patch.dict(APP, choose=Mock(return_value="Ввести вручную"),
                        menu=Mock(return_value=" Development ;Development;X-Local_1 ")):
            self.assertEqual(APP["edit_categories"]("Utility;"), "Development;X-Local_1;")
        with self.assertRaises(ValueError):
            APP["category_codes"]("Graphics;некорректный код")
        with patch.dict(APP, choose=Mock(side_effect=["Выбрать категории", []])):
            self.assertEqual(APP["edit_categories"]("Graphics;"), "")
        self.assertNotIn("Categories=", APP["desktop"]({**self.record, "category": ""}))

    def test_manager_launcher_install_launch_and_remove(self):
        output = self.home / "manager-args"
        executable = self.make_exe(self.home / "Менеджер % и пробел", '#!/bin/sh\nprintf "%s" "$#" > '
                                   + shlex.quote(str(output)) + "\n")
        path = APP["APPLICATIONS"] / install_launcher.FILENAME
        APP["save"](self.registry)
        APP["write_launcher"](self.record)
        registered_launcher = APP["launcher"](self.record)
        install_launcher.install_launcher(path, executable, "package-x-generic")
        original = path.read_bytes()
        self.assertIn("Name=Портативные приложения", original.decode())
        self.assertIn("Terminal=false", original.decode())
        self.assertNotIn("X-Portable-Apps-ID", original.decode())
        install_launcher.install_launcher(path, executable, "package-x-generic")
        self.assertEqual(path.read_bytes(), original)
        subprocess.run(["gio", "launch", str(path)], check=True)
        for _ in range(100):
            if output.is_file() and output.read_text() == "0":
                break
            time.sleep(.02)
        self.assertEqual(output.read_text(), "0")
        self.assertTrue(install_launcher.remove_launcher(path))
        self.assertFalse(install_launcher.remove_launcher(path))
        self.assertEqual(APP["read_registry"](), self.registry)
        self.assertTrue(registered_launcher.is_file())

    def test_manager_icon_theme_hook_refresh_and_cleanup(self):
        path = self.home / "applications/portable-apps.desktop"
        directory = self.home / "portable-apps/manager-icon"
        hook = self.home / "hooks/theme-set.d/portable-apps-icon"
        palette = self.home / "colors.toml"
        palette.write_text('accent = "#112233"\n')
        executable = self.first / "example"
        args = path, executable, directory, palette, hook

        self.assertTrue(install_launcher.manage_launcher("--launcher", *args))
        self.assertTrue(os.access(hook, os.X_OK))
        self.assertIn("--refresh-icon", hook.read_text())
        first = next(directory.glob("*.svg"))
        self.assertIn(str(first), path.read_text())
        self.assertIn("#112233", first.read_text())
        self.assertTrue(install_launcher.manage_launcher("--refresh-icon", *args))
        self.assertEqual(list(directory.glob("*.svg")), [first])

        palette.write_text('accent = "#665544"\nforeground = "#201010"\nbackground = "#ffffff"\n')
        self.assertTrue(install_launcher.manage_launcher("--refresh-icon", *args))
        second, = set(directory.glob("*.svg")) - {first}
        self.assertIn("#665544", second.read_text())
        self.assertIn(str(second), path.read_text())
        self.assertNotIn(str(first), path.read_text())

        unrelated = directory / "portable-apps-unrelated.svg"
        unrelated.write_text("<svg/>")
        other_hook = hook.with_name("omarchy-breeze")
        other_hook.write_text("# existing hook")
        self.assertTrue(install_launcher.manage_launcher("--remove-launcher", *args))
        self.assertFalse(path.exists())
        self.assertFalse(hook.exists())
        self.assertFalse(first.exists())
        self.assertFalse(second.exists())
        self.assertEqual(unrelated.read_text(), "<svg/>")
        self.assertEqual(other_hook.read_text(), "# existing hook")
        self.assertFalse(install_launcher.manage_launcher("--refresh-icon", *args))
        self.assertFalse(path.exists())

    def test_manager_icon_validates_palette_values(self):
        palette = self.home / "colors.toml"
        palette.touch()
        stdout = "accent\t#AABBCC\nforeground\turl(bad)\nbackground\t#223344\n"
        with patch.object(subprocess, "check_output", return_value=stdout):
            svg = generate_manager_icon.render_icon(palette)
        root = ET.fromstring(svg)
        self.assertEqual(root.attrib["viewBox"], "0 0 64 64")
        for color in ("#aabbcc", "#ffcead", "#223344"):
            self.assertIn(color, svg)
        self.assertNotIn("url(", svg)

    def test_manager_launcher_preserves_foreign_file_and_symlink(self):
        path = self.home / install_launcher.FILENAME
        foreign = self.home / "foreign.desktop"
        foreign.write_text("[Desktop Entry]\nName=Другое приложение\n")
        for symlink in (False, True):
            with self.subTest(symlink=symlink):
                if symlink:
                    path.symlink_to(foreign)
                else:
                    path.write_bytes(foreign.read_bytes())
                with self.assertRaisesRegex(ValueError, "Путь ярлыка менеджера занят"):
                    install_launcher.install_launcher(path, self.first / "example", "package-x-generic")
                with self.assertRaisesRegex(ValueError, "Путь ярлыка менеджера занят"):
                    install_launcher.remove_launcher(path)
                self.assertEqual(path.read_bytes(), foreign.read_bytes())
                path.unlink()

    def test_manager_executable_cannot_be_registered(self):
        installed = self.home / ".local/bin/portable-apps"
        installed.parent.mkdir(parents=True)
        self.make_exe(installed)
        alias = self.first / "manager-alias"
        alias.hardlink_to(installed)
        for path in (installed, alias):
            with self.subTest(path=path), self.assertRaisesRegex(ValueError, "нельзя зарегистрировать"):
                APP["discover"](path)
        record = {**self.record, "exe": str(alias)}
        choose = Mock(side_effect=["Сохранить", "Отмена"])
        notify = Mock()
        with patch.dict(APP, choose=choose, notify=notify), self.assertRaises(APP["Cancel"]):
            APP["edit"](record, self.registry)
        notify.assert_called_once_with("Менеджер portable-apps нельзя зарегистрировать как приложение.")
        self.assertFalse((APP["CONFIG"] / "registry.json").exists())
        self.assertFalse(APP["launcher"](record).exists())

    def test_thunar_action_preserves_existing_config_and_backup(self):
        config = self.home / "Thunar/uca.xml"
        config.parent.mkdir()
        executable = self.home / "Диск %f с пробелом"/ "portable-apps"
        original = (b'<?xml version="1.0" encoding="UTF-8"?>\n'
                    b'<actions><!-- comment -->\n'
                    b'<action><name>Terminal</name><command>term %f</command></action>\n'
                    b'<action><name>Archive</name><command>archive %F</command></action>\n'
                    b'</actions>\n')
        config.write_bytes(original)
        changed, backup = install_thunar.install_action(config, executable)
        self.assertTrue(changed)
        self.assertEqual(backup.read_bytes(), original)
        current = config.read_bytes()
        self.assertTrue(current.startswith(original.split(b"</actions>")[0]))
        root = ET.fromstring(current)
        self.assertEqual([node.findtext("name") for node in root], ["Terminal", "Archive", "Портативное приложение"])
        action = root[-1]
        self.assertEqual(action.findtext("range"), "1-1")
        self.assertEqual(action.findtext("patterns"), "*")
        self.assertTrue(all(action.find(file_type) is not None for file_type in install_thunar.FILE_TYPES))
        self.assertEqual(shlex.split(action.findtext("command")), ["exec", str(executable).replace("%", "%%"), "%f"])
        self.assertEqual(install_thunar.install_action(config, executable), (False, None))
        self.assertEqual(config.read_bytes(), current)
        self.assertEqual(list(config.parent.glob("*.bak")), [backup])

    def test_thunar_inherits_defaults_and_rejects_malformed_xml(self):
        config = self.home / "Thunar/uca.xml"
        default_xml = self.home / "default.xml"
        default_xml.write_text("<actions><action><name>Default terminal</name></action></actions>")
        changed, backup = install_thunar.install_action(config, self.first / "example", [default_xml])
        self.assertTrue(changed)
        self.assertIsNone(backup)
        self.assertEqual(ET.parse(config).getroot()[0].findtext("name"), "Default terminal")
        config.write_text("<actions")
        with self.assertRaises(ET.ParseError):
            install_thunar.install_action(config, self.first / "example")
        self.assertEqual(config.read_text(), "<actions")

    def test_path_picker_width_and_absolute_value(self):
        path = self.first / "example"
        result = subprocess.CompletedProcess([], 0, "1. ~/Programs/Example-1.2-linux/example\n")
        with patch.object(subprocess, "run", return_value=result) as run:
            self.assertEqual(APP["pick"]("Исполняемый файл", [path]), path)
        self.assertEqual(run.call_args.args[0][-3:-1], ["--", "--width"])

    def test_confirmation_displays_entire_absolute_path(self):
        path = str(self.first / "example")
        prompt = "Переместить в корзину?"
        action = "Подтвердить"
        result = subprocess.CompletedProcess([], 0, "Отмена\n")
        layout = APP["MenuLayout"]()
        with patch.object(subprocess, "run", return_value=result) as run:
            with self.assertRaises(APP["Cancel"]):
                APP["confirm"](prompt, action, path, layout=layout)
            command = run.call_args.args[0]
            self.assertEqual(command[1:-3], [path, action, "Отмена"])
            layout.available = layout.heading_width(path)
            with self.assertRaises(APP["Cancel"]):
                APP["confirm"](prompt, action, path, layout=layout)
            self.assertEqual(run.call_args.args[0][1:-3], [path, action, "Отмена"])
            layout.available -= 1
            run.reset_mock()
            with self.assertRaisesRegex(ValueError, "полный путь не помещается"):
                APP["confirm"](prompt, action, path, layout=layout)
            run.assert_not_called()

    def test_version_actions_keep_information_in_heading(self):
        result = subprocess.CompletedProcess([], 0, "Назад\n")
        with patch.object(subprocess, "run", return_value=result) as run:
            APP["manage"](self.record, self.registry)
        command = run.call_args.args[0]
        self.assertEqual(command[1], "Управление версией")
        self.assertEqual(command[2:-3], [
            "Редактировать регистрацию", "Зарегистрировать новую версию", "Восстановить ярлык",
            "Удалить регистрацию", "Удалить программу и регистрацию", "Назад",
        ])

    def test_adaptive_width_compact_font_and_monitor_limit(self):
        layout = APP["MenuLayout"]()
        compact = layout.width("Выбор", ["Да", "Нет"])
        label = "Информация о пакете и его исполняемом файле"
        self.assertGreater(layout.width("Выбор", [label]), compact)
        self.assertGreater(layout.width(label, ["Да"]), compact)
        layout.heading *= 2
        self.assertGreater(layout.width("Выбор", ["Да", "Нет"]), compact)
        layout.available = 270
        self.assertEqual(layout.width("Выбор", [label * 10]), 270)

    def test_qt_widths_and_shell_scale(self):
        layout = APP["MenuLayout"]()
        layout.scale = 1.5
        layout.available = 1000
        label = "Путь — /tmp/" + "Ω" * 50 + "/КОНЕЦ"
        def shape(_family, labels):
            return [973.75 if text == label else 100.0 for _, text, _ in labels]

        with patch.dict(APP, qt_text_widths=shape):
            self.assertEqual(layout.row_width(label), 1062)
            self.assertEqual(layout.width("Выбор", [label]), 667)
            layout.available = 1200
            self.assertEqual(layout.width("Выбор", [label]), 708)

    def test_confirmation_requires_verified_width(self):
        layout = APP["MenuLayout"]()
        with patch.dict(APP, qt_text_widths=lambda *_: (_ for _ in ()).throw(OSError)), patch.object(
                subprocess, "run") as run:
            with self.assertRaisesRegex(ValueError, "не удалось проверить видимость"):
                APP["confirm"]("Удаление", "Подтвердить", self.first, layout=layout)
            run.assert_not_called()

    def test_bundled_resources_and_protected_user_projects(self):
        resource_dir = self.first / "1.2/datafiles/assets/brushes"
        resource_dir.mkdir(parents=True)
        bundled = resource_dir / "sample.blend"
        bundled.touch()
        old = (self.first / "example").stat().st_mtime - 100
        os.utime(bundled, (old, old))
        self.check(self.first)
        recent = resource_dir / "custom.blend"
        recent.touch()
        os.utime(recent, (old + 200, old + 200))
        with self.assertRaisesRegex(ValueError, "Возможный пользовательский проект.*custom"):
            self.check(self.first)
        recent.unlink()
        project = self.first / "portfolio.blend"
        project.touch()
        os.utime(project, (old, old))
        with self.assertRaisesRegex(ValueError, "Возможный пользовательский проект.*portfolio"):
            self.check(self.first)
        project.unlink()
        settings = resource_dir / ".config"
        settings.mkdir()
        with self.assertRaisesRegex(ValueError, "пользовательских данных или настроек.*[.]config"):
            self.check(self.first)

    def test_versions_and_restore(self):
        (self.first / "example.desktop").write_text(
            "[Desktop Entry]\nType=Application\nName=Example\nExec=example %f\nCategories=Graphics;\n")
        record = APP["discover"](self.first)
        self.assertEqual((record["title"], record["args"]), ("Example 1.2", "%f"))
        APP["save"](self.registry)
        for item in self.registry.values():
            APP["write_launcher"](item)
        self.assertEqual(APP["read_registry"](), self.registry)
        first = APP["launcher"](self.record)
        first.unlink()
        APP["write_launcher"](self.record)
        self.assertTrue(first.exists())
        self.assertTrue(APP["launcher"](self.other).exists())

    def test_foreign_launcher_and_invalid_desktop(self):
        APP["write_launcher"](self.record)
        path = APP["launcher"](self.record)
        original = path.read_text()
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(ValueError):
            APP["write_launcher"]({**self.record, "metadata": {"Terminal": "broken"}})
        self.assertEqual(path.read_text(), original)
        path.write_text("foreign")
        with self.assertRaises(ValueError):
            APP["write_launcher"](self.record)
        self.assertEqual(path.read_text(), "foreign")

    def test_reject_unsafe_targets(self):
        link = self.first / "link"
        link.symlink_to(self.first / "example")
        for target in [self.home, self.programs, self.second, link, Path("/usr")]:
            with self.subTest(target=target), self.assertRaises(ValueError):
                self.check(target)
        self.check(self.first)
        self.other["exe"] = self.record["exe"]
        with self.assertRaises(ValueError):
            self.check(self.first)

    def test_reject_changed_identity_and_project(self):
        identity = self.check(self.first)
        self.first.rename(self.first.with_suffix(".old"))
        self.first.mkdir()
        self.make_exe(self.first / "example")
        with self.assertRaises(ValueError):
            self.check(self.first, identity)
        (self.first / "asset.blend").touch()
        with self.assertRaises(ValueError):
            self.check(self.first)

    def test_trash_failure_and_cancel(self):
        path = self.first / "example"
        self.record["target"] = [str(path), self.check(path)]
        with patch.dict(APP, confirm=lambda *args: None), patch.object(
                subprocess, "run", return_value=subprocess.CompletedProcess([], 1)) as run:
            with self.assertRaises(ValueError):
                APP["trash"](self.record, self.registry)
            self.assertEqual(run.call_args.args[0], ["gio", "trash", "--", str(path)])
        with patch.dict(APP, confirm=lambda *args: (_ for _ in ()).throw(APP["Cancel"])), patch.object(
                subprocess, "run") as run:
            with self.assertRaises(APP["Cancel"]):
                APP["trash"](self.record, self.registry)
            run.assert_not_called()
        self.assertTrue(path.exists())

    def test_gio_trash_isolated(self):
        path = self.first / "example"
        self.record["target"] = [str(path), self.check(path)]
        trash_data = self.home / "trash-data"
        trash_data.mkdir()
        with patch.dict(os.environ, HOME=str(self.home), XDG_DATA_HOME=str(trash_data)):
            with patch.dict(APP, confirm=lambda *args: None):
                APP["trash"](self.record, self.registry)
        self.assertFalse(path.exists())
        self.assertTrue((trash_data / "Trash/files/example").is_file())
        self.assertTrue((self.second / "example").is_file())

    def test_gio_launch_special_path(self):
        output = self.home / "result"
        program = self.make_exe(self.first / 'Тест % $ ` " \\ =.bin',
                                '#!/bin/sh\nprintf "%s\\n" "$@" > ' + shlex.quote(str(output)))
        record = APP["discover"](program)
        record["args"] = '"a b" %% %f'
        APP["write_launcher"](record)
        subprocess.run(["gio", "launch", str(APP["launcher"](record)), str(program)], check=True)
        for _ in range(100):
            if output.is_file() and str(program) in output.read_text():
                break
            time.sleep(.02)
        self.assertEqual(output.read_text().splitlines(), ["a b", "%", str(program)])

    def test_invalid_icons_and_registry(self):
        for data in [b"\x89PNG\r\n\x1a\n", b"<svg><script/></svg>", b'<svg><image href="https://example.org"/></svg>']:
            with self.assertRaises(ValueError):
                APP["icon_format"](data)
        self.assertEqual(APP["icon_format"](b'<svg xmlns="http://www.w3.org/2000/svg"><path/></svg>'), ".svg")
        file = APP["CONFIG"] / "registry.json"
        file.parent.mkdir()
        file.write_text("{ invalid")
        with self.assertRaises(ValueError):
            APP["read_registry"]()
        self.assertEqual(file.read_text(), "{ invalid")


if __name__ == "__main__":
    unittest.main()
