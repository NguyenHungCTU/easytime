#!/bin/csh -f

set script_dir = `dirname "$0"`
python3 "${script_dir}/easytime.py" $argv:q
