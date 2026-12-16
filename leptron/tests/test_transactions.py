# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Leptron contributors
from unittest import mock

from support import HomeTestCase
from leptron import apk, transactions


class SignerPolicy(HomeTestCase):
    def test_verified_incoming_checks_a_legacy_stored_revision(self):
        old = {"package": "org.example.game", "version_code": 1, "sha256": "a" * 64, "signers": None}
        incoming = {"signers": ["b" * 64]}
        with mock.patch.object(apk, "inspect", return_value=dict(old, signers=["b" * 64])) as check:
            self.assertEqual(transactions.signer_policy(old, "stored.apk", None, incoming), "verified")
            check.assert_called_once_with("stored.apk")
        with mock.patch.object(apk, "inspect", return_value=dict(old, signers=["c" * 64])):
            with self.assertRaisesRegex(transactions.Refusal, "signer differs"):
                transactions.signer_policy(old, "stored.apk", None, incoming)
        with mock.patch.object(apk, "inspect", side_effect=apk.SignatureVerificationError("verification failed")):
            with self.assertRaises(apk.SignatureVerificationError):
                transactions.signer_policy(old, "stored.apk", None, incoming)

    def test_trusted_signer_cannot_be_bypassed(self):
        known = {"signers": ["a" * 64]}
        with mock.patch.object(apk, "inspect") as check:
            with self.assertRaises(transactions.Refusal):
                transactions.signer_policy(known, "stored.apk", None, {"signers": None})
            with self.assertRaises(transactions.Refusal):
                transactions.signer_policy(known, "stored.apk", None, {"signers": ["b" * 64]})
            check.assert_not_called()
        self.assertEqual(transactions.signer_policy({"signers": None}, "stored.apk", None, {"signers": None}),
                         "unverified")
