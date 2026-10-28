from fastapi import APIRouter

from app.api.deps import AnalyticsDep, CurrentOrg
from app.api.schemas import AnalyticsOut
from app.domain.services.analytics import Period

router = APIRouter(prefix="/analytics")


@router.get("")
def summary(org: CurrentOrg, analytics: AnalyticsDep, period: Period = "day") -> AnalyticsOut:
    return AnalyticsOut.model_validate(analytics.summary(org, period))
