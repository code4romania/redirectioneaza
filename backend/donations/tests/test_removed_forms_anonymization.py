from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse

from donations.admin.donors import anonymize_old_donations
from donations.models.donors import Donor
from donations.models.ngos import Cause, CauseVisibilityChoices, Ngo
from donations.tests.builder import DonorTestBuilder
from donations.workers.anonymize_donors import anonymize_donor
from redirectioneaza.common.testing.client import ApexClient


@override_settings(USER_ANONYMIZATION_METHOD="sync")
class RemovedFormsAnonymizationTests(TestCase):
    def setUp(self):
        self.ngo = Ngo.objects.create(
            name="Test NGO",
            registration_number="6859662",
            email="ngo@example.com",
            has_online_tax_account=True,
        )
        self.cause = Cause.objects.create(
            ngo=self.ngo,
            name="Test Cause",
            description="Test Cause description",
            slug="test-cause",
            visibility=CauseVisibilityChoices.PUBLIC,
            allow_online_collection=True,
            bank_account="RO25RZBR6782146545912934",
            is_main=True,
        )

    def build_signed_donor(self) -> Donor:
        donor: Donor = DonorTestBuilder(cause=self.cause).with_all_fields().build()
        donor.has_signed = True
        donor.save(update_fields=["has_signed"])
        return donor

    def assert_anonymized(self, donor: Donor) -> None:
        donor.refresh_from_db()
        self.assertEqual(donor.f_name, "")
        self.assertEqual(donor.l_name, "")
        self.assertEqual(donor.get_cnp(), "")
        self.assertEqual(donor.email, "")
        self.assertEqual(donor.phone, "")
        self.assertEqual(donor.get_address(), {})
        self.assertEqual(donor.pdf_file.name, "")
        self.assertIsNotNone(donor.personal_data_removed_at)

    @patch("donations.views.ngo_account.redirections.send_email")
    def test_ngo_removing_a_form_anonymizes_it_after_notifying_the_donor(self, send_email):
        donor: Donor = self.build_signed_donor()
        donor_email: str = donor.email
        user = get_user_model().objects.create_user(email="user@example.com", password="test-password", ngo=self.ngo)
        client = ApexClient()
        client.force_login(user)

        client.post(
            reverse("my-organization:redirection-disable", args=[donor.pk]),
            {"disable_redirection": "true"},
        )

        self.assertEqual(send_email.call_args.kwargs["to_emails"], [donor_email])
        self.assert_anonymized(donor)
        self.assertFalse(donor.is_available)

    def test_deleting_an_ngo_anonymizes_its_forms(self):
        donor: Donor = self.build_signed_donor()

        self.ngo.delete()

        self.assert_anonymized(donor)
        self.assertIsNone(donor.ngo)
        self.assertIsNone(donor.cause)

    def test_deleting_an_ngo_leaves_other_ngos_forms_untouched(self):
        other_ngo = Ngo.objects.create(name="Other NGO", registration_number="14841555", email="other@example.com")
        other_cause = Cause.objects.create(ngo=other_ngo, name="Other Cause", description="Other", slug="other")
        other_donor: Donor = DonorTestBuilder(cause=other_cause).with_all_fields().build()

        self.ngo.delete()

        other_donor.refresh_from_db()
        self.assertNotEqual(other_donor.email, "")
        self.assertIsNone(other_donor.personal_data_removed_at)

    def test_queued_anonymization_does_not_restore_a_deleted_ngo(self):
        donor: Donor = self.build_signed_donor()

        with patch("donations.signals.schedule_donors_anonymization"):
            self.ngo.delete()

        anonymize_donor(donor_id=donor.pk)

        self.assert_anonymized(donor)
        self.assertIsNone(donor.ngo)

    def test_old_donations_job_anonymizes_forms_without_an_organization(self):
        donor: Donor = self.build_signed_donor()
        Donor.objects.filter(pk=donor.pk).update(ngo=None, cause=None)

        anonymize_old_donations()

        self.assert_anonymized(donor)
