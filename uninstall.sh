#!/usr/bin/env bash
# Workmummy 卸载器（macOS / Linux）
#
# 用法:
#   bash uninstall.sh --yes
#
# 默认保留已下载的模型权重（模型由 Ollama 管理，不属于本技能）。
set -uo pipefail

SKILL_NAME="workmummy"
SKILLS_DIR="${HOME}/.workbuddy/skills"
TARGET="${SKILLS_DIR}/${SKILL_NAME}"
CONFIRM=0

for arg in "$@"; do
  case "$arg" in
    --yes|-y) CONFIRM=1 ;;
    -h|--help) sed -n '2,7p' "$0"; exit 0 ;;
    *) echo "未知参数: $arg" >&2; exit 2 ;;
  esac
done

if [ ! -f "${TARGET}/scripts/installer.py" ]; then
  echo "未找到已安装的 ${SKILL_NAME}（${TARGET}），无需卸载。"
  exit 0
fi

PYTHON_BIN=""
for candidate in python3 python; do
  if command -v "$candidate" >/dev/null 2>&1; then
    PYTHON_BIN="$candidate"
    break
  fi
done
if [ -z "$PYTHON_BIN" ]; then
  echo "需要 Python 才能卸载，请先安装 Python。" >&2
  exit 1
fi

ARGS="uninstall --target ${TARGET}"
[ "$CONFIRM" -eq 1 ] && ARGS="${ARGS} --yes"

"$PYTHON_BIN" "${TARGET}/scripts/installer.py" ${ARGS}
status=$?

if [ "$status" -eq 10 ]; then
  echo ""
  echo "加 --yes 参数以确认执行卸载。"
  exit 0
fi
exit $status
