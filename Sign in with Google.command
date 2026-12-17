#!/bin/sh
# Finder shortcut. Sign in read-only, then show eligibility without requesting a runtime.
cd "$(dirname "$0")" || exit 1
./colab-radar login && ./colab-radar account
result=$?
if [ -t 0 ]; then
    printf '\nPress Return to close. '
    read -r reply
fi
exit "$result"
