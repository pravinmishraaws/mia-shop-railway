# Watch Mia work: the Mia monitor

A copy of Day 14 Mia with one addition: a step log.
After each model call and each tool call, Mia writes one
row to the table `steps` in `data/mia.db`: the time, the
conversation, the customer, the kind (model, tool,
hand-off, guard), the name, tokens in and out, the cost
in dollars, the model, ok or error, and a short note.
The page `/monitor` shows these rows.

The files:
- `mia.py` and `api.py`: Day 14, plus `log_step`.
- `monitor.py`: the two doors `/monitor` and `/monitor/data`.
- `monitor.html`: the page. It asks `/monitor/data` every
  10 seconds.
- `traffic.py` and `traffic.json`: 30 customer questions,
  sent to Mia one by one.

## Run it

From the `mia-shop` folder, with the venv on:

1. Start Mia:
   `python -m uvicorn --app-dir day-14/watch api:app`
2. In a second terminal, send the questions:
   `python day-14/watch/traffic.py`
3. Open `http://localhost:8000/monitor` in the browser.

The refund and owner questions need `TEAM_KEY` in your
`.env`, as on Day 14. `traffic.py` reads it from there.
Run `python day-14/test_mia.py` once to fill the test
results table.

Costs come from the price list in `mia.py`, as on Day 1.
A model on your own computer costs 0.

Note: the questions really pay refunds and reorder tea,
so they change `data/refunds.json` and `data/reorders.json`.
