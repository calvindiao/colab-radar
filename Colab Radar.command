#!/bin/sh
# Finder entry point. Start offline, without reading credentials or connecting to Google.
cd "$(dirname "$0")" || exit 1
exec ./colab-radar menu
