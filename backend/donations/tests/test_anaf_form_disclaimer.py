from datetime import UTC, datetime
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils.translation import gettext

from donations.models.ngos import Cause, CauseVisibilityChoices, Ngo
from donations.views.ngo_account.causes import is_anaf_form_outdated
from redirectioneaza.common.testing.client import ApexClient

FROZEN_NOW: datetime = datetime(2026, 2, 1, tzinfo=UTC)
DISCLAIMER_MESSAGE: str = (
    "The form is built on the latest 230 form available from ANAF. "
    "It may be changed by the authorities. "
    "If it is changed, it will be updated on the platform right away."
)


@patch("donations.views.ngo_account.causes.timezone.now", return_value=FROZEN_NOW)
class AnafFormOutdatedTests(TestCase):
    @override_settings(ANAF_FORM_YEAR=2025)
    def test_outdated_when_form_is_from_a_previous_year(self, _now):
        self.assertTrue(is_anaf_form_outdated())

    @override_settings(ANAF_FORM_YEAR=2026)
    def test_not_outdated_when_form_is_from_the_current_year(self, _now):
        self.assertFalse(is_anaf_form_outdated())


@patch("donations.views.ngo_account.causes.timezone.now", return_value=FROZEN_NOW)
class AnafFormDisclaimerViewTests(TestCase):
    def setUp(self):
        self.client = ApexClient()
        self.ngo = Ngo.objects.create(
            name="Test NGO",
            registration_number="6859662",
            email="ngo@example.com",
        )
        Cause.objects.create(
            ngo=self.ngo,
            name="Test Cause",
            description="Test Cause description",
            slug="test-cause",
            visibility=CauseVisibilityChoices.PUBLIC,
            bank_account="RO25RZBR6782146545912934",
            is_main=True,
        )
        self.user = get_user_model().objects.create_user(
            email="user@example.com",
            password="test-password",
            ngo=self.ngo,
        )
        self.client.force_login(self.user)

    @override_settings(ANAF_FORM_YEAR=2025)
    def test_form_page_shows_disclaimer_before_the_new_form_is_released(self, _now):
        response = self.client.get(reverse("my-organization:form"))

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context["show_anaf_form_change_disclaimer"])
        self.assertContains(response, gettext(DISCLAIMER_MESSAGE))

    @override_settings(ANAF_FORM_YEAR=2026)
    def test_form_page_hides_disclaimer_after_the_new_form_is_released(self, _now):
        response = self.client.get(reverse("my-organization:form"))

        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.context["show_anaf_form_change_disclaimer"])
        self.assertNotContains(response, gettext(DISCLAIMER_MESSAGE))
