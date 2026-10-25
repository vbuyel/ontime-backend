from urllib.parse import urlencode

from app.domain.entities import Client, Organization
from app.domain.ports import TokenSigner


class Links:
    """Public links put into client messages. Their tokens are signed, so nothing is stored for them."""

    def __init__(self, base_url: str, record_signer: TokenSigner, unsubscribe_signer: TokenSigner) -> None:
        self.base_url = base_url
        self.record_signer = record_signer
        self.unsubscribe_signer = unsubscribe_signer

    def booking(self, org: Organization, **prefill: str) -> str:
        """`prefill` (`service`, `staff`, `date`, `time`) preselects the wizard, e.g. for a freed time."""
        query = f"?{urlencode(prefill)}" if prefill else ""
        return f"{self.base_url}/b/{org.slug}{query}"

    def requests(self) -> str:
        """The cabinet page where the owner confirms new records."""
        return f"{self.base_url}/app/requests"

    def record(self, org: Organization, record_id: int) -> str:
        return self.record_page(self.record_token(org.id, record_id))

    def record_page(self, token: str) -> str:
        return f"{self.base_url}/c/{token}"

    def record_token(self, org_id: int, record_id: int) -> str:
        return self.record_signer.dumps({"o": org_id, "r": record_id})

    def read_record_token(self, token: str) -> tuple[int, int] | None:
        """(organization id, record id); None for a tampered token."""
        data = self.record_signer.loads(token)
        return (data["o"], data["r"]) if data else None

    def unsubscribe(self, client: Client) -> str:
        return f"{self.base_url}/u/{self.unsubscribe_signer.dumps({'c': client.id})}"
