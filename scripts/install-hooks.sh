#!/bin/sh
# Points git at the repo's hooks. Run once after cloning.
set -e
cd "$(git rev-parse --show-toplevel)"
chmod +x .githooks/*
git config core.hooksPath .githooks
echo "Hooks installed from .githooks/"
echo "Optional: list extra blocked terms, one per line, in .git/info/blocked-terms"
