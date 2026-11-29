#!/usr/bin/env bash
# One-click installer for workbuddy-local-llm-setup (macOS / Linux)
# Usage: curl -fsSL https://raw.githubusercontent.com/gjh614223/workbuddy-local-llm-setup/main/install.sh | bash
set -euo pipefail

REPO="gjh614223/workbuddy-local-llm-setup"
SKILL_NAME="workbuddy-local-llm-setup"
SKILLS_DIR="${HOME}/.workbuddy/skills"
TARGET="${SKILLS_DIR}/${SKILL_NAME}"
TMP_DIR="$(mktemp -d)"

echo "Installing ${SKILL_NAME} to ${TARGET}"
mkdir -p "${SKILLS_DIR}"

if ! command -v curl >/dev/null 2>&1; then
  echo "curl is required but not found." >&2
  exit 1
fi

curl -fsSL "https://github.com/${REPO}/archive/refs/heads/main.zip" -o "${TMP_DIR}/skill.zip"

if command -v unzip >/dev/null 2>&1; then
  unzip -q "${TMP_DIR}/skill.zip" -d "${TMP_DIR}"
elif command -v tar >/dev/null 2>&1; then
  tar -xf "${TMP_DIR}/skill.zip" -C "${TMP_DIR}"
else
  echo "unzip or tar is required." >&2
  exit 1
fi

SOURCE="$(find "${TMP_DIR}" -mindepth 1 -maxdepth 1 -type d | head -n 1)"
if [ -z "${SOURCE}" ]; then
  echo "Archive is empty." >&2
  exit 1
fi

if [ -d "${TARGET}" ]; then
  echo "Existing installation found at ${TARGET}; replacing it."
  rm -rf "${TARGET}"
fi
cp -R "${SOURCE}" "${TARGET}"
rm -rf "${TMP_DIR}"

echo "Done. Skill installed at ${TARGET}"
echo "Restart WorkBuddy to load the skill."
