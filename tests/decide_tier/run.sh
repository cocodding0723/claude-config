#!/usr/bin/env bash
set -e
cd "$(dirname "$0")" && python3 -m unittest -v test_decide_tier.py
