#!/bin/bash
# Reporting must not change the job's result.
/usr/bin/python3 -IB /opt/memory_stats.py || echo "Worker memory report unavailable"
