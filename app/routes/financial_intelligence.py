"""Read-only, authenticated and client-scoped financial register preview."""

from pathlib import Path

from fastapi import APIRouter, HTTPException, Request, Response
from starlette.concurrency import run_in_threadpool

from app.accounting.financial_intelligence import MAX_BYTES, RegisterError, analyse
from app.routes.tally import _client, _parameters

router = APIRouter(prefix="/api/financial")
SAMPLE = (
    Path(__file__).resolve().parents[2]
    / "sample_data"
    / "synthetic_financial_register_apr2026.csv"
)


@router.get("/sample")
def sample():
    return Response(
        SAMPLE.read_bytes(),
        media_type="text/csv",
        headers={
            "Content-Disposition": 'attachment; filename="synthetic_financial_register_apr2026.csv"'
        },
    )


@router.post("/analyse")
async def preview(request: Request):
    client_id, period = _parameters(request, ("client_id", "period"))
    client = await run_in_threadpool(_client, client_id)
    if (
        request.headers.getlist("content-type") != ["text/csv"]
        or "content-encoding" in request.headers
    ):
        raise HTTPException(415, "Send an uncompressed UTF-8 CSV.")
    size = int(request.headers.get("content-length", 0))
    if not 0 < size <= MAX_BYTES:
        raise HTTPException(413, "Choose a non-empty CSV up to 2 MiB.")
    data = bytearray()
    async for chunk in request.stream():
        if len(data) + len(chunk) > MAX_BYTES:
            raise HTTPException(413, "CSV exceeds 2 MiB.")
        data.extend(chunk)
    if len(data) != size:
        raise HTTPException(400, "Incomplete CSV.")
    try:
        result = await run_in_threadpool(analyse, bytes(data), period)
    except RegisterError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {**result, "client_id": client_id, "client_name": client["name"]}
