#!/usr/bin/env bash
set -euo pipefail

project_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
source_file="$project_dir/portable-apps"
target_dir="$HOME/.local/bin"
target_file="$target_dir/portable-apps"

cd -- "$project_dir"
case "${1:-}" in
    --thunar)
        test "$#" -eq 1
        exec python3 -B install_thunar.py
        ;;
    --launcher|--remove-launcher)
        test "$#" -eq 1
        exec python3 -B install_launcher.py "$1"
        ;;
    "")
        test "$#" -eq 0
        ;;
    *)
        printf 'Использование: ./install.sh [--thunar | --launcher | --remove-launcher]\n' >&2
        exit 2
        ;;
esac

python3 -B -m unittest -v test_portable_apps

mkdir -p -- "$target_dir"
pending_file=$(mktemp -- "$target_dir/.portable-apps.XXXXXXXX")
trap 'rm -f -- "$pending_file"' EXIT
install -m 0755 -- "$source_file" "$pending_file"
cmp -- "$source_file" "$pending_file"
mv -fT -- "$pending_file" "$target_file"
cmp -- "$source_file" "$target_file"
printf 'Пользовательская версия установлена: %s\n' "$target_file"
python3 -B install_launcher.py --refresh-icon
