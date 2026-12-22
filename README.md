# portable-apps 0.1.0

[Русская версия](README.ru.md) · [Changelog (Russian)](CHANGELOG.md)

portable-apps manages portable Linux applications on Omarchy. It registers standalone executables and extracted application directories without moving them. Each registration has its own launcher, so you can keep and manage multiple versions of the same application. The interface is in Russian. Applications can be registered from any accessible absolute path. Launchers stay in your user applications directory. Moving an application outside your home directory does not extend the manager’s trash permissions.

## Install or update

You need Omarchy with its built-in menu commands, Python 3.11 or later, Bash, standard Linux utilities, `desktop-file-validate`, `gio`, and `notify-send`. No third-party Python packages are required.

Clone the repository or extract its source archive into a directory you intend to keep. From that directory, run:

```bash
./install.sh
```

The installer runs the test suite, then updates `~/.local/bin/portable-apps` and verifies the installed copy. If the manager already has a launcher, the installer also refreshes its icon. Keep the checkout at the same path if you install the launcher: the Omarchy theme hook runs the icon generator from that directory.

## Use the manager

```bash
"$HOME/.local/bin/portable-apps"
"$HOME/.local/bin/portable-apps" "/absolute/path/to/a/file-or-directory"
```

Running without arguments opens the list of registered applications. Passing a path opens the menu for that file or directory. After a successful operation, a path-based invocation exits, while the general manager returns to the list. If an operation fails, you can correct the settings or try again.

When registering an application, review its name, version, executable, arguments, icon, and categories. If the original `.desktop` file points directly to the executable in its `Exec` field, portable-apps reuses its metadata and arguments. You can enter launch options manually for applications that use a wrapper.

If a launcher goes missing, open its registration and choose **Restore Launcher** («Восстановить ярлык»). **Remove Registration** («Удалить регистрацию») removes the entry and its launcher. To move the application itself to the trash, first approve the deletion target in the editor, then check the absolute path in the confirmation dialog. Confirmation requires the full path to fit on screen.

### Categories

In the registration settings, open **Categories** («Категории»). The selection menu supports multiple categories and preselects current values, including additional categories from the original launcher. Apply an empty selection to omit the `Categories` field.

For manual entry, separate Desktop Entry category codes with semicolons, for example `Development;Game;`. Use the `X-` prefix for custom categories. The manager removes duplicates and validates the resulting launcher with `desktop-file-validate`. [Desktop Menu Specification](https://specifications.freedesktop.org/menu/1.1/desktop-entry-extensions.html)

### Application icons

Use an icon shipped with the application, select a local SVG or PNG, or download one over HTTP or HTTPS. Downloads have a 10-second deadline. The manager reports the result and offers a retry if the download fails. It validates icons before adding them to its library.

## Optional Omarchy launcher

```bash
./install.sh --launcher
```

Look for **Портативные приложения** in the Omarchy launcher. This entry opens the general manager without a terminal window and does not create an application registration.

The manager's SVG icon uses the active Omarchy theme's accent, foreground, and background colors. A dedicated user hook refreshes it when the theme changes. The launcher points to a new SVG path when the palette changes, leaving the GTK icon cache and the `omarchy-breeze` index alone.

Remove the manager's launcher, generated SVGs, and theme hook with:

```bash
./install.sh --remove-launcher
```

Registered applications and their icons are kept separately.

## Optional Thunar integration

```bash
./install.sh --thunar
```

This adds the **Портативное приложение** custom action to the user's `Thunar/uca.xml`. It opens portable-apps with the path to one selected local file or directory. When invoked from the folder background, Thunar supplies the open directory. Use the Omarchy launcher entry to open the general manager.

The installer backs up an existing `uca.xml`, preserves other actions, and avoids duplicate entries on repeated runs. If an open Thunar instance does not show the new action, restart Thunar after any ongoing file operations finish. [Thunar Custom Actions documentation](https://docs.xfce.org/xfce/thunar/custom-actions)

## Architecture and local data

- **Menus.** The manager calls Omarchy's native menu commands and reports results through `notify-send`. It uses headless Quickshell to measure text with Qt and `hyprctl` to determine available screen width. Regular menus can fall back to Pango estimates. Deletion confirmation requires verified Qt metrics and monitor geometry.
- **Registry and launchers.** The JSON registry is written atomically under a file lock. Launchers retain supported Desktop Entry field codes and are validated before installation. The manager checks ownership before replacing a launcher. Default application associations are preserved.
- **Deletion.** The manager checks resolved paths, the object's identity, overlaps with other registrations, and signs of user data before calling `gio trash`. Resource locations and timestamps help distinguish bundled assets from user projects.
- **Theming.** `manager-icon.svg.in` is the SVG template and `generate_manager_icon.py` resolves the palette through `omarchy-theme-color`, with a built-in fallback palette. Previously generated SVGs remain available until the manager launcher is removed, so a client holding an older icon path can still load it.

| Path | Purpose |
| --- | --- |
| `~/.config/portable-apps/registry.json` | Application registrations |
| `~/.config/portable-apps/registry.lock` | Registry lock |
| `~/.local/share/portable-apps/icons/` | Registered application icons |
| `~/.local/share/applications/portable-<id>.desktop` | Per-registration launchers |
| `$XDG_DATA_HOME/applications/portable-apps.desktop` | Optional manager launcher |
| `$XDG_DATA_HOME/portable-apps/manager-icon/` | Generated manager icons |
| `~/.config/omarchy/hooks/theme-set.d/portable-apps-icon` | Optional theme-change hook |

The manager launcher and its generated icons default to `~/.local/share` when `XDG_DATA_HOME` is unset. Thunar integration defaults to `~/.config` when `XDG_CONFIG_HOME` is unset.

## Development

Run the tests from the checkout:

```bash
python3 -B -m unittest -v test_portable_apps
```

The tests use temporary directories, Desktop Entry validation, isolated `gio` calls, and simulated Omarchy menu responses. Edit the source in the checkout, then run `./install.sh` to update your installed copy.
