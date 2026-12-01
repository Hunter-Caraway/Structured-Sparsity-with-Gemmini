#!/bin/bash
# runs run_jobs.sh, then writes SHA256SUMS after every other write (run.out, STATUS, logs)
cd /home/ai-user/sinv/runs/20261123-143334-rot180-stock-srv
PAR=1 bash ~/fixb/run_jobs.sh /home/ai-user/sinv/runs/20261123-143334-rot180-stock-srv /home/ai-user/sinv/runs/20261123-143334-rot180-stock-srv/jobs-in.txt > /home/ai-user/sinv/runs/20261123-143334-rot180-stock-srv/run.out 2>&1
(cd /home/ai-user/sinv/runs/20261123-143334-rot180-stock-srv && find . -type f ! -name SHA256SUMS -printf "%P\0" | sort -z | xargs -0 sha256sum) > /home/ai-user/sinv/runs/20261123-143334-rot180-stock-srv/SHA256SUMS
