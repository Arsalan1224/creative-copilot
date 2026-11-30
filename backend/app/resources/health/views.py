from fastapi import APIRouter, Request, Response, status

from app.resources.health.services import check_health

router = APIRouter(tags=["health"])


@router.get("/health")
async def health(request: Request, response: Response) -> dict[str, str]:
    result = await check_health(request.app.state.pool, request.app.state.redis)
    if any(value != "ok" for value in result.values()):
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return result
