"""Boundary smoke tests: no AWS or PostgreSQL credentials required."""
import unittest
from unittest.mock import MagicMock, patch
from uuid import uuid4

from fastapi.testclient import TestClient

from app.auth import Principal, principal, require_writer
from services.document_service.main import app


class DocumentServiceTests(unittest.TestCase):
    def setUp(self):
        self.org = str(uuid4())
        self.owner = Principal(subject="cognito-sub-1", tenant=self.org, groups=("workspace",), role="owner")
        app.dependency_overrides[require_writer] = lambda: self.owner
        app.dependency_overrides[principal] = lambda: self.owner
        self.client = TestClient(app)

    def tearDown(self):
        app.dependency_overrides.clear()

    def test_health(self):
        r = self.client.get("/health/live")
        self.assertEqual(r.status_code, 200)

    @patch("app.routes.document_routes.connection")
    @patch("app.routes.document_routes.client")
    def test_upload_uses_authenticated_organization_and_owner(self, aws_client, db_connection):
        aws_client.return_value.generate_presigned_url.return_value = "https://s3.example/upload"
        conn = db_connection.return_value.__enter__.return_value
        r = self.client.post("/api/documents/uploads", json={"filename": "policy.pdf"})
        self.assertEqual(r.status_code, 201)
        self.assertEqual(r.json()["headers"]["Content-Type"], "application/octet-stream")
        insert_args = conn.execute.call_args.args[1]
        self.assertEqual(insert_args[1], self.org)
        self.assertEqual(insert_args[3], self.owner.subject)

    def test_rejects_unsupported_extension(self):
        r = self.client.post("/api/documents/uploads", json={"filename": "run.exe"})
        self.assertEqual(r.status_code, 400)

    @patch("app.routes.document_routes.connection")
    def test_list_scoped_to_organization(self, db_connection):
        conn = db_connection.return_value.__enter__.return_value
        conn.execute.return_value.fetchall.return_value = []
        r = self.client.get("/api/documents")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json(), {"documents": []})
        sql, params = conn.execute.call_args.args
        self.assertIn("organization_id = %s", sql)
        self.assertEqual(params[0], self.org)
        self.assertEqual(params[1], self.owner.subject)


if __name__ == "__main__":
    unittest.main()
