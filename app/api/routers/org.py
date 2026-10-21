from fastapi import APIRouter

from app.api.deps import CurrentOrg, OrgsDep
from app.api.schemas import OrgOut, OrgPatch

router = APIRouter(prefix="/org")


@router.get("")
def get_org(org: CurrentOrg) -> OrgOut:
    return OrgOut.model_validate(org)


@router.patch("")
def update_org(body: OrgPatch, org: CurrentOrg, orgs: OrgsDep) -> OrgOut:
    orgs.update_settings(org, body.model_dump(exclude_unset=True))
    return OrgOut.model_validate(org)
