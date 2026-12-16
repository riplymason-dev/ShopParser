#!/usr/bin/env bash
# Сборка portable-версии для Windows x64 на Linux.
# Нужно: python3, pip, curl, x86_64-w64-mingw32-gcc (пакет gcc-mingw-w64-x86-64).
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"; ROOT="$(dirname "$HERE")"
OUT="${1:-$ROOT/dist}"; APP="$OUT/ShopParser"; TMP="$OUT/.build"
PY_URL="https://github.com/astral-sh/python-build-standalone/releases/download/20241206/cpython-3.12.8+20241206-x86_64-pc-windows-msvc-install_only.tar.gz"
VERSION="$(sed -n 's/^VERSION = "\(.*\)"/\1/p' "$ROOT/shop_parser.py" | head -1)"
[ -n "$VERSION" ] || { echo "Не найден VERSION в shop_parser.py"; exit 1; }
ZIP="ShopParser_Windows_v${VERSION}.zip"
echo "Версия: $VERSION -> $ZIP"
rm -rf "$APP" "$TMP"; mkdir -p "$APP/app" "$TMP/wheels"

echo "1/5 Python для Windows"
curl -sL -o "$TMP/py.tar.gz" "$PY_URL"; tar -xzf "$TMP/py.tar.gz" -C "$TMP"; mv "$TMP/python" "$APP/python"
( cd "$APP/python" && rm -rf include libs Scripts Lib/test Lib/idlelib Lib/tkinter Lib/turtledemo Lib/ensurepip tcl \
    DLLs/_tkinter.pyd DLLs/tcl*.dll DLLs/tk*.dll && find . -name "*.pdb" -delete && find . -name __pycache__ -prune -exec rm -rf {} + )

echo "2/5 Библиотеки"
pip download -q --platform win_amd64 --python-version 3.12 --only-binary=:all: -d "$TMP/wheels" \
    -r "$ROOT/requirements.txt" playwright colorama
for w in "$TMP"/wheels/*.whl; do python3 -c "import zipfile,sys;zipfile.ZipFile(sys.argv[1]).extractall(sys.argv[2])" "$w" "$APP/python/Lib/site-packages"; done

echo "3/5 ShopParser.exe"
x86_64-w64-mingw32-windres "$HERE/res.rc" -O coff -o "$TMP/res.o" --include-dir "$HERE"
x86_64-w64-mingw32-gcc -O2 -s -municode -mwindows -static -o "$APP/ShopParser.exe" "$HERE/launcher.c" "$TMP/res.o"
x86_64-w64-mingw32-gcc -O2 -s -municode -DCONSOLE -static -o "$APP/ShopParser-console.exe" "$HERE/launcher.c" "$TMP/res.o"

echo "4/5 Файлы программы"
cp "$ROOT/shop_parser.py" "$APP/app/"; cp "$HERE/КАК ЗАПУСТИТЬ.txt" "$APP/"; cp "$ROOT/LICENSE" "$APP/LICENSE.txt"

echo "5/5 Архив"
( cd "$OUT" && ZIP="$ZIP" python3 - <<'PY'
import zipfile, os
with zipfile.ZipFile(os.environ['ZIP'], 'w', zipfile.ZIP_DEFLATED, compresslevel=9) as z:
    for root, _, files in os.walk('ShopParser'):
        for f in files:
            p = os.path.join(root, f); z.write(p, p)
PY
)
rm -rf "$TMP"; echo "Готово: $OUT/$ZIP"
