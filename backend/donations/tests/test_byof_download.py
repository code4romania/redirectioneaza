from urllib.parse import parse_qs, urlsplit

from django.contrib.auth import get_user_model
from django.core.files.base import ContentFile
from django.http import Http404, HttpRequest
from django.http.response import HttpResponseBase
from django.test import RequestFactory, TestCase, override_settings

from donations.models.byof import OwnFormsStatusChoices, OwnFormsUpload
from donations.models.ngos import Ngo
from donations.views.download_donations.byof import handle_external_data_processing
from donations.views.ngo_account.byof import NgoBringYourOwnFormLinkView
from users.models import User

IN_MEMORY_STORAGES: dict[str, dict[str, str]] = {
    "default": {"BACKEND": "django.core.files.storage.InMemoryStorage"},
    "public": {"BACKEND": "django.core.files.storage.InMemoryStorage"},
    "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
}

# Signing a URL is done locally, so no request is made to S3
S3_STORAGES: dict[str, dict] = {
    **IN_MEMORY_STORAGES,
    "default": {
        "BACKEND": "storages.backends.s3boto3.S3Boto3Storage",
        "OPTIONS": {
            "bucket_name": "private-bucket",
            "region_name": "eu-central-1",
            "access_key": "test-access-key",
            "secret_key": "test-secret-key",
            "signature_version": "s3v4",
        },
    },
}


@override_settings(STORAGES=IN_MEMORY_STORAGES)
class ExternalDataDownloadTests(TestCase):
    """Check the XML generated from external data, from processing the CSV to downloading the result."""

    def setUp(self) -> None:
        self.ngo: Ngo = self._create_ngo(name="Test NGO", registration_number="6859662")
        self.user: User = self._create_user(email="user@example.com", ngo=self.ngo)

        self.own_upload: OwnFormsUpload = OwnFormsUpload(ngo=self.ngo, bank_account="RO25RZBR6782146545912934")
        self.own_upload.uploaded_data.save("data.csv", ContentFile(b"cnp,prenume,nume\n1800101221144,Ana,Test\n"))

    @staticmethod
    def _create_ngo(*, name: str, registration_number: str) -> Ngo:
        return Ngo.objects.create(name=name, registration_number=registration_number, email="ngo@example.com")

    @staticmethod
    def _create_user(*, email: str, ngo: Ngo) -> User:
        return get_user_model().objects.create_user(email=email, password="test-password", ngo=ngo)

    def _download(self, user: User) -> HttpResponseBase:
        # The URL is only registered when ENABLE_BYOF is on, so the view is called directly
        request: HttpRequest = RequestFactory().get("/")
        request.user = user

        return NgoBringYourOwnFormLinkView.as_view()(request, job_id=self.own_upload.pk)

    def test_processing_succeeds(self) -> None:
        handle_external_data_processing(self.own_upload.pk)

        self.own_upload.refresh_from_db()
        self.assertEqual(self.own_upload.status, OwnFormsStatusChoices.SUCCESS)

    def test_xml_is_downloaded_as_attachment(self) -> None:
        xml: bytes = b"<?xml version='1.0' encoding='utf-8'?>\n<form1 />"
        self.own_upload.result_data.save("data.xml", ContentFile(xml))

        response: HttpResponseBase = self._download(self.user)

        self.assertEqual(response.status_code, 200)
        self.assertRegex(response.headers["Content-Disposition"], r'^attachment; filename="data\w*\.xml"$')
        self.assertEqual(b"".join(response.streaming_content), xml)

    @override_settings(STORAGES=S3_STORAGES)
    def test_s3_url_forces_download(self) -> None:
        OwnFormsUpload.objects.filter(pk=self.own_upload.pk).update(result_data="own-forms/2026/12/31/data.xml")

        response: HttpResponseBase = self._download(self.user)

        self.assertEqual(response.status_code, 302)
        url_params: dict[str, list[str]] = parse_qs(urlsplit(response.headers["Location"]).query)
        self.assertEqual(url_params["response-content-disposition"], ['attachment; filename="data.xml"'])
        self.assertEqual(url_params["response-cache-control"], ["private, no-store"])
        self.assertIn("X-Amz-Signature", url_params)

    def test_xml_of_another_ngo_is_not_found(self) -> None:
        self.own_upload.result_data.save("data.xml", ContentFile(b"<form1 />"))
        other_ngo: Ngo = self._create_ngo(name="Other NGO", registration_number="36317150")
        other_user: User = self._create_user(email="other@example.com", ngo=other_ngo)

        with self.assertRaises(Http404):
            self._download(other_user)
