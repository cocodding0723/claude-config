#!/usr/bin/env bash
set -e
cd "$(dirname "$0")" \&\& python3 -m unittest -v test_approval_request.py
