#!/usr/bin/env bash
# Run from a regular SSH terminal with VS Code disconnected.
set -euo pipefail
umask 077
backup=${POD_EDITOR_DIR:-/workspace/.pod-editor}
archive=$backup/editor.tar
cd "$HOME"
paths=(.vscode-server/extensions .vscode-server/data/Machine
       .codex/sessions .codex/archived_sessions .codex/session_index.jsonl)
case ${1:-} in
  save)
    mkdir -p "$backup"
    present=()
    for path in "${paths[@]}"; do
      if [[ -e $path ]]; then present+=("$path"); fi
      if [[ -f $archive ]] && tar -tf "$archive" "$path" >/dev/null 2>&1 && [[ ! -e $path ]]; then
        echo "Missing $path. Restore before saving on a new pod." >&2
        exit 1
      fi
    done
    [[ -d .vscode-server/extensions ]] || { echo "No remote extensions found." >&2; exit 1; }
    tmp=$(mktemp "$backup/editor.XXXXXXXX")
    trap 'rm -f "$tmp"' EXIT
    tar -cf "$tmp" "${present[@]}"
    mv -f "$tmp" "$archive"
    echo "Saved $archive"
    ;;
  restore)
    [[ -f $archive ]] || { echo "No snapshot yet. Run save on the original pod first." >&2; exit 1; }
    for path in "${paths[@]}"; do
      if [[ -e $path || -L $path ]]; then
        echo "$HOME/$path already exists. Restore only on a fresh pod before connecting VS Code." >&2
        exit 1
      fi
    done
    tar -xkf "$archive"
    echo "Restored remote extensions, machine settings and saved Codex history."
    ;;
  *) echo "Usage: bash cloud/pod_editor.sh save|restore" >&2; exit 2 ;;
esac
