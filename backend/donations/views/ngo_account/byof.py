from pathlib import PurePosixPath

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import FileResponse, Http404, HttpRequest
from django.http.response import HttpResponseBase
from django.shortcuts import redirect
from django.urls import reverse, reverse_lazy
from django.utils.decorators import method_decorator
from django.utils.http import content_disposition_header
from django.utils.translation import gettext_lazy as _
from storages.backends.s3 import S3Storage

import utils.constants.memory
from donations.forms.ngo_account import BringYourOwnDataForm
from donations.models.byof import OwnFormsUpload
from donations.models.ngos import Ngo
from donations.views.download_donations.byof import handle_external_data_processing
from donations.views.ngo_account.common import FileDownloadProxy, NgoBaseListView
from redirectioneaza.common.async_wrapper import async_wrapper
from users.models import User


class NgoBringYourOwnFormView(NgoBaseListView):
    template_name = "ngo-account/byof/main.html"
    title = _("Generate from external data")
    paginate_by = 8
    tab_title = "external"
    sidebar_item_target = "org-byof"
    context_object_name = "archive_jobs"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)

        user: User = self.request.user
        ngo: Ngo | None = user.ngo if user.ngo else None

        context.update(
            {
                "user": user,
                "ngo": ngo,
                "title": self.title,
                "active_tab": self.tab_title,
                "size_limit": 2 * utils.constants.memory.MEBIBYTE,
                "size_limit_warning": _("File size must not exceed {mb} MB").format(mb=2),
                "django_form": BringYourOwnDataForm(),
            }
        )

        return context

    def get_queryset(self):
        return OwnFormsUpload.objects.filter(ngo=self.request.user.ngo).select_related("ngo").order_by("-date_created")

    @method_decorator(login_required(login_url=reverse_lazy("login")))
    def post(self, request: HttpRequest, *args, **kwargs):
        user: User = request.user

        ngo: Ngo | None = user.ngo if user.ngo else None
        if not ngo:
            messages.error(request, _("You need to add your NGO's information first."))
            return redirect(reverse_lazy("my-organization:presentation"))

        form = BringYourOwnDataForm(request.POST, request.FILES)

        if not form.is_valid():
            error_values = list(form.errors.values())
            all_errors = []
            for error_list in error_values:
                all_errors.extend(error_list)
            messages.error(request, ", ".join(all_errors))
            return redirect(reverse("my-organization:byof"))

        own_upload = form.save(commit=False)
        own_upload.ngo = ngo
        own_upload.save()

        async_wrapper(handle_external_data_processing, own_upload_id=own_upload.pk)

        messages.success(request, _("The uploaded data file will be processed soon."))

        return redirect(reverse("my-organization:byof"))


class NgoBringYourOwnFormLinkView(FileDownloadProxy):
    model = OwnFormsUpload
    s3_url_expiration_seconds: int = 60

    @method_decorator(login_required(login_url=reverse_lazy("login")))
    def get(self, request: HttpRequest, job_id, *args, **kwargs) -> HttpResponseBase:
        user: User = request.user

        if not self.is_user_valid(user):
            raise Http404

        download: OwnFormsUpload | None = self.get_downloadable_object(user=user, pk=job_id)

        # Check that the job exists and has an XML file
        if not download or not download.result_data:
            raise Http404

        storage = download.result_data.storage
        filename: str = PurePosixPath(download.result_data.name).name

        # Browsers ignore the link's `download` attribute after a redirect to another domain, so S3 has to send the
        # file as an attachment. Custom domain URLs are not signed, and S3 would ignore these parameters.
        if isinstance(storage, S3Storage) and not storage.custom_domain:
            url: str = storage.url(
                download.result_data.name,
                parameters={
                    "ResponseContentDisposition": content_disposition_header(as_attachment=True, filename=filename),
                    "ResponseCacheControl": "private, no-store",
                },
                expire=self.s3_url_expiration_seconds,
            )
            return redirect(url)

        return FileResponse(download.result_data.open("rb"), as_attachment=True, filename=filename)
