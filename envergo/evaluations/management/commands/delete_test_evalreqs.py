from datetime import timedelta

from django.conf import settings
from django.contrib.sites.models import Site
from django.core.management.base import BaseCommand
from django.utils.timezone import localtime

from envergo.analytics.utils import log_event_raw
from envergo.evaluations.models import Request
from envergo.evaluations.utils import extract_department_from_address_or_city_string
from envergo.users.models import User

EVALREQ_DELETION_EVENT_VISITOR_ID = "evalreq_deletion_event_visitor_id"


class Command(BaseCommand):
    help = "Delete all test and invalid requests and their associated files"

    def handle(self, *args, **options):
        test_evalreqs = Request.objects.filter(
            urbanism_department_emails__contains=[settings.TEST_EMAIL]
        )
        one_day_ago = localtime() - timedelta(days=1)
        unsubmitted_evalreqs = Request.objects.filter(
            created_at__lte=one_day_ago, submitted=False
        )

        self.stdout.write(
            f"Deleting {test_evalreqs.count()} test requests / {unsubmitted_evalreqs.count()} unsubmitted requests"
        )

        envergo_site = Site.objects.get(domain=settings.ENVERGO_AMENAGEMENT_DOMAIN)
        applicant = User(is_staff=False)
        visitor_id = EVALREQ_DELETION_EVENT_VISITOR_ID

        for evalreq in unsubmitted_evalreqs:
            log_event_raw(
                "evaluation",
                "request-delete",
                visitor_id,
                applicant,
                envergo_site,
                request_reference=evalreq.reference,
                department=extract_department_from_address_or_city_string(
                    evalreq.address
                ),
            )
            self.delete_evaluation_request(evalreq)

        for evalreq in test_evalreqs:
            self.delete_evaluation_request(evalreq)

    @staticmethod
    def delete_evaluation_request(evalreq):
        for file in evalreq.additional_files.all():
            file.file.delete()
            file.delete()
        evalreq.delete()
