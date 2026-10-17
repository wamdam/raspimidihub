#!/bin/bash
while true; do date; /home/dk/develop/raspimidihub/marketing/socialmedia2/.venv/bin/python -m announce.extract_video_tips; sleep 86400; done
