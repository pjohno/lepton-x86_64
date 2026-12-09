#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Host stage, after the pinned submodule is verified and the workflow is locked.
# Preserve the manifest project name so existing repo Git stores stay usable.
set -Eeuo pipefail
source_tree=${1:?Missing pinned hardware source}
mirror=${2:?Missing mirror destination}
revision=$(git -C "$source_tree" rev-parse HEAD)
[[ ! -L "$mirror" ]] || { echo 'Waydroid mirror is a symlink' >&2; exit 1; }
if [[ ! -d "$mirror" ]]; then
  git init --bare --quiet "$mirror"
fi
git -C "$mirror" fetch --quiet --no-tags "$source_tree" "$revision"
git -C "$mirror" update-ref refs/heads/lineage-18.1-new "$revision"
echo "[INFO] Local Waydroid sync source: $revision (verified hardware submodule)"
