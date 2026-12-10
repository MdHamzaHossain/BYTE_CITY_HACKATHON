"""Night Watch: real-time rule engine for Byte City Bank."""
import logging

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from .night import Night
from .validate import Invalid, parse_body, validate_event

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
log = logging.getLogger("decide")

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
NIGHTS = {}  # session_id -> Night


@app.get("/health")
async def health():
    return {"status": "ok"}


@app.post("/decide")
async def decide(request: Request):
    try:
        event = validate_event(parse_body(await request.body()), NIGHTS)
    except Invalid as err:
        return JSONResponse({"error": err.code}, status_code=400)
    except Exception:
        log.exception("validation crashed")
        return JSONResponse({"error": "INVALID_FIELD"}, status_code=400)
    night = NIGHTS.get(event["session_id"])
    if night is None:  # validate_event guarantees this is a SESSION_START
        night = NIGHTS[event["session_id"]] = Night(event["session_id"], event["config"])
    status, body = await night.submit(event)
    return JSONResponse(body, status_code=status)
