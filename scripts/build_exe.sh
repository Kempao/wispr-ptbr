# Build opcional do executável local

set -euo pipefail

python -m pytest -q
python -m PyInstaller WisprPTBR.spec --noconfirm
./dist/WisprPTBR/WisprPTBR.exe --self-test --load-model
