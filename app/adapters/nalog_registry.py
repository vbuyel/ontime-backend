# Public payer registry of the Ministry of Taxes and Duties (МНС), no key required.
# GET https://grp.nalog.gov.by/api/grp-public/data?unp=<9 digits>&charset=UTF-8&type=json
#   200 → {"row": {"vunp", "vnaimp" (full name), "vnaimk" (short name), "vpadres" (address), "dreg",
#                  "nmns", "vmns", "ckodsost", "vkods" (status, e.g. "Действующий"), "dlikv", "vlikv"}}
#   400 → {"status": 400, "message": "Нет данных по запросу", ...} when the УНП is unknown.
import httpx

from app.domain.errors import RegistryUnavailable
from app.domain.ports import CompanyInfo, CompanyRegistry

URL = "https://grp.nalog.gov.by/api/grp-public/data"


class NalogRegistry(CompanyRegistry):
    def lookup(self, unp: str) -> CompanyInfo | None:
        try:
            response = httpx.get(URL, params={"unp": unp, "charset": "UTF-8", "type": "json"}, timeout=5)
        except httpx.HTTPError as error:
            raise RegistryUnavailable from error
        if response.status_code in (400, 404):
            return None
        if response.is_error:
            raise RegistryUnavailable
        row = response.json()["row"]
        return CompanyInfo(name=row["vnaimk"] or row["vnaimp"], address=row["vpadres"])
