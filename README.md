# FogGuard

Fog-aware connection risk engine: alerts only when a delayed first train really threatens the second leg.

```
src/fogguard/engine.py    confidence, risk levels, hysteresis/cooldown, backup ranking (pure)
src/fogguard/handlers.py  ingest_update + evaluate_connection Lambdas
src/fogguard/runtime.py   in-memory (offline) or DynamoDB/EventBridge/SNS backends
src/fogguard/sim.py       simulated clock + replay
server.py, ui/index.html  local demo (no dependencies)
template.yaml             SAM: DynamoDB, EventBridge bus, SNS, 2 Lambdas, 1-min tick
fixtures/, tests/         scenarios and tests
```

## Commands (VS Code terminal, from the repo root)
```
python -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
pytest -q
python server.py                                       # open http://localhost:8000
cfn-lint template.yaml                                 # offline template check
sam validate --lint --region eu-west-2                 # needs SAM CLI + any AWS profile
sam build && sam deploy --guided                       # optional real deploy
```
Real deploy test: POST `{"trip_id":"t1","trip":{...},"delay_s":480}` to the `UpdatesApiUrl` output.
