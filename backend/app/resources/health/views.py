from fastapi import APIRouter, Request, Response, status

from app.resources.health.services import check_health, check_worker

router = APIRouter(tags=["health"])
# Every call starts a job, so it is not for the public.
worker_router = APIRouter(tags=["health"])


@router.get("/health")
async def health(request: Request, response: Response) -> dict[str, str]:
    result = await check_health(request.app.state.pool, request.app.state.redis)
    return _with_status(result, response)


@worker_router.post("/health/worker")
async def worker_health(response: Response) -> dict[str, str]:
    return _with_status(await check_worker(), response)


def _with_status(result: dict[str, str], response: Response) -> dict[str, str]:
    if any(value != "ok" for value in result.values()):
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return result
