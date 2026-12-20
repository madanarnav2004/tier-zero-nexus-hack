# Needle Studio

A local pickup desk. Click **Get label** or **Refresh** to request one order's customer-facing status through the OpenAI Python SDK with Fireworks Nexus Auto. Only the phase and label instructions go to the model. Opening the page sends no model requests.

Run from this directory with Python 3.10 or later.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
# Set FIREWORKS_API_KEY in your shell or in a local .env file.
.venv/bin/python app.py
```

Open [the pickup desk](http://127.0.0.1:8766). Requests can incur [Fireworks charges](https://fireworks.ai/pricing). Keep your .env private and untracked. The desk binds to loopback and does not retry requests.

The SDK destination is the single `base_url` line in `app.py`. To use [Nexus Auto](https://docs.fireworks.ai/nexus/auto) directly, set it to `https://api.fireworks.ai/inference/v1` and restart.
