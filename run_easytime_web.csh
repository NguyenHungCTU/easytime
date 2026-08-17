#!/bin/csh -f

set script_dir = `dirname "$0"`
python3 "${script_dir}/easytime_web.py" $argv:q
