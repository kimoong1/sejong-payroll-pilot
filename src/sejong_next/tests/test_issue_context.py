"""P22 issuer preconditions and signed P21A compatibility, using temporary data."""
if __package__:
    from .pilot_fixture import PilotFixture
else:
    from pilot_fixture import PilotFixture
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import excelio
import service
if __package__:
    from .test_ledger import body, correction
else:
    from test_ledger import body, correction


class TestIssueContext(unittest.TestCase):
    def setUp(self):
        db=TemporaryDirectory()
        self.addCleanup(db.cleanup)
        self.store=PilotFixture(db.name)
        self.first=self.store.change("editor","sample",body())
        self.store.change("approver","approve",body(id=self.first))

    def issue(self,**args):
        return self.store.export("editor","edit",body(base=1,**args))

    def test_pre_context_workbook_requests_reissue_without_changing_approval(self):
        # Mimic the previous issuer, retaining a valid token and original signature.
        old_make=excelio.make_edit
        def legacy(data,token,key,**ignored):
            return old_make(data,token,key)
        with patch.object(excelio,"make_edit",legacy):
            previous=self.issue()
        original=self.store.status('approver')
        with self.assertRaisesRegex(service.Problem,'이전 서식') as failure:
            self.store.change('editor','correct',correction('A01',previous))
        self.assertEqual(failure.exception.status,412)
        self.assertEqual(self.store.status('approver'),original)
        self.assertGreater(self.store.change('editor','correct',correction('A01',self.issue())),self.first)

    def test_issue_from_outdated_screen_does_not_create_another_ticket(self):
        for invalid_base in (True,1.0,"1",None):
            with self.assertRaises(service.Problem) as bad:
                self.store.export("editor","edit",body(base=invalid_base))
            self.assertEqual(bad.exception.status,409)
        held=self.store.change("editor","correct",correction("A01",self.issue(id=self.first),balance=False))
        state=self.store.status("editor")
        for cursor in (self.first,True,"2",held+1):
            with self.assertRaises(service.Problem) as failure:
                self.issue(id=cursor)
            self.assertEqual(failure.exception.status,409)
        self.assertEqual(self.store.status("editor"),state)
        with self.store.tx(False) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM exports").fetchone()[0],1)
        signed=self.issue(id=held)
        self.assertEqual(excelio.read_edit_context(signed,self.store.editkey)[2:],(1,held))
        self.assertEqual(self.store.status("editor")["profiles"]["A01"]["batch"],self.first)
