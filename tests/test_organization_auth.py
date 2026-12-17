import unittest
from unittest.mock import patch, MagicMock
from uuid import uuid4
from fastapi import HTTPException
from app.auth import principal, require_writer, Principal, current_user

class OrganizationAuthTests(unittest.TestCase):
    def test_missing_token(self):
        with self.assertRaises(HTTPException) as exc:
            current_user(None)
        self.assertEqual(exc.exception.status_code, 401)

    @patch("app.auth.connection")
    def test_nonmember_denied(self, connection):
        connection.return_value.__enter__.return_value.execute.return_value.fetchone.return_value = None
        with self.assertRaises(HTTPException) as exc:
            principal("user-a", uuid4())
        self.assertEqual(exc.exception.status_code, 403)

    @patch("app.auth.connection")
    def test_membership_derives_permissions(self, connection):
        org = uuid4()
        connection.return_value.__enter__.return_value.execute.return_value.fetchone.return_value = {
            "role": "viewer", "groups": ["workspace"]
        }
        p = principal("user-a", org)
        self.assertEqual(p.tenant, str(org))
        self.assertFalse(p.admin)
        with self.assertRaises(HTTPException) as exc:
            require_writer(p)
        self.assertEqual(exc.exception.status_code, 403)

    def test_admin_is_role_derived(self):
        self.assertTrue(Principal("a", "org", (), "owner").admin)
        self.assertFalse(Principal("a", "org", (), "member").admin)
