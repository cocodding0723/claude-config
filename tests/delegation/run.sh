#!/usr/bin/env bash
set -e
cd "$(dirname "$0")" && python3 -m unittest -v test_delegation.py test_apply.py
