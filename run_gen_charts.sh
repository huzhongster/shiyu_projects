#!/bin/bash
cd /deepagent_plc && /usr/bin/python3 gen_charts_v2.py 2>&1
echo "EXIT CODE: $?"
