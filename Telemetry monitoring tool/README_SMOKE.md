# Quick smoke tests

## UDP source + Group by Source
1. Open `config.udp.json` from the GUI (Load Config…). It already has `group_by_source: true`.
2. In a terminal, start the generator:
   - PowerShell:
     - & '.\\.venv\\Scripts\\python.exe' udp_gen.py
3. In the GUI, check "Group by Source" and click Start. You should see panels keyed by `udpA:temp_c`, etc.

## File tail source
1. Load `config.tail.json` in the GUI.
2. Start stream; edit `examples/tail_sample.jsonl` and append JSON lines to see updates.

## Notes
- CSV logging path can be set with the "Set Log CSV…" button.
- Z-threshold, alpha, and window can be tuned live.
