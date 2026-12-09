#!/usr/bin/env python3
"""가짜 hub_report.py: 받은 인자를 FAKE_DIR/report.log 에 한 줄로 남김"""
import os
import sys

with open(os.path.join(os.environ["FAKE_DIR"], "report.log"), "a") as f:
    f.write(" ".join(sys.argv[1:]) + "\n")
