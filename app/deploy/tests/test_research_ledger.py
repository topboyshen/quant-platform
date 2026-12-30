"""Both private views share authentication, not the underlying data load."""

import datetime as dt
import runpy
import unittest
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from fastapi import HTTPException
from qp.signals.chain_base import CST

deploy = Path(__file__).resolve().parents[1]
reader = runpy.run_path(str(deploy / "reader/qp_research_read.py"))
view = reader["ledger_view"]


class LedgerRequestTest(unittest.TestCase):
    def setUp(self):
        self.ctx = Mock()
        self.ctx.return_value.__enter__ = Mock(return_value=self.ctx.db)
        self.ctx.return_value.__exit__ = Mock(return_value=False)
        self.cookie = SimpleNamespace(cookies={"qp": "sample"})
        self.scope = patch.dict(
            view.__globals__,
            {
                "Session": self.ctx,
                "get_engine": Mock(),
                "get_settings": Mock(return_value=SimpleNamespace(cookie_name="qp")),
                "resolve_session": self.ctx.resolve,
                "brief": self.ctx.brief,
                "ledger": self.ctx.ledger,
            },
        )
        self.scope.start()
        self.addCleanup(self.scope.stop)

    def test_invalid_sessions_cannot_query_the_ledger(self):
        self.ctx.resolve.return_value = None
        for request in (SimpleNamespace(cookies={}), self.cookie):
            with self.assertRaises(HTTPException) as raised:
                view(request)
            self.assertEqual(raised.exception.status_code, 401)
        self.ctx.resolve.assert_called_once_with(self.ctx.db, "sample")
        self.ctx.ledger.assert_not_called()

    def test_same_read_only_snapshot_no_cache_no_real_data(self):
        self.ctx.ledger.return_value = {
            "day": dt.date(2025, 2, 7),
            "cash": Decimal("1.25"),
        }
        response = view(self.cookie)
        self.assertEqual(response.headers["cache-control"], "private, no-store")
        self.assertEqual(response.body, b'{"day":"2025-02-07","cash":1.25}')
        self.assertFalse(self.ctx.call_args.kwargs["autoflush"])
        self.assertEqual(
            str(self.ctx.db.execute.call_args.args[0]),
            "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY",
        )
        self.ctx.db.expunge_all.assert_called_once()
        self.ctx.db.commit.assert_not_called()
        self.ctx.brief.assert_not_called()
        db, now = self.ctx.ledger.call_args.args
        self.assertIs(db, self.ctx.db)
        self.assertEqual(now.tzinfo, CST)

    def test_session_response_is_independent(self):
        self.ctx.ledger.side_effect = RuntimeError("missing evidence")
        self.ctx.brief.return_value = {"state": "ready"}
        response = reader["session_view"](self.cookie)
        self.assertEqual(response.body, b'{"state":"ready"}')
        self.ctx.ledger.assert_not_called()

    def test_explicit_private_routes(self):
        routes = {route.path: route.methods for route in reader["app"].routes}
        self.assertEqual(routes, {"/session": {"GET"}, "/ledger": {"GET"}})
        template = (deploy / "nginx/qp-research-read.conf").read_text()
        for name in ("session", "ledger"):
            location = template.split(
                f"location = /next/api/research-library/{name}.json {{"
            )[1].split("\n}")[0]
            for directive in (
                "auth_request /_qp_research_session;",
                "if ($request_method !~ ^(GET|HEAD)$) { return 405; }",
                f"proxy_pass http://unix:/run/qp-research-read/session.sock:/{name};",
                "proxy_pass_request_body off;",
                "proxy_cache off;",
                'add_header Cache-Control "private, no-store" always;',
            ):
                self.assertIn(directive, location)
