#!/bin/sh
set -eu
cd "$(dirname "$0")"

previous=
drop_previous_overrides=0
while [ "$#" -gt 0 ]; do
  case "$1" in
    --from)
      [ "$#" -ge 2 ] && [ -d "$2" ] || {
        echo "Usage: sh upgrade.sh [--from PREVIOUS_KIT_DIRECTORY] [--drop-previous-overrides]" >&2
        exit 2
      }
      previous=$2
      shift 2
      ;;
    --drop-previous-overrides)
      drop_previous_overrides=1
      shift
      ;;
    *)
      echo "Usage: sh upgrade.sh [--from PREVIOUS_KIT_DIRECTORY] [--drop-previous-overrides]" >&2
      exit 2
      ;;
  esac
done

if [ -n "$previous" ]; then
  if [ -f "$previous/.env" ] && [ ! -e .env ]; then
    cp -p "$previous/.env" .env
    echo "Copied .env from $previous"
  fi
  for name in compose.override.yml compose.override.yaml; do
    if [ -f "$previous/$name" ] && [ ! -e "$name" ]; then
      if [ "$drop_previous_overrides" = "1" ]; then
        echo "Ignoring reviewed previous override: $previous/$name"
      else
        echo "ERROR: $previous/$name is active in the previous installation." >&2
        echo "Review it and copy it to $(pwd)/$name explicitly before upgrading." >&2
        echo "If it is obsolete, rerun with --drop-previous-overrides." >&2
        exit 1
      fi
    fi
  done
fi

if [ ! -f .env ]; then
  echo "ERROR: .env is missing; refusing to start a different or empty deployment." >&2
  echo "Copy the previous .env or use --from PREVIOUS_KIT_DIRECTORY. Fresh installs must use start.sh." >&2
  exit 1
fi

for name in compose.override.yml compose.override.yaml; do
  if [ -f "$name" ]; then
    echo "Local Compose override active: $name"
    if grep -Eq '^[[:space:]]*(command|entrypoint):' "$name" && [ "${HYPERAGENT_UPGRADE_ALLOW_COMMAND_OVERRIDE:-0}" != "1" ]; then
      echo "ERROR: $name overrides the image command or entrypoint." >&2
      echo "Review it against the new image, or explicitly set HYPERAGENT_UPGRADE_ALLOW_COMMAND_OVERRIDE=1." >&2
      exit 1
    fi
  fi
done

docker load -i image.tar
exec sh start.sh
