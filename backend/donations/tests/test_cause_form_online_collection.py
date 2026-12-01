from django.test import TestCase, override_settings

from donations.forms.ngo_account import CauseForm
from donations.models.ngos import Cause, CauseVisibilityChoices, Ngo

VALID_IBAN: str = "RO25RZBR6782146545912934"


@override_settings(ENABLE_FULL_VALIDATION_IBAN=False)
class CauseFormOnlineCollectionTests(TestCase):
    def setUp(self):
        self.ngo = Ngo.objects.create(
            name="Test NGO",
            registration_number="6859662",
            email="ngo@example.com",
            has_online_tax_account=True,
        )

    @staticmethod
    def build_payload(**overrides: str) -> dict[str, str]:
        payload: dict[str, str] = {
            "bank_account": VALID_IBAN,
            "name": "Test Cause",
            "description": "Test Cause description",
            "slug": "test-cause",
            "visibility": CauseVisibilityChoices.PUBLIC,
        }
        payload.update(overrides)
        return payload

    def test_answer_is_required_for_ngo_with_tax_account(self):
        form = CauseForm(self.build_payload(), ngo_has_tax_account=True)

        self.assertFalse(form.is_valid())
        self.assertIn("allow_online_collection", form.errors)

    def test_yes_enables_online_collection(self):
        form = CauseForm(self.build_payload(allow_online_collection="True"), ngo_has_tax_account=True)

        self.assertTrue(form.is_valid(), form.errors)
        self.assertTrue(form.cleaned_data["allow_online_collection"])

    def test_no_disables_online_collection(self):
        form = CauseForm(self.build_payload(allow_online_collection="False"), ngo_has_tax_account=True)

        self.assertTrue(form.is_valid(), form.errors)
        self.assertFalse(form.cleaned_data["allow_online_collection"])

    def test_answer_is_optional_and_defaults_to_no_without_tax_account(self):
        form = CauseForm(self.build_payload(), ngo_has_tax_account=False)

        self.assertTrue(form.is_valid(), form.errors)
        self.assertFalse(form.cleaned_data["allow_online_collection"])

    def test_new_cause_has_no_preselected_answer(self):
        form = CauseForm(ngo_has_tax_account=True)

        self.assertIsNone(form["allow_online_collection"].value())

    def test_existing_cause_keeps_its_answer(self):
        cause = Cause.objects.create(
            ngo=self.ngo,
            name="Test Cause",
            description="Test Cause description",
            slug="test-cause",
            bank_account=VALID_IBAN,
            allow_online_collection=False,
        )

        form = CauseForm(instance=cause, ngo_has_tax_account=True)

        self.assertFalse(form["allow_online_collection"].value())
