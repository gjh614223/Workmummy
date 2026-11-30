#!/usr/bin/env bash
# Workmummy 一键安装器（macOS / Linux）
#
# 用法:
#   curl -fsSL https://raw.githubusercontent.com/gjh614223/Workmummy/main/install.sh | bash
#   bash install.sh            # 从 GitHub 下载并安装
#   bash install.sh --local    # 从当前源码目录安装（开发/离线场景）
#
# 安装完成后：完全退出 WorkBuddy（含托盘进程）再重启，技能列表才会刷新。
set -euo pipefail

REPO="gjh614223/Workmummy"
SKILL_NAME="workmummy"
SKILLS_DIR="${HOME}/.workbuddy/skills"
TARGET="${SKILLS_DIR}/${SKILL_NAME}"
LOCAL_MODE=0
FORCE=0

for arg in "$@"; do
  case "$arg" in
    --local) LOCAL_MODE=1 ;;
    --force) FORCE=1 ;;
    -h|--help)
      sed -n '2,12p' "$0"
      exit 0 ;;
    *) echo "未知参数: $arg" >&2; exit 2 ;;
  esac
done

PYTHON_BIN=""
for candidate in python3 python; do
  if command -v "$candidate" >/dev/null 2>&1; then
    if "$candidate" -c 'import sys; sys.exit(0 if sys.version_info>=(3,8) else 1)' 2>/dev/null; then
      PYTHON_BIN="$candidate"
      break
    fi
  fi
done
if [ -z "$PYTHON_BIN" ]; then
  echo "需要 Python 3.8 或更高版本，请先安装。" >&2
  exit 1
fi

TMP_DIR=""
cleanup() { [ -n "$TMP_DIR" ] && rm -rf "$TMP_DIR"; }
trap cleanup EXIT

if [ "$LOCAL_MODE" -eq 1 ]; then
  SOURCE_DIR="$(cd "$(dirname "$0")" && pwd)"
  echo "从本地源码安装：${SOURCE_DIR}"
else
  command -v curl >/dev/null 2>&1 || { echo "需要 curl，或改用 --local 模式。" >&2; exit 1; }
  TMP_DIR="$(mktemp -d)"
  echo "正在下载 ${REPO} ..."
  curl -fsSL "https://github.com/${REPO}/archive/refs/heads/main.zip" -o "${TMP_DIR}/skill.zip"
  if command -v unzip >/dev/null 2>&1; then
    unzip -q "${TMP_DIR}/skill.zip" -d "${TMP_DIR}"
  elif command -v tar >/dev/null 2>&1; then
    tar -xf "${TMP_DIR}/skill.zip" -C "${TMP_DIR}"
  else
    echo "需要 unzip 或 tar。" >&2
    exit 1
  fi
  SOURCE_DIR="$(find "${TMP_DIR}" -mindepth 1 -maxdepth 2 -type d -name "$SKILL_NAME" | head -n 1)"
  if [ -z "$SOURCE_DIR" ]; then
    SOURCE_DIR="$(find "${TMP_DIR}" -mindepth 1 -maxdepth 1 -type d | head -n 1)"
  fi
  [ -n "$SOURCE_DIR" ] || { echo "压缩包内容为空。" >&2; exit 1; }
fi

ARGS="install --target ${TARGET}"
[ "$FORCE" -eq 1 ] && ARGS="${ARGS} --force"

"$PYTHON_BIN" "${SOURCE_DIR}/scripts/installer.py" ${ARGS}

echo ""
echo "完成。后续步骤："
echo "  1. 完全退出 WorkBuddy（含托盘进程）后重新启动"
echo "  2. 在「专家·技能·连接器 → 技能」中确认 ${SKILL_NAME} 已启用"
echo "  3. 新建任务后可直接说「根据我的电脑配置部署本地大模型」"
echo "  4. 命令行入口：~/.local/bin/workmummy help"
