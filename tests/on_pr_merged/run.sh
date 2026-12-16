#!/usr/bin/env bash
set -e
cd "$(dirname "$0")" && python3 -m unittest -v test_on_pr_merged.py
