"""Provide named virtual users to existing in-process scenarios. Never used by the HTTP server."""
import access
from service import Service


class PilotFixture(Service):
    def _account(self,actor,body=None):
        if type(actor) is str:
            actor=access.GRANTS.get(actor)
        return super()._account(actor,body)
